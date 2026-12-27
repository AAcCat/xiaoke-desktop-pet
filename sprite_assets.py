"""Resolve full sprite frames and lossless rectangular frame replacements."""
from collections import OrderedDict
from dataclasses import dataclass
import json
from pathlib import Path

from media import Image
from posture import numbered_frames

if Image is not None:
    from PIL import features

WEBP = Image is not None and features.check("webp")


@dataclass(frozen=True)
class PatchedFrame:
    base: Path
    patch: Path
    position: tuple[int, int]


@dataclass(frozen=True)
class BlendedFrame:
    previous: object
    target: object
    amount: float


class SpriteCache(OrderedDict):
    """Limit decoded bitmaps as more expressions and motions are added."""

    def __getitem__(self, key):
        value = super().__getitem__(key)
        self.move_to_end(key)
        return value

    def get(self, key, default=None):
        return self[key] if key in self else default

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.move_to_end(key)
        if len(self) > 256:
            self.popitem(last=False)


def load_seated_expressions(root, behavior):
    settings = behavior.get("seated_expressions")
    if not settings:
        return {}
    fps = settings["fps"]
    extension = settings["extension"]
    expressions = {}
    for name in behavior["expressions"]:
        if name == "neutral":
            continue
        directory = Path(settings["directory"]) / name
        enter = numbered_frames(root, {"directory": (directory / "enter").as_posix(),
                                       "frame_count": settings["enter_frames"],
                                       "fps": fps, "extension": extension}, prefix="enter", webp=WEBP)
        speech = {"directory": (directory / "speaking").as_posix(),
                  "frame_count": settings["speech_frames"], "fps": fps, "extension": extension}
        closed = load_motion_frames(root, dict(speech, prefix="speaking_closed"))
        opened = load_motion_frames(root, dict(speech, prefix="speaking", patches={
            "base_prefix": "speaking_closed",
            "file": (directory / "speaking/mouth_patches/frames.json").as_posix(),
        }))
        if enter and closed and opened and opened != closed:
            expressions[name] = {"enter": (enter, fps), "speaking": (opened, fps),
                                 "speaking_closed": (closed, fps)}
            if "reading_fade_frames" in settings:
                spec = dict(speech, directory=(directory / "reading_fade").as_posix(),
                            frame_count=settings["reading_fade_frames"])
                fade = numbered_frames(root, spec, prefix="reading_fade", webp=WEBP)
                if fade:
                    expressions[name]["reading_fade"] = fade, fps
    return expressions


def load_reading_returns(root, behavior, idle_frames, closed_speech, expressions):
    settings = behavior.get("seated_head_down")
    if not settings or not idle_frames or not closed_speech:
        return {}
    count = settings.get("frame_count")
    if type(count) is not int or count < 3:
        return {}
    closed_frames = {"neutral": closed_speech[0]}
    closed_frames.update({name: clips["speaking_closed"][0] for name, clips in expressions.items()})
    returns = {}
    for name, closed in closed_frames.items():
        spec = dict(settings, frame_count=count - 2)
        prefix = "head_down"
        last = idle_frames[0]
        if name != "neutral":
            config = behavior["seated_expressions"]
            directory = Path(config["directory"]) / name / "exit"
            spec["directory"] = directory.as_posix()
            prefix = "exit"
            if "reading_fade_frames" in config:
                fade = expressions[name].get("reading_fade")
                resume = config.get("reading_fade_resume_frame")
                if not fade or type(resume) is not int or not 0 <= resume < len(idle_frames):
                    continue
                last = fade[0][0]
        middle = numbered_frames(root, spec, prefix=prefix, webp=WEBP, first_index=1)
        if middle:
            returns[name] = (closed[0], *middle, last), settings["fps"]
    return returns


def bridge_frames(root, previous, target):
    if previous is None or previous == target:
        return ()
    source = frame_source(root, previous)
    destination = frame_source(root, target)
    return tuple(BlendedFrame(source, destination, amount) for amount in (1 / 3, 2 / 3))


class ThinkingEntrance:
    """Listen while the input is visible, then fade into the seated thinking loop."""

    def __init__(self, root, settings, closed):
        self.root = root
        self.closed = closed
        self.frames = numbered_frames(root, settings, prefix="thinking_enter", webp=WEBP)
        self.fps = settings.get("fps", 20)
        self.listen_limit = settings.get("listen_seconds", 3.0)
        self.minimum = settings.get("minimum_thinking_seconds", 1.0)
        self.listening = self.fading = self.looping = None

    def frame(self, now, *, motion, user_visible, previous):
        # A reply can skip listening. Once the eye effect starts, finish it
        # before letting the reply entrance or text bubble take over.
        finish_effect = (motion == "speaking" and self.fading is not None
                         and (self.looping is None or now < self.looping + self.minimum))
        if not self.frames or (motion != "thinking" and not finish_effect):
            self.listening = self.fading = self.looping = None
            return None, None
        if self.fading is None:
            if self.closed and user_visible:
                if self.listening is None:
                    self.listening = now
                elapsed = now - self.listening
                if elapsed < self.listen_limit:
                    frames, fps = self.closed
                    return "listening", frames[int(elapsed * fps) % len(frames)]
            bridge = bridge_frames(self.root, previous, self.frames[0]) if self.listening is not None else ()
            self.transition = bridge + self.frames
            self.fading = now
        index = int((now - self.fading) * self.fps + 1e-7)
        if index < len(self.transition):
            return "thinking_enter", self.transition[index]
        if self.looping is None:
            self.looping = now
        return "thinking", None


