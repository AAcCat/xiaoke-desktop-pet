"""The animation state and OneBot message normalization have no GUI dependency."""
import base64
from collections import deque
from dataclasses import dataclass, field
from hashlib import md5
import time

from media import ImageRef

REPLY_MATCH_SECONDS = 60


class UnsupportedEvent(ValueError):
    pass


@dataclass(frozen=True)
class ChatMessage:
    role: str
    text: str
    parts: tuple
    expression: str = "neutral"
    speaks: bool = True
    prepared: bool = False
    reaction: bool = False
    qq_icon: bool = False
    timestamp: str = field(default_factory=lambda: time.strftime("%H:%M"), compare=False)


@dataclass
class ThinkingTurn:
    started_at: float
    source_id: str = ""
    expression: str = "neutral"
    reply_text: str | None = None
    confirmed: bool = False
    agent_done: bool = False
    order: int = 0
    reply_through: int | None = None


@dataclass
class ReplyContinuation:
    remaining: str
    expression: str
    source_id: str
    expires_at: float


@dataclass(frozen=True)
class StreamPart:
    turn_id: str
    source_id: str
    text: str
    expression: str
    expires_at: float
    part_id: str = ""


@dataclass
class PetState:
    behavior: dict
    clock: object = time.monotonic
    activity: dict = field(default_factory=dict)
    expression: tuple = ("neutral", 0)
    messages: deque = field(default_factory=lambda: deque(maxlen=100))
    seen: deque = field(default_factory=lambda: deque(maxlen=512))
    thinking: dict[str, ThinkingTurn] = field(default_factory=dict)
    thinking_seconds: float | None = None
    input_order: int = 0
    settled_inputs: deque = field(default_factory=lambda: deque(maxlen=512))
    reply_continuations: dict[str, ReplyContinuation] = field(default_factory=dict)
    stream_parts: deque = field(default_factory=lambda: deque(maxlen=256))
    shown_streams: deque = field(default_factory=lambda: deque(maxlen=256))
    pending_icons: deque = field(default_factory=lambda: deque(maxlen=32))

    def take_icon(self, parts, now):
        # The image and the text are separate OneBot events and can arrive out of order.
        while self.pending_icons and self.pending_icons[0][0] <= now:
            self.pending_icons.popleft()
        if not self.pending_icons or len(parts) != 1 or not isinstance(parts[0], ImageRef):
            return False
        file = parts[0].file
        # The 208px PNGs take up to 107k characters as OneBot base64 URLs.
        if file.startswith("base64://") and len(file) <= 128 * 1024:
            try:
                raw = base64.b64decode(file[9:], validate=True)
            except ValueError:
                return False
            digest = md5(raw, usedforsecurity=False).hexdigest()
        else:
            digest = file.partition(".")[0].lower()
        for entry in self.pending_icons:
            if entry[1] == digest:
                self.pending_icons.remove(entry)
                return True
        return False

    def expire_thinking(self, now):
        limit = self.thinking_seconds
        if limit is None:
            limit = self.behavior["activities"]["thinking"]["seconds"]
        for key, turn in list(self.thinking.items()):
            if now - turn.started_at >= limit:
                self.settle_turn(key)

    def settle_turn(self, key):
        turn = self.thinking.pop(key)
        if turn.source_id:
            self.settled_inputs.append(turn.source_id)
        return turn

    def turn_key(self, identifier, source_id):
        if identifier in self.thinking:
            return identifier
        if source_id:
            return next((key for key, turn in self.thinking.items() if turn.source_id == source_id), None)
        return None

    def turn_for_event(self, event):
        key = self.turn_key(str(event.get("id") or ""), str(event.get("source_id") or ""))
        return self.thinking.get(key)

    def begin_thinking(self, key, source_id, now, *, confirmed):
        if key in self.thinking or (source_id and source_id in self.settled_inputs):
            return
        previous_key = next((candidate for candidate, turn in self.thinking.items()
                             if source_id and turn.source_id == source_id), None)
        if previous_key is None and len(self.thinking) == 1:
            only_key, only_turn = next(iter(self.thinking.items()))
            # Older bridge versions cannot include the incoming QQ message ID.
            if not source_id and confirmed and not only_turn.confirmed:
                previous_key = only_key
            elif not confirmed and only_turn.confirmed and not only_turn.source_id:
                only_turn.source_id = source_id
                return
        if previous_key is not None:
            if confirmed and not self.thinking[previous_key].confirmed:
                turn = self.thinking.pop(previous_key)
                turn.confirmed = True
                self.thinking[key] = turn
            return
        self.input_order += 1
        self.thinking[key] = ThinkingTurn(now, source_id, confirmed=confirmed, order=self.input_order)

    def mark_reply_boundary(self, turn):
        # Follow-ups can join the running agent without their own activity.start.
        # Freeze the boundary before delivery, including when a stream starts early.
        if turn.reply_through is None:
            turn.reply_through = self.input_order

    def match_reply(self, event):
        reply_to = event.get("reply_to")
        text = " ".join(event.get("plain_text", event["text"]).split())
        ready = {key: turn for key, turn in self.thinking.items()
                 if not turn.confirmed or turn.agent_done or turn.reply_text is not None}
        candidates = []
        if reply_to is not None:
            candidates = [key for key, turn in ready.items() if turn.source_id == str(reply_to)]
        if not candidates:
            candidates = [key for key, turn in ready.items() if turn.reply_text == text]
        if not candidates and text and reply_to is None:
            candidates = [key for key, turn in ready.items()
                          if turn.reply_text and turn.reply_text.startswith(text)
                          and (len(text) >= 8 or turn.agent_done)]
        if len(candidates) == 1:
            return candidates[0]
        if candidates or reply_to is not None:
            return None
        if len(self.thinking) == 1 and len(ready) == 1:
            key, turn = next(iter(ready.items()))
            if turn.reply_text is None:
                return key
        if self.thinking and all(not turn.confirmed for turn in self.thinking.values()):
            # Without the AstrBot bridge, a single reply can cover several incoming messages.
            return next(reversed(self.thinking))
        return None

    def take_stream_part(self, event, text, now):
        while self.stream_parts and self.stream_parts[0].expires_at <= now:
            self.stream_parts.popleft()
        quoted = event.get("reply_to")
        candidates = [part for part in self.stream_parts
                      if part.text == text and (quoted is None or str(quoted) == part.source_id)]
        if not candidates or len({part.turn_id for part in candidates}) != 1:
            return None
        part = candidates[0]
        self.stream_parts.remove(part)
        return part

    def settle_reply(self, key):
        turn = self.settle_turn(key)
        through = turn.reply_through if turn.reply_through is not None else turn.order
        for other_key, other in list(self.thinking.items()):
            if other.confirmed or other.reply_text is not None or other.agent_done or other.order > through:
                continue
            if other.order < turn.order:
                self.settle_turn(other_key)
            else:
                # Only inferred from QQ. A delayed activity.start may still open
                # a separate turn for this input, so don't mark it as settled.
                self.thinking.pop(other_key)
        return turn

    def bot_reply(self, event, now, text, part):
        if part is not None:
            self.activity.pop(("thinking", part.turn_id), None)
            first = part.turn_id not in self.shown_streams
            if first:
                self.shown_streams.append(part.turn_id)
                key = self.turn_key(part.turn_id, part.source_id)
                if key is not None:
                    self.settle_reply(key)
            return part.expression, True, True, first and part.expression != "neutral"

        key = self.match_reply(event)
        self.reply_continuations = {k: item for k, item in self.reply_continuations.items()
                                    if item.expires_at > now}
        if key is None:
            reply_to = event.get("reply_to")
            matches = [(k, item) for k, item in self.reply_continuations.items()
                       if text and item.remaining.startswith(text)
                       and (reply_to is None or item.source_id == str(reply_to))]
            if len(matches) == 1:
                tail_key, tail = matches[0]
                tail.remaining = tail.remaining[len(text):].lstrip()
                if not tail.remaining:
                    del self.reply_continuations[tail_key]
                return tail.expression, True, True, False
            return "neutral", not self.thinking, False, False
        turn = self.settle_reply(key)
        if turn.expression != "neutral" and text and turn.reply_text and turn.reply_text.startswith(text):
            remaining = turn.reply_text[len(text):].lstrip()
            if remaining:
                self.reply_continuations[key] = ReplyContinuation(
                    remaining, turn.expression, turn.source_id, now + REPLY_MATCH_SECONDS,
                )
        return turn.expression, True, turn.reply_text is not None, turn.expression != "neutral"

    def apply(self, event):
        now = self.clock()
        self.expire_thinking(now)
        kind = event.get("type")
        if kind == "chat.message":
            message_id = event["role"], str(event["message_id"])
            if message_id in self.seen:
                return "duplicate"
            self.seen.append(message_id)
            parts = event.get("parts", (event["text"],))
            expression, speaks, prepared, reaction = "neutral", True, False, False
            qq_icon = event["role"] == "bot" and self.take_icon(parts, now)
            if qq_icon:
                speaks, prepared = False, True
            elif event["role"] == "bot":
                text = " ".join(event.get("plain_text", event["text"]).split())
                part = self.take_stream_part(event, text, now)
                expression, speaks, prepared, reaction = self.bot_reply(event, now, text, part)
            else:
                source_id = message_id[1]
                self.begin_thinking(f"qq:{source_id}", source_id, now, confirmed=False)
            self.messages.append(ChatMessage(event["role"], event["text"], parts, expression, speaks, prepared,
                                             reaction, qq_icon))
        elif kind in ("proactive.start", "proactive.end"):
            # No user input is pending for a proactive send. Keep it out of
            # match_reply and never settle an unrelated, concurrent QQ input.
            key = "thinking", str(event["id"])
            if kind == "proactive.start":
                limit = self.thinking_seconds or self.behavior["activities"]["thinking"]["seconds"]
                self.activity[key] = now + limit
            elif key in self.activity and any(p.turn_id == key[1] and p.part_id and p.expires_at > now
                                              for p in self.stream_parts):
                # NapCat may report a successful send just after the sending task finishes.
                self.activity[key] = min(self.activity[key], now + 2)
            else:
                self.activity.pop(key, None)
        elif kind in ("activity.start", "activity.end"):
            action = event["action"]
            if action not in self.behavior["activities"]:
                raise UnsupportedEvent("unsupported activity")
            key = action, str(event["id"])
            if action == "thinking":
                if kind == "activity.start":
                    self.begin_thinking(key[1], str(event.get("source_id") or ""), now, confirmed=True)
                elif (turn := self.turn_for_event(event)) is not None:
                    # Generation completion leaves the turn pending until QQ delivers the reply.
                    self.mark_reply_boundary(turn)
                    turn.agent_done = True
                return "applied"
            if kind == "activity.start":
                seconds = self.behavior["activities"][action]["seconds"]
                self.activity[key] = now + seconds
            else:
                self.activity.pop(key, None)
        elif kind == "reply.cancel":
            part_id = str(event["part_id"])
            if part_id:
                for part in self.stream_parts:
                    if part.turn_id == str(event["id"]) and part.part_id == part_id:
                        self.stream_parts.remove(part)
                        break
        elif kind == "reply.prepare":
            if not isinstance(event.get("text"), str):
                raise ValueError("invalid reply text")
            text = " ".join(event["text"].split())
            expression = event.get("expression")
            turn = self.turn_for_event(event)
            if event.get("stream_part") is True:
                identifier = str(event.get("id") or "")
                if not identifier or expression not in self.behavior["expressions"]:
                    raise ValueError("invalid stream segment")
                self.stream_parts.append(StreamPart(
                    identifier, str(event.get("source_id") or ""), text, expression, now + REPLY_MATCH_SECONDS,
                    str(event.get("part_id") or ""),
                ))
                if event.get("icon_md5"):
                    self.pending_icons.append((now + 10, event["icon_md5"]))
            if turn is not None and (event.get("stream_part") is not True or turn.reply_text is None):
                self.mark_reply_boundary(turn)
                turn.reply_text = text
                if expression in self.behavior["expressions"]:
                    turn.expression = expression
        elif kind == "expression.set":
            name = event["name"]
            if name not in self.behavior["expressions"]:
                raise UnsupportedEvent("unsupported expression")
            if event.get("id") or event.get("source_id"):
                turn = self.turn_for_event(event)
                if turn is None:
                    return "turn_not_found"
                turn.expression = name
            else:
                self.expression = name, now + 6
        else:
            raise UnsupportedEvent("unsupported event")
        return "applied"

    def current(self, *, speaking=False):
        now = self.clock()
        self.expire_thinking(now)
        self.activity = {key: until for key, until in self.activity.items() if until > now}
        available = self.behavior["activities"]
        actions = {action for action, _ in self.activity}
        if self.thinking:
            actions.add("thinking")
        if speaking:
            actions.add("speaking")
        motion = max(actions,
                     key=lambda action: available[action]["priority"], default="idle")
        name, until = self.expression
        return motion, name if until > now else "neutral"


