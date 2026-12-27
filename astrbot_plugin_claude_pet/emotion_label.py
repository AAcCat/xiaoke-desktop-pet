"""Remove the reply's leading emotion label without changing its message parts."""
from copy import copy

from astrbot.api.message_components import Plain

EMOTION_NAMES = {
    "neutral": "自然", "happy": "开心", "embarrassed": "害羞", "annoyed": "嫌弃", "angry": "生气",
    "scared": "害怕", "sad": "难过", "surprised": "惊讶", "confused": "疑惑",
}
DEFAULT_EMOTIONS = ("neutral", "happy", "embarrassed", "annoyed", "angry")


def available_emotions(advertised):
    if not isinstance(advertised, list):
        return DEFAULT_EMOTIONS
    return tuple(name for name in EMOTION_NAMES if name == "neutral" or name in advertised)


LABEL_PREFIX = "[[pet_emotion="
MAX_PREFIX = 128


def plain_text(parts):
    return "".join(part.text for part in parts if isinstance(part, Plain))


def read_prefix(text, *, final=False):
    """Return (characters to drop, emotion) when the opening is decidable."""
    candidate = text.lstrip(" \t\r\n\ufeff")
    start = len(text) - len(candidate)
    lower = candidate.lower()
    if len(lower) < len(LABEL_PREFIX) and LABEL_PREFIX.startswith(lower):
        if not final and len(text) < MAX_PREFIX:
            return None
        return (len(text), "neutral") if lower.startswith("[[pet_") else (0, None)
    if not lower.startswith(LABEL_PREFIX):
        return 0, None

    first_line, newline, _ = candidate.partition("\n")
    end = first_line.find("]]", len(LABEL_PREFIX))
    if end < 0:
        if newline or final or len(text) >= MAX_PREFIX:
            return start + len(first_line) + len(newline), "neutral"
        return None

    emotion = lower[len(LABEL_PREFIX):end].strip()
    tail = candidate[end + 2:]
    body = tail.lstrip(" \t\r")
    if not body and not final and len(text) < MAX_PREFIX:
        return None
    separator = len(tail) - len(body) + int(body.startswith("\n"))
    return start + end + 2 + separator, emotion if emotion in EMOTION_NAMES else "neutral"


def remove_prefix(parts, count):
    remaining = []
    for part in parts:
        if count and isinstance(part, Plain):
            if count >= len(part.text):
                count -= len(part.text)
                continue
            part = copy(part)
            part.text = part.text[count:]
            count = 0
        remaining.append(part)
    return remaining


def clean_chain(parts):
    count, emotion = read_prefix(plain_text(parts), final=True)
    return (remove_prefix(parts, count) if count else parts), emotion


async def clean_stream(stream, remember):
    """Buffer a possible first-line label, then pass text through as it arrives."""
    pending, prefix = [], ""
    scanning = True
    selected = False

    def release(decision):
        nonlocal prefix, selected
        count, emotion = decision
        if emotion is not None:
            remember(emotion)
            selected = True
        for chunk in pending:
            if count:
                part_length = len(plain_text(chunk.chain))
                chunk.chain = remove_prefix(chunk.chain, count)
                count = max(0, count - part_length)
            if chunk.chain:
                yield chunk
        pending.clear()
        prefix = ""

    async for chunk in stream:
        kind = getattr(chunk, "type", None)
        if kind == "break":
            for item in release(read_prefix(prefix, final=True)):
                yield item
            scanning = not selected
            yield chunk
            continue
        if not scanning or kind in ("reasoning", "tool_call", "tool_call_result", "agent_stats", "audio_chunk"):
            yield chunk
            continue
        text = plain_text(chunk.chain)
        if not text:
            # Media can follow a label-only fragment before any more text.
            if pending:
                for item in release(read_prefix(prefix, final=True)):
                    yield item
            yield chunk
            scanning = not selected
            continue
        pending.append(chunk)
        prefix += text
        decision = read_prefix(prefix)
        if decision is not None:
            for item in release(decision):
                yield item
            scanning = False
    for item in release(read_prefix(prefix, final=True)):
        yield item