class ReadingReturn:
    """Finish one seated exit before re-entering the reading loop."""

    def __init__(self, root, sequences):
        self.root = root
        self.sequences = sequences
        self.started = None
        self.expression = "neutral"
        self.frames = ()
        self.fps = 0

    def start(self, now, expression, previous):
        self.expression = expression if expression in self.sequences else "neutral"
        sequence = self.sequences.get(self.expression)
        if sequence is None:
            return None
        frames, self.fps = sequence
        self.frames = bridge_frames(self.root, previous, frames[0]) + frames
        self.started = now
        return self.frames[0]

    def frame(self, now, *, seated):
        if self.started is None:
            return None
        if seated:
            index = int((now - self.started) * self.fps + 1e-7)
            if index < len(self.frames):
                return self.frames[index]
        self.started = None
        self.frames = ()
        return None


class ReplyEntrance:
    """Play a reply's entrance once, at the front of the actual bubble queue."""

    def __init__(self, root):
        self.root = root
        self.message = None
        self.sequence = None
        self.started = None
        self.bridge = ()

    def frame(self, now, message, sequence, *, ready, previous):
        if message is not self.message or sequence is not self.sequence:
            self.message, self.sequence = message, sequence
            self.started = None
            self.bridge = ()
        if sequence is None:
            return False, None
        if not ready:
            return True, None
        frames, fps = sequence
        if self.started is None:
            self.started = now
            self.bridge = bridge_frames(self.root, previous, frames[0])
        index = int((now - self.started) * fps)
        if index < len(self.bridge):
            return True, self.bridge[index]
        index -= len(self.bridge)
        if index < len(frames):
            return True, frames[index]
        return False, None


def load_motion_frames(root, settings):
    if not isinstance(settings, dict) or not isinstance(settings.get("prefix"), str):
        return ()
    prefix = settings["prefix"]
    manifest = settings.get("patches")
    if not manifest:
        return numbered_frames(root, settings, prefix=prefix, webp=WEBP)

    # Reuse the closed-mouth base with the same frame index for both mouth states.
    bases = ()
    try:
        bases = numbered_frames(root, settings, prefix=manifest["base_prefix"], webp=WEBP)
        if bases and Image is not None:
            return patch_frames(root, bases, root / manifest["file"])
    except (OSError, ValueError, TypeError, KeyError):
        pass
    legacy = numbered_frames(root, dict(settings, extension="png"), prefix=prefix, webp=False)
    return legacy or bases


def patch_frames(root, bases, manifest):
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or len(entries) != len(bases):
        raise ValueError("Sprite patch list must have one entry per base frame")
    result = []
    for base, entry in zip(bases, entries):
        if entry is None:
            result.append(base)
            continue
        if not isinstance(entry, list) or len(entry) != 3:
            raise ValueError("Expected sprite patch filename and coordinates")
        name, x, y = entry
        if (not isinstance(name, str) or Path(name).name != name or not name.endswith(".png")
                or type(x) is not int or type(y) is not int or min(x, y) < 0):
            raise ValueError("Invalid sprite patch name or position")
        patch = manifest.parent / name
        if not patch.is_file():
            raise FileNotFoundError(patch)
        result.append(PatchedFrame(root / base, patch, (x, y)))
    return tuple(result)


def frame_source(root, frame):
    return root / frame if isinstance(frame, str) else frame


def open_sprite(source):
    if isinstance(source, BlendedFrame):
        with open_sprite(source.previous) as previous, open_sprite(source.target) as target:
            if previous.size != target.size:
                return target.convert("RGBA")
            # Blend premultiplied colors so moving silhouettes keep clean edges.
            a = previous.convert("RGBA").convert("RGBa")
            b = target.convert("RGBA").convert("RGBa")
            return Image.blend(a, b, source.amount).convert("RGBA")
    if not isinstance(source, PatchedFrame):
        return Image.open(source)
    with Image.open(source.base) as base, Image.open(source.patch) as region:
        rgba = base.convert("RGBA")
        x, y = source.position
        if x + region.width > rgba.width or y + region.height > rgba.height:
            raise ValueError("Sprite patch extends past the base canvas")
        # A patch stores the final pixels, including any fully transparent pixels.
        rgba.paste(region.convert("RGBA"), source.position)
        return rgba
