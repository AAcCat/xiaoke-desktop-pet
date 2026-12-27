"""Physical posture and seated reading playback."""
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from random import choices, uniform


# Keep the cycle and preview available for when the standing clips are ready.
STANDING_AVAILABLE = False


class PostureCycle:
    def __init__(self, now, idle_seconds, *, auto_switch=True):
        self.pose = "seated"
        self.configure(now, idle_seconds, auto_switch=auto_switch)

    def configure(self, now, idle_seconds, *, auto_switch):
        self.auto_switch = STANDING_AVAILABLE and auto_switch
        self.idle_seconds = idle_seconds
        if not self.auto_switch:
            self.pose = "seated"
        self.interact(now)

    def interact(self, now):
        self.deadline = now + self.idle_seconds

    def update(self, now, *, idle, allow_switch=True):
        if not self.auto_switch:
            return self.pose
        if not idle:
            self.deadline = None
        elif self.deadline is None:
            self.interact(now)
        elif now >= self.deadline and allow_switch:
            self.pose = "standing" if self.pose == "seated" else "seated"
            self.interact(now)
        return self.pose


# Frame numbers are exposure positions on a 24 fps sheet. An artist can add
# any missing in-between without editing code. Endpoints use the live base.
READING_ACTIONS = {
    "turn": (16, (3, 6, 9, 13), (12, 22)),
    "blink": (5, (1, 2), (3, 7)),
}
READING_FPS = 24
GAZE_FPS = 60
# Position, offset in quarter pixels, hold frames, and travel to the next position.
GAZE_STEPS = (
    ("center", 0, 36, 10),
    ("mid_right", 8, 25, 10),
    ("right", 16, 31, 17),
    ("left", -16, 34, 10),
    ("mid_left", -8, 22, 10),
)
GAZE_LENGTH = sum(hold + travel for _, _, hold, travel in GAZE_STEPS)


def reading_clips(root, directory=Path("art/seated_idle")):
    clips = {}
    for name, (end, required, _) in READING_ACTIONS.items():
        keys = {i: (directory / f"{name}_{i:02}.png").as_posix() for i in range(1, end)}
        keys = {i: path for i, path in keys.items() if (root / path).is_file()}
        if not all(i in keys for i in required):
            continue
        if name == "blink":
            keys.setdefault(4, keys[1])
        frame = None
        frames = []
        for i in range(end):
            frame = keys.get(i, frame)
            frames.append(frame)
        clips[name] = frames
    return clips


def reading_gaze_clips(root, directory=Path("art/seated_idle")):
    closed = (directory / "blink_02.png").as_posix()
    clips = {}
    for position, _, _, _ in GAZE_STEPS:
        open_name = "base.png" if position == "center" else f"gaze_{position}.png"
        half_name = "blink_01.png" if position == "center" else f"blink_{position}.png"
        opened = (directory / open_name).as_posix()
        half = (directory / half_name).as_posix()
        if not all((root / frame).is_file() for frame in (opened, half, closed)):
            return {}
        clips[position] = (opened, half, closed, closed, half, opened)
    return clips


def reading_gaze_frames(root, gaze, directory=Path("art/seated_idle")):
    if not gaze:
        return {}
    frames = {offset: gaze[position][0] for position, offset, _, _ in GAZE_STEPS}
    offsets = range(min(frames), max(frames) + 1)
    frames.update({
        offset: (directory / "gaze" / f"{offset:+03d}.png").as_posix()
        for offset in offsets if offset not in frames
    })
    return frames if all((root / path).is_file() for path in frames.values()) else {}


def gaze_position(elapsed):
    frame = int(elapsed * GAZE_FPS) % GAZE_LENGTH
    for index, (position, offset, hold, travel) in enumerate(GAZE_STEPS):
        if frame < hold:
            return position, None
        if frame < hold + travel:
            next_offset = GAZE_STEPS[(index + 1) % len(GAZE_STEPS)][1]
            progress = (frame - hold + 1) / travel
            eased = progress * progress * (3 - 2 * progress)
            return position, round(offset + (next_offset - offset) * eased)
        frame -= hold + travel


def numbered_frames(root, settings, *, prefix, webp=True, first_index=0):
    if not isinstance(settings, dict):
        return ()
    directory = settings.get("directory")
    count = settings.get("frame_count")
    fps = settings.get("fps")
    if not isinstance(directory, str) or not directory:
        return ()
    if type(count) is not int or count < 1 or type(fps) is not int or fps < 1:
        return ()
    extension = settings.get("extension", "png")
    if extension == "webp" and not webp:
        extension = "png"
    if extension not in ("png", "webp"):
        return ()
    frames = tuple((Path(directory) / f"{prefix}_{index:04}.{extension}").as_posix()
                   for index in range(first_index, first_index + count))
    return frames if all((root / frame).is_file() for frame in frames) else ()


def reading_loop_frames(root, settings, *, webp=True):
    return numbered_frames(root, settings, prefix="idle", webp=webp)


class StartupPlayer:
    """Play the seated arrival once, before starting the reading clock."""

    def __init__(self, root, settings, *, webp=True):
        self.frames = numbered_frames(root, settings, prefix=settings.get("prefix", "startup"), webp=webp)
        self.fps = settings["fps"] if self.frames else 20
        self.duration = len(self.frames) / self.fps
        self.resume = settings.get("resume_frame", 0)
        self.started = None

    def frame(self, now):
        if self.started is None:
            self.started = now
        index = int((now - self.started) * self.fps + 1e-7)
        return self.frames[index] if index < len(self.frames) else None


