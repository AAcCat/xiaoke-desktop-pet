"""Read-only OneBot receiver and local plugin events with UI acknowledgements."""
from concurrent.futures import Future, TimeoutError
from collections import deque
from datetime import datetime
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from queue import Full
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4
from astrbot_plugin_claude_pet.interactions import INTERACTIONS, MODES, interaction_fields
from http_body import BodyError, BodyFormat
from frontend_api import PREFIX
from agent_api import PREFIX as AGENT_PREFIX, handle_agent
from agent_link import SessionLink
import agent_pictures
from state import onebot_event, onebot_route


INTERACTION_TTL_SECONDS = 30


def mask(value):
    value = str(value or "")
    return "…" + value[-4:] if value.isascii() and value.isdigit() else "缺失"


class Diagnostics:
    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.latest = ""
        self.posts = 0
        self.matched = 0

    def record(self, text, *, napcat=False, matched=False):
        with self.lock:
            self.posts += napcat
            self.matched += matched
            self.latest = f"{datetime.now():%H:%M:%S} {text}"
            if self.path is None:
                return
            try:
                if self.path.exists() and self.path.stat().st_size > 256_000:
                    self.path.write_text("", encoding="utf-8")
                with self.path.open("a", encoding="utf-8") as log:
                    log.write(self.latest + "\n")
            except OSError:
                pass

    def snapshot(self):
        with self.lock:
            return self.posts, self.matched, self.latest


