"""Agent-only ingress. Translate a completed turn into the same UI events as QQ."""
from concurrent.futures import Future, TimeoutError
from dataclasses import dataclass
from hmac import compare_digest
from queue import Full
import re
import secrets
from time import monotonic

from agent_link import AG, LinkEvent, interaction_mac, link_key, proof
from agy_interaction import wake_key
from http_body import BodyError, BodyFormat


PREFIX = "/agent/v1/"


@dataclass(frozen=True)
class AgentEvent:
    kind: str
    turn: str
    text: str
    emotion: str

    @classmethod
    def parse(cls, body, expressions):
        kind = body.get("type")
        turn = body.get("turn_id")
        if (kind not in ("user", "thinking", "reply", "end") or not isinstance(turn, str)
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", turn)):
            raise ValueError
        keys = {"type", "turn_id"}
        text = ""
        if kind in ("user", "reply"):
            keys.add("text")
            text = body.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 8192 or "\0" in text:
                raise ValueError
            text.encode("utf-8")
        if kind == "reply":
            keys.add("expression")
        emotion = body.get("expression", "neutral")
        if body.keys() - keys or emotion not in expressions:
            raise ValueError
        return cls(kind, "agent:" + turn, text, emotion)

    def apply(self, pet):
        state = pet.state
        key = self.turn
        role = "bot" if self.kind == "reply" else "user"
        if self.kind == "end":
            if key in state.thinking:
                state.settle_turn(key)
            return "applied"
        if (role, key) in state.seen and self.kind != "thinking":
            return "duplicate"
        if key in state.settled_inputs and self.kind != "reply":
            return "duplicate"
        if self.kind == "user":
            result = pet.apply_event(dict(type="chat.message", role="user", message_id=key, text=self.text))
            if result != "applied":
                return result
        # Explicit agent turns stay independent even when several are outstanding.
        if key not in state.thinking:
            state.apply(dict(type="activity.start", id=key, source_id=key, action="thinking"))
        if self.kind == "reply":
            state.apply(dict(type="reply.prepare", id=key, source_id=key, text=self.text,
                             expression=self.emotion, stream_part=True))
            return pet.apply_event(dict(type="chat.message", role="bot", message_id=key,
                                        reply_to=key, text=self.text))
        return "applied"


@dataclass(frozen=True)
class WakeEvent:
    """Only the UI thread can arm a view and hand out a single wake ticket."""
    code: str = ""
    watch: str = ""
    resume: str = ""

    def apply(self, pet):
        link = pet.server.link
        if link.app != AG or link.phase != "active" or not link.read_reply:
            return "offline", {}
        if self.resume and (not link.auto_wake or link.sidebar_online):
            return "offline", {}
        if ((self.code and compare_digest(self.code, link.session[:8]))
                or (self.resume and compare_digest(self.resume, link.verified))):
            link.candidate = link.verified = ""
            link.watch = secrets.token_hex(16)
            link.watch_until = monotonic()+4
            return "armed", {"watch": link.watch}
        if self.resume:
            # PreInvocation must match the session before this view can get a watch.
            link.standby_until = monotonic()+5
        elif not self.watch or not compare_digest(link.watch, self.watch):
            return "offline", {}
        else:
            link.watch_until = monotonic()+4
        if link.turns:
            return "busy", {}
        pending = link.pending_action
        if pending and not link.notified and pending[1] > monotonic():
            link.notified = True
            link.verified = ""
            link.candidate = self.resume
            if self.resume:
                link.watch = ""
            link.last = "等待配对会话领取 · 可发送「小克互动」"
            return "ready", {"ticket": pending[0]}
        return ("standby" if self.resume else "idle"), {}


def handle_agent(handler, path):
    server, reply = handler.server, handler.reply
    auth = handler.headers.get_all("Authorization", [])
    is_link = path == PREFIX + "link"
    is_wake = path == PREFIX + "wake"
    key = wake_key(server.secret) if is_wake else link_key(server.secret) if is_link else server.secret
    if len(auth) != 1 or not compare_digest(auth[0].encode(), ("Bearer " + key).encode()):
        return reply(403, "forbidden")
    profile = next(iter(server.profiles))
    if path == PREFIX + "capabilities" and handler.command == "GET":
        server.agent_seen = monotonic()
        return reply(200, "ok", version=1, mode="agent", expressions=server.expressions,
                     events=["user", "thinking", "reply", "end"], text_limit=8192)
    if handler.command != "POST" or path not in (PREFIX+"events", PREFIX+"interactions", PREFIX+"link", PREFIX+"wake"):
        return reply(404, "unknown_endpoint")
    try:
        body = BodyFormat.inspect(handler.headers).read_json(handler.rfile)
        if path == PREFIX + "interactions":
            if body:
                raise ValueError
            server.agent_seen = monotonic()
            actions = server.take_interactions(profile, supports_notes=True)
            return reply(200, "ok", interactions=actions)
        if is_wake:
            if set(body) not in ({"code"}, {"watch"}, {"resume"}):
                raise ValueError
            field, value = next(iter(body.items()))
            if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{8}" if field == "code" else "[a-f0-9]{32}", value):
                raise ValueError
            event = WakeEvent(**body)
        elif is_link:
            event = LinkEvent.parse(body)
            if event.claim and not compare_digest(event.claim, interaction_mac(server.secret, body)):
                return reply(403, "forbidden")
        else:
            event = AgentEvent.parse(body, server.expressions)
    except (BodyError, OSError, ValueError, TypeError):
        return reply(400, "invalid_request")
    answer = Future()
    try:
        server.inbox.put_nowait((profile, event, answer))
        result = answer.result(timeout=.5 if is_link else 1.5)
    except (Full, TimeoutError):
        answer.cancel()
        return reply(503, "unconfirmed")
    if is_wake:
        status, fields = result
        return reply(200, status, **fields)
    if is_link and event.claim and isinstance(result, tuple):
        status, prompt = result
        if event.kind == "listen":
            return reply(200, status, context=prompt, mac=interaction_mac(server.secret, body, [status, prompt]))
        return reply(200, status, context=prompt, mac=interaction_mac(server.secret, body, prompt))
    if is_link and event.nonce and isinstance(result, tuple):
        status, grant = result
        return reply(200, status, grant=grant, proof=proof(server.secret, event.nonce, grant))
    if is_link and result in ("ignored", "duplicate"):
        if event.app == "claude" and event.kind == "pair" and result == "ignored":
            server.diagnostics.record("Claude Code · 配对请求已到达 · 未在等待或已有会话")
        return reply(200, result)
    server.agent_seen = monotonic()
    server.diagnostics.record("Agent · " + event.kind + " · " + result)
    return reply(200, result)