@dataclass(frozen=True)
class ReadingAction:
    frames: tuple
    fps: int
    start: int
    resume: int
    weight: int


def reading_actions(root, behavior, *, webp=True):
    actions = {}
    count = behavior["reading_loop"]["frame_count"]
    specs = {**behavior.get("seated_idle_actions", {}), "turn": behavior.get("seated_page_turn", {})}
    for name, spec in specs.items():
        prefix = spec.get("prefix", "page_turn" if name == "turn" else name)
        frames = numbered_frames(root, spec, prefix=prefix, webp=webp)
        start, resume = spec.get("start_frame", 0), spec.get("resume_frame", 0)
        weight = spec.get("weight", 1)
        if frames and 0 <= start < count and 0 <= resume < count and weight > 0:
            actions[name] = ReadingAction(frames, spec["fps"], start, resume, weight)
    return actions


class HeadUpPlayer:
    def __init__(self, frames, fps):
        self.frames = frames
        self.fps = fps
        self.started = None

    def frame(self, now, *, seated, was_reading, motion, bridge=()):
        if not seated:
            self.started = None
            return None
        if self.started is None:
            if not self.frames or not was_reading or motion not in ("thinking", "speaking"):
                return None
            self.started = now
            self.active_frames = bridge + self.frames
        index = int((now - self.started) * self.fps + 1e-7)
        if index < len(self.active_frames):
            return self.active_frames[index]
        self.started = None
        return None


class ReadingPlayer:
    def __init__(self, clips, delay=uniform, *, gaze=None, gaze_frames=None, loop_frames=(), loop_fps=25,
                 actions=None):
        self.gaze = gaze
        self.gaze_frames = gaze_frames or {}
        self.gaze_moving = False
        self.loop_frames = loop_frames
        self.loop_fps = loop_fps
        self.loop_started = None
        self.actions = actions or {}
        self.last_action = self.next_action = self.action_due = None
        self.clips = {"blink": gaze["center"]} if gaze else clips
        self.delay = delay
        self.due = {}
        self.playing = None
        self.active_action = None
        self.started = 0.0
        self.gaze_started = None
        self.active_frames = ()

    def schedule(self, name, now):
        self.due[name] = now + self.delay(*READING_ACTIONS[name][2])

    def page_turn_active(self, now):
        return self.playing == "turn" and "turn" in self.actions and now < self.action_end()

    def action_end(self):
        action = self.active_action
        return self.started + len(action.frames) / action.fps

    def start_action(self, now, name, action):
        # An expression fade plays once, outside the randomly scheduled idle pool.
        self.playing, self.active_action = name, action
        self.started = now
        self.action_due = self.next_action = None
        if self.loop_started is None:
            self.loop_started = now

    def start_loop(self, now, first_frame):
        self.loop_started = now - first_frame / self.loop_fps
        self.playing = self.active_action = None
        if self.actions:
            names = [key for key in self.actions if key != self.last_action] or list(self.actions)
            self.next_action = choices(names, weights=[self.actions[key].weight for key in names])[0]
            # Schedule the next eligible phase, even for a clip that spans the loop boundary.
            count = len(self.loop_frames)
            delay = self.delay(*READING_ACTIONS["turn"][2])
            offset = (self.actions[self.next_action].start - first_frame) % count
            cycles = ceil((delay * self.loop_fps - offset) / count)
            self.action_due = now + (cycles * count + offset) / self.loop_fps

    def loop_frame(self, now, *, reading):
        if not reading:
            self.loop_started = self.action_due = self.next_action = None
            self.playing = self.active_action = None
            return False, None
        if self.loop_started is None:
            self.start_loop(now, 0)
        elif self.playing:
            action = self.active_action
            end = self.action_end()
            if now < end:
                index = int((now - self.started) * action.fps + 1e-7)
                return True, action.frames[min(index, len(action.frames) - 1)]
            self.start_loop(end, action.resume)
        # A late render must still show the first action frame.
        if self.action_due is not None and now >= self.action_due:
            self.last_action = self.next_action
            self.start_action(now, self.last_action, self.actions[self.last_action])
            return True, self.active_action.frames[0]
        index = int((now - self.loop_started) * self.loop_fps + 1e-7) % len(self.loop_frames)
        return False, self.loop_frames[index]

    def frame(self, now, *, reading):
        if self.loop_frames:
            return self.loop_frame(now, reading=reading)
        self.gaze_moving = False
        if self.playing:
            index = int((now - self.started) * READING_FPS)
            if index < len(self.active_frames):
                return True, self.active_frames[index]
            if not self.gaze and index == len(self.active_frames):
                return True, None
            if self.gaze_started is not None:
                self.gaze_started += now - self.started
            self.schedule(self.playing, now)
            self.playing = None
        if not reading:
            self.due.clear()
            self.gaze_started = None
            return False, None
        gaze_clip = None
        gaze_frame = None
        if self.gaze:
            if self.gaze_started is None:
                self.gaze_started = now
            position, offset = gaze_position(now - self.gaze_started)
            gaze_clip = self.gaze[position]
            gaze_frame = self.gaze_frames.get(offset)
            self.gaze_moving = gaze_frame is not None
        if not self.due:
            for name in self.clips:
                self.schedule(name, now)
        else:
            name = min(self.due, key=self.due.get)
            if now >= self.due[name] and not self.gaze_moving:
                self.playing, self.started = name, now
                self.active_frames = gaze_clip or self.clips[name]
                return True, self.active_frames[0]
        return False, gaze_frame or (gaze_clip[0] if gaze_clip else None)