class Receiver(ThreadingHTTPServer):
    def __init__(self, port, secret, profiles, inbox, diagnostics, *, agent_only=False):
        self.secret, self.profiles, self.inbox = secret, profiles, inbox
        self.agent_only = agent_only
        self.link = SessionLink() if agent_only else None
        self.picture_style = "bubble"
        self.agent_seen = None
        self.agent_collected = deque(maxlen=256)
        self.diagnostics = diagnostics
        self.frontend = None
        self.napcat_path = "/onebot/" + secret
        self.interaction_lock = Lock()
        self.interactions = {profile: deque(maxlen=16) for profile in profiles}
        self.expired_interactions = {profile: deque(maxlen=16) for profile in profiles}
        self.bridge_checks = {}
        self.expressions = ("neutral",)
        self.qq_emotion_images = False
        self.bridge_error = ""
        super().__init__(("127.0.0.1", port), Handler)

    def _pending(self, profile):
        # Called under interaction_lock. Keep only IDs and flags for late UI timers.
        pending = self.interactions[profile]
        cutoff = monotonic() - INTERACTION_TTL_SECONDS
        while pending and pending[0][0] <= cutoff:
            _, item = pending.popleft()
            self.expired_interactions[profile].append((item["id"], "note" in item))
        return pending

    def add_interaction(self, profile, action, consent, custom_text="", note=""):
        interaction = dict(id=uuid4().hex, **interaction_fields(action, consent, custom_text, note))
        with self.interaction_lock:
            pending = self._pending(profile)
            if len(pending) == pending.maxlen:
                raise Full
            pending.append((monotonic(), interaction))
        target = "Agent" if self.agent_only else "AstrBot"
        self.diagnostics.record(f"桌宠互动 · {INTERACTIONS[action]} · {MODES[consent]} · 等待 {target}")
        return interaction["id"]

    def take_interactions(self, profile, *, supports_notes=False):
        with self.interaction_lock:
            pending = self._pending(profile)
            actions = []
            while pending:
                if not supports_notes and "note" in pending[0][1]:
                    break  # Never let later actions overtake a blocked note.
                actions.append(pending.popleft()[1])
            if self.agent_only:
                self.agent_collected.extend(item["id"] for item in actions)
            return actions

    def interaction_timeout(self, profile, identifier):
        # Once the plugin has collected an interaction, a missing receipt
        # cannot tell us whether the bot replied. Never submit it again.
        with self.interaction_lock:
            if self.agent_only and identifier in self.agent_collected:
                return None
            pending = self.interactions[profile]
            for entry in pending:
                if entry[1]["id"] == identifier:
                    pending.remove(entry)
                    needs_note = "note" in entry[1]
                    break
            else:
                needs_note = dict(self.expired_interactions[profile]).get(identifier)
                if needs_note is None and not self.agent_only:
                    return "等待 AstrBot 回执超时"
        if self.agent_only:
            return "Agent 未取走互动，请检查是否已接入互动轮询"
        return self.bridge_status(profile, connected="桥接插件未及时取走互动", needs_note=needs_note)

    def bridge_online(self, profile):
        if self.agent_only:
            return self.agent_seen is not None and monotonic() - self.agent_seen < 6
        with self.interaction_lock:
            last = self.bridge_checks.get(profile)
            return bool(last and monotonic() - last[0] < 6)

    def bridge_status(self, profile, *, connected="桥接插件轮询正常", needs_note=None):
        if self.agent_only:
            if self.agent_seen is None:
                return "等待 Agent 首次连接"
            return f"Agent 最近访问 · {int(monotonic() - self.agent_seen)} 秒前"
        with self.interaction_lock:
            last = self.bridge_checks.get(profile)
            if last and monotonic() - last[0] < 6:
                if needs_note is None:
                    pending = self.interactions[profile]
                    needs_note = bool(pending) and "note" in pending[0][1]
                if needs_note and not (last[1] and last[2]):
                    return "互动附言需升级桥接插件至 v0.11.0"
                return connected if last[1] else "互动需升级桥接插件至 v0.9.0"
            return self.bridge_error or "未收到新版桥接插件连接"

    @property
    def napcat_url(self):
        return f"http://127.0.0.1:{self.server_port}{self.napcat_path}"

    def plugin_profile(self, event):
        bot, peer = event.get("bot_qq"), event.get("peer_qq")
        if bot is None and peer is None and len(self.profiles) == 1:
            return next(iter(self.profiles))
        key = str(bot or ""), str(peer or "")
        return key if key in self.profiles else None


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def log_message(self, *args):
        pass

    def reply(self, status, result, **fields):
        body = json.dumps(dict(fields, status=result)).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def frontend_request(self, path):
        if self.server.frontend is None:
            self.reply(404, "unknown_endpoint")
        else:
            self.server.frontend.handle(self, path)

    def do_GET(self):
        path = urlsplit(self.path).path
        if self.server.agent_only and path.startswith(agent_pictures.PREFIX):
            return agent_pictures.serve(self)
        if self.server.agent_only and path.startswith(AGENT_PREFIX):
            return handle_agent(self, path)
        if path.startswith(PREFIX):
            return self.frontend_request(path)
        if path == "/health":
            self.reply(200, "listening")
        else:
            self.reply(404, "unknown_endpoint")

    def do_POST(self):
        server = self.server
        diag = server.diagnostics
        path = urlsplit(self.path).path.rstrip("/")
        if path.startswith(PREFIX):
            return self.frontend_request(path)
        if path.startswith(AGENT_PREFIX) or server.agent_only:
            if server.agent_only and path.startswith(AGENT_PREFIX):
                return handle_agent(self, path)
            return self.reply(404, "unknown_endpoint")
        from_napcat = compare_digest(path.encode(), server.napcat_path.encode())
        plugin_path = path in ("/events", "/interactions")
        auth = self.headers.get_all("Authorization", [])
        from_plugin = plugin_path and len(auth) == 1 and compare_digest(
            auth[0].encode(), ("Bearer " + server.secret).encode()
        )
        if not (from_napcat or from_plugin):
            if plugin_path:
                with server.interaction_lock:
                    server.bridge_error = "插件口令不匹配"
                if path == "/events":
                    diag.record("AstrBot 插件口令不匹配（403）")
                self.reply(403, "wrong_plugin_token")
            else:
                diag.record("收到 POST，但上报 URL 路径或口令不匹配（404）", napcat=True)
                self.reply(404, "unknown_endpoint")
            return

        body_format = BodyFormat.inspect(self.headers)
        try:
            event = body_format.read_json(self.rfile)
        except (BodyError, OSError) as exc:
            reason = str(exc) if isinstance(exc, BodyError) else "读取请求体超时或连接中断"
            diag.record(f"请求体失败（400）· {reason} · {body_format.describe()}", napcat=from_napcat)
            self.reply(400, "invalid_request")
            return

        if path == "/interactions":
            if event.get("version") != 2:
                with server.interaction_lock:
                    server.bridge_error = "桥接插件版本过旧"
                self.reply(409, "update_bridge")
                return
            profile = str(event.get("bot_qq", "")), str(event.get("peer_qq", ""))
            if profile not in server.profiles:
                with server.interaction_lock:
                    server.bridge_error = "插件绑定的两个 QQ 号与桌宠不一致"
                self.reply(404, "profile_mismatch")
                return
            # Older plugins always execute a pat. Let them read expressions only.
            supports_modes = event.get("interaction_modes") is True
            supports_notes = event.get("interaction_notes") is True
            with server.interaction_lock:
                server.bridge_checks[profile] = monotonic(), supports_modes, supports_notes
                server.bridge_error = ""
            actions = server.take_interactions(profile, supports_notes=supports_notes) if supports_modes else []
            if actions:
                diag.record(f"AstrBot 已取走 {len(actions)} 条桌宠互动")
            self.reply(200, "ok", interactions=actions, expressions=server.expressions)
            return

        detail = "AstrBot 插件事件"
        if from_napcat:
            if event == {"post_type": "deskpet_local_probe"}:
                self.reply(200, "probe_ok")
                return
            route, reason = onebot_route(event)
            labels = {
                "non_message": "心跳或其他非聊天事件",
                "not_private": "非私聊",
                "unknown_peer": "缺失私聊对象",
                "matched": "私聊",
            }
            fields = " ".join(f"{key}={mask(event.get(key))}" for key in ("self_id", "user_id", "target_id"))
            detail = f"{labels[reason]}（{fields}）"
            if route is None:
                diag.record(f"NapCat 上报已到达 · {detail} · 忽略", napcat=True)
                self.reply(200, "ignored")
                return
            bot, peer, role = route
            profile = bot, peer
            if profile not in server.profiles:
                diag.record(f"NapCat 上报已到达 · {detail} · QQ 号与会话配置不匹配", napcat=True)
                self.reply(200, "profile_mismatch")
                return
            event = onebot_event(event, role)
            if event is None:
                diag.record(f"NapCat 上报已到达 · {detail} · 消息 ID 或正文为空", napcat=True)
                self.reply(200, "empty_message")
                return
            detail = "你的输入" if role == "user" else "BOT 回复"
        else:
            if not isinstance(event.get("type"), str) or (
                    event["type"] == "interaction.status" and
                    (not isinstance(event.get("status"), str) or not isinstance(event.get("id"), str))):
                return self.reply(400, "invalid_request")
            profile = server.plugin_profile(event)
            if profile is None or event.get("type") == "chat.message":
                diag.record("AstrBot 插件事件被过滤 · 会话标识或事件类型不匹配")
                self.reply(200, "profile_mismatch")
                return
            if event.get("action") == "thinking":
                detail = {"activity.start": "AstrBot 开始处理", "activity.end": "AstrBot 结束生成"}.get(
                    event.get("type"), detail
                )
            elif event.get("type") == "reply.prepare":
                detail = "AstrBot 准备发送回复"
            elif event.get("type") == "expression.set":
                detail = "AstrBot 登记本轮表情"

        # Only acknowledge a standalone icon. Older bridges append it to the text.
        icon_md5 = event.pop("icon_md5", None)
        qq_icon = (not from_napcat and server.qq_emotion_images
                   and event.get("type") == "reply.prepare" and event.get("stream_part") is True
                   and isinstance(icon_md5, str) and re.fullmatch("[0-9a-f]{32}", icon_md5)
                   and event.get("expression") in server.expressions and event["expression"] != "neutral")
        if qq_icon:
            event["icon_md5"] = icon_md5
        answer = Future()
        try:
            server.inbox.put_nowait((profile, event, answer))
            result = answer.result(timeout=0.65)
        except (Full, TimeoutError):
            answer.cancel()
            diag.record(f"{detail}已到达 · 窗口未及时确认", napcat=from_napcat)
            self.reply(503, "unconfirmed")
            return
        diag.record(f"{detail} · {'已接收' if result == 'applied' else result}", napcat=from_napcat,
                    matched=from_napcat and result == "applied")
        self.reply(200, result, **({"qq_icon": True} if qq_icon and result == "applied" else {}))
