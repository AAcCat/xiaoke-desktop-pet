"""Seated grab gesture, canvas anchoring and entry / suspension / landing playback."""
from math import dist

from posture import numbered_frames
from sprite_assets import WEBP, bridge_frames
from sprite_layout import SpriteLayout


class SeatedDrag:
    def __init__(self, root, settings, *, webp=WEBP):
        self.root = root
        self.threshold = settings.get("drag_threshold_px", 6)
        self.hold = settings.get("hold_ms", 150) / 1000
        self.anchor = settings.get("grab_anchor", (136, 106))
        self.align = settings.get("align_frames", 4)
        self.enter_y = settings.get("enter_anchor_y", ())
        self.clips = {}
        for key in ("enter", "loop", "exit"):
            spec = settings.get(key, {})
            frames = numbered_frames(root, spec, prefix=spec.get("prefix", "drag_" + key), webp=webp)
            if not frames:
                self.clips.clear()
                break
            self.clips[key] = frames
        self.fps = settings.get("enter", {}).get("fps", 20)
        self.pressed = self.started = self.released = None
        self.moving = False
        self.pointer = None
        self.phase = None

    def press(self, now, point, origin):
        self.pressed = now
        self.initial = self.pointer = point
        self.offset = point[0] - origin[0], point[1] - origin[1]
        self.moving = False

    def triggered(self, now):
        return self.pressed is not None and (dist(self.initial, self.pointer) >= self.threshold
                                             or now >= self.pressed + self.hold)

    def begin(self, now, previous):
        self.started, self.released = now, None
        self.phase = "enter"
        self.bridge = bridge_frames(self.root, previous, self.clips["enter"][0])
        self.index = 0

    def position(self, now, width, height, *, layout=None):
        # Pointer and Tk host use logical coordinates. LayeredSprite applies DPI
        # scaling to the 246 px sprite and the canvas center together.
        dx, dy = self.offset
        if self.started is not None:
            elapsed = (now - self.started) * self.fps
            t = min(1, max(0, elapsed / self.align))
            t = t*t*(3 - 2*t)
            ax, ay = self.anchor
            index = max(0, int(elapsed + 1e-7) - len(self.bridge))
            if index < len(self.enter_y):
                ay = self.enter_y[index]
            target_x, target_y = (layout or SpriteLayout(width, height)).anchor(ax, ay)
            dx += (target_x - dx) * t
            dy += (target_y - dy) * t
        return round(self.pointer[0] - dx), round(self.pointer[1] - dy)

    def release(self, now, previous):
        self.pressed, self.moving = None, False
        if self.started is None or self.released is not None:
            return
        self.released = now
        if self.phase == "enter" and self.index < len(self.clips["enter"]) - 1:
            # A quick drop retraces only the part of the lift actually shown.
            self.landing = self.clips["enter"][self.index::-1]
        else:
            target = self.clips["exit"][0]
            bridge = () if previous in (self.clips["loop"][0], self.clips["enter"][-1]) else (
                bridge_frames(self.root, previous, target))
            self.landing = bridge + self.clips["exit"]
        self.phase = "exit"

    def frame(self, now):
        if self.started is None:
            return None
        if self.released is not None:
            i = int((now - self.released) * self.fps + 1e-7)
            if i < len(self.landing):
                return self.landing[i]
            self.started = self.released = self.phase = None
            return None
        i = int((now - self.started) * self.fps + 1e-7)
        if i < len(self.bridge):
            return self.bridge[i]
        i -= len(self.bridge)
        if i < len(self.clips["enter"]):
            self.index = i
            return self.clips["enter"][i]
        self.phase = "loop"
        loop = self.clips["loop"]
        return loop[(i - len(self.clips["enter"])) % len(loop)]