def onebot_route(event):
    """Return the bot/peer pair and text role, or explain why it is ignored."""
    kind = event.get("post_type")
    if kind not in ("message", "message_sent"):
        return None, "non_message"
    if event.get("message_type") != "private":
        return None, "not_private"

    bot = str(event.get("self_id") or "")
    user = str(event.get("user_id") or "")
    target = str(event.get("target_id") or "")
    sender = event.get("sender")
    sender_id = str(sender.get("user_id") or "") if isinstance(sender, dict) else ""
    # Some self-sent events retain the generic message type. Only infer
    # this when the sender is explicitly the bot and a recipient is known.
    outgoing = kind == "message_sent" or (bool(bot) and bot in (user, sender_id) and bool(target))
    if outgoing:
        peer = target if target and target != bot else user
    else:
        peer = user or sender_id
    if not bot or not peer or peer == bot:
        return None, "unknown_peer"
    return (bot, peer, "bot" if outgoing else "user"), "matched"


def onebot_event(event, role):
    message_id = event.get("message_id")
    if not isinstance(message_id, (int, str)) or message_id == "":
        return
    message = event.get("message")
    parts = []
    plain = []
    reply_to = None
    if isinstance(message, list):
        labels = {"record": "[语音]", "video": "[视频]", "file": "[文件]",
                  "reply": "[引用消息]", "face": "[表情]", "mface": "[商城表情]"}
        for segment in message:
            if not isinstance(segment, dict):
                continue
            data = segment.get("data")
            data = data if isinstance(data, dict) else {}
            kind = segment.get("type")
            if kind == "image" or (kind == "mface" and data.get("url")):
                parts.append(ImageRef.from_data(data))
            elif kind == "text":
                value = data.get("text", "")
                if isinstance(value, str):
                    parts.append(value)
                    plain.append(value)
            else:
                if kind == "reply" and isinstance(data.get("id"), (int, str)):
                    reply_to = data["id"]
                parts.append(labels.get(str(kind), "[其他消息]"))
    else:
        text = event.get("raw_message") or message
        if isinstance(text, str):
            parts.append(text)
            plain.append(text)
    parts = tuple(part.encode("utf-8", "replace").decode("utf-8")
                  if isinstance(part, str) else part for part in parts)
    text = "".join(part if isinstance(part, str) else "[图片]" for part in parts)
    if not text.strip():
        return
    return {"type": "chat.message", "message_id": message_id, "role": role,
            "text": text, "parts": parts, "plain_text": "".join(plain), "reply_to": reply_to}
