"""Opt-in loopback contract for independent windows. Never read Tk from HTTP threads."""
from collections import deque
from concurrent.futures import Future, TimeoutError
from dataclasses import dataclass
from hmac import compare_digest
import os
from queue import Full
import re
from threading import Lock
from uuid import uuid4

from astrbot_plugin_claude_pet.interactions import INTERACTIONS, MODES, NOTE_LIMIT, interaction_fields
from http_body import BodyError, BodyFormat


PREFIX = "/frontend/v1/"
HISTORY = 100
TEXT_LIMIT = 4096


@dataclass(frozen=True)
class WindowAction:
    # A typed command cannot be forged by sending a JSON event to /events.
    fields: dict


class Frontend:
    @classmethod
    def from_environment(cls, server):
        token = os.environ.get("XIAOKE_FRONTEND_TOKEN", "")
        if not token:
            return None
        if (not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) or token == server.secret
                or token in getattr(server, "reserved_tokens", ())):
            raise ValueError("副窗口令牌须为独立的 32～128 位英文、数字、下划线或短横线。")
        return cls(server, token, os.environ.get("XIAOKE_FRONTEND_INTERACTIONS") == "1")

    def __init__(self, server, token, allow_actions=False):
        self.server = server
        self.profile = next(iter(server.profiles.values()))
        self.authorization = ("Bearer " + token).encode()
        self.allow_actions = allow_actions
        self.session = uuid4().hex
        self.lock = Lock()
        self.messages = deque(maxlen=HISTORY)
        self.sequence = 0
        self.scene = None

    def append(self, message):
        # Only the selected conversation, with no image URLs or raw OneBot data.
        with self.lock:
            self.sequence += 1
            self.messages.append(dict(id=self.sequence, role=message.role, timestamp=message.timestamp,
                                      expression=message.expression, qq_icon=message.qq_icon,
                                      text=message.text[:TEXT_LIMIT], truncated=len(message.text) > TEXT_LIMIT))

    def publish(self, motion, expression, monitor):
        with self.lock:
            self.scene = motion, expression, monitor

    def snapshot(self):
        with self.lock:
            if self.scene is None:
                return None
            motion, expression, monitor = self.scene
            messages = list(self.messages)
        posts, matched, _ = self.server.diagnostics.snapshot()
        diagnostics = dict(posts=posts, matched=matched, bridge=self.server.bridge_status(self.profile.key),
                           bridge_online=self.server.bridge_online(self.profile.key))
        health = (monitor.public_snapshot() if monitor else
                  dict(running=False, state="unavailable", accounts=[], alerts=[], log_errors=0))
        return dict(version=1, session=self.session, name=self.profile.name, motion=motion,
                    expression=expression, messages=messages, diagnostics=diagnostics, monitor=health)

    def handle(self, handler, path):
        reply = handler.reply
        auth = handler.headers.get_all("Authorization", [])
        if len(auth) != 1 or not compare_digest(auth[0].encode(), self.authorization):
            return reply(403, "forbidden")
        if path == PREFIX + "capabilities" and handler.command == "GET":
            return reply(200, "ok", version=1, history_limit=HISTORY, text_limit=TEXT_LIMIT,
                         expressions=self.server.expressions, interactions=self.allow_actions,
                         actions=INTERACTIONS if self.allow_actions else {}, modes=MODES,
                         note_limit=NOTE_LIMIT)
        if path == PREFIX + "snapshot" and handler.command == "GET":
            data = self.snapshot()
            return reply(200, "ok", **data) if data else reply(503, "not_ready")
        if path != PREFIX + "interactions" or handler.command != "POST":
            return reply(404, "unknown_endpoint")
        if not self.allow_actions:
            return reply(403, "read_only")
        try:
            body = BodyFormat.inspect(handler.headers).read_json(handler.rfile)
            if (not {"action", "consent"} <= body.keys()
                    or body.keys() - {"action", "consent", "custom_text", "note"}
                    or any(not isinstance(v, str) for v in body.values())
                    or ("custom_text" in body and body["action"] != "custom")
                    or len(body.get("custom_text", "")) > NOTE_LIMIT):
                raise ValueError
            fields = interaction_fields(**body)
            for value in fields.values():
                value.encode("utf-8")
        except (BodyError, OSError, ValueError, TypeError):
            return reply(400, "invalid_request")
        if self.scene is None:
            return reply(503, "not_ready")
        answer = Future()
        try:
            self.server.inbox.put_nowait((self.profile.key, WindowAction(fields), answer))
            identifier = answer.result(timeout=0.65)
        except Full:
            return reply(429, "queue_full")
        except TimeoutError:
            answer.cancel()
            return reply(503, "unconfirmed")
        if not identifier:
            return reply(429, "queue_full")
        return reply(202, "queued", id=identifier)
