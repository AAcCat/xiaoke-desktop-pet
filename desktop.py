"""Floating desktop pet, with a local demo that needs no bot connection."""
import argparse
import base64
from dataclasses import replace
from itertools import cycle
import io
import json
import logging
from math import pi, sin
from pathlib import Path
from queue import Empty, Full, Queue
import sys
from threading import Thread
import time
import tkinter as tk

from chat_view import ChatBubble, DISPLAY_FIELDS
from connection_probe import probe_receiver
from arc_menu import ArcMenu
from ui_panels import (ExitDialog, HistoryPanel, SettingsPanel, Panel, FIELD_PAGES,
                       event_position, panel_area, show_error)
from media import Image, ImageLoader, ImageRef
from profiles import Profile, read_profiles
from posture import (
    HeadUpPlayer, PostureCycle, ReadingAction, ReadingPlayer, numbered_frames, reading_actions, reading_clips,
    reading_gaze_clips, reading_gaze_frames, reading_loop_frames, StartupPlayer, STANDING_AVAILABLE,
)
from receiver import Diagnostics, INTERACTION_TTL_SECONDS, Receiver, mask
from frontend_api import Frontend, WindowAction
from agent_api import AgentEvent, WakeEvent
from agent_link import AG, LinkEvent, ag_interaction_steps, cc_interaction_steps, cc_phrase, read_filters
import access_setup
import agent_pictures
from astrbot_plugin_claude_pet.interactions import INTERACTIONS, MODES
from sprite_assets import (WEBP, ReadingReturn, ReplyEntrance, SpriteCache, ThinkingEntrance, bridge_frames, frame_source,
                           load_motion_frames, load_reading_returns, load_seated_expressions, open_sprite)
from state import ChatMessage, PetState
from seated_drag import SeatedDrag
from sprite_layout import BASE, MIN_PERCENT, MAX_PERCENT, SpriteLayout, saved_percent
import ui_theme as ui

ROOT = Path(__file__).resolve().parent
DISPLAY_SETTINGS = ROOT / "display-settings.json"
BACKGROUND = "#171a2b"
TEXT = "#f3eefc"
TRANSPARENT = ui.KEY
WINDOWS = sys.platform == "win32"
if WINDOWS:
    import win32_desktop as win32
    import win32_sprite


def work_area(root, point=(0, 0)):
    if WINDOWS:
        area = win32.work_area(point, nearest=True)
        if area:
            return area
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def fit_position(x, y, bounds, area):
    x0, y0, x1, y1 = bounds
    left, top, right, bottom = area
    return max(left - x0, min(x, right - x1)), max(top - y0, min(y, bottom - y1))


def history_position(sprite, size, area, occupied=None):
    sprite_left, sprite_top, sprite_right, _ = sprite
    width, height = size
    gap = 12
    left = sprite_left - width - gap
    right = sprite_right + gap
    if occupied:
        for x in (left, right, occupied[0] - gap - width, occupied[1] + gap):
            if (area[0] <= x and x + width <= area[2]
                    and (x + width <= occupied[0] or x >= occupied[1])
                    and (x + width <= sprite_left or x >= sprite_right)):
                return fit_position(x, sprite_top, (0, 0, width, height), area)
    x = left if left >= area[0] else right
    return fit_position(x, sprite_top, (0, 0, width, height), area)


def read_display_settings():
    try:
        data = json.loads(DISPLAY_SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def panel_positions(settings):
    saved = settings.get("panel_positions")
    if not isinstance(saved, dict):
        return {}
    return {key: tuple(point) for key, point in saved.items()
            if key in ("history", "settings") and isinstance(point, list) and len(point) == 2
            and all(type(n) is int and abs(n) < 2**30 for n in point)}


def write_display_settings(changes):
    try:
        settings = json.loads(DISPLAY_SETTINGS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
    except ValueError as exc:
        raise OSError("设置文件损坏") from exc
    if not isinstance(settings, dict):
        raise OSError("设置文件格式错误")
    settings.update(changes)
    temporary = DISPLAY_SETTINGS.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    temporary.replace(DISPLAY_SETTINGS)


def configure_pairing(server, folder, saved):
    ag_record, cc_record = saved.get("agy_pairing"), saved.get("claude_pairing")
    record = None if ag_record and cc_record else ag_record or cc_record

    def save_pairing(value):
        cc = value is not None and value.get("app") == "claude"
        write_display_settings({"agy_pairing": None if cc else value,
                                "claude_pairing": value if cc else None})

    server.link.configure_memory(server.secret, folder, record, save_pairing)


def sprite_pixels(source, *, color_key=False, scale=1.0):
    rgba = source.convert("RGBA")
    logical_size = (BASE, BASE) if rgba.size == (492, 492) else rgba.size
    target_size = tuple(max(1, round(edge * scale)) for edge in logical_size)
    if rgba.size != target_size:
        rgba = rgba.resize(target_size, Image.Resampling.LANCZOS)
    if color_key:
        # Tk blends partial alpha against the color key before Windows removes
        # that exact color. Quantize after resizing to avoid a dark fringe.
        alpha = rgba.getchannel("A").point([0] * 128 + [255] * 128)
        rgba.putalpha(alpha)
    return rgba


def image_visible_bounds(path, photo, scale=1.):
    if Image is not None:
        try:
            with open_sprite(path) as image:
                return sprite_pixels(image, color_key=WINDOWS, scale=scale).getchannel("A").getbbox()
        except (OSError, ValueError):
            pass
    width, height = photo.width(), photo.height()
    visible = photo.transparency_get
    top = next((y for y in range(height) if any(not visible(x, y) for x in range(width))), height)
    if top == height:
        return None
    bottom = next(y + 1 for y in range(height - 1, top - 1, -1)
                  if any(not visible(x, y) for x in range(width)))
    left = next(x for x in range(width) if any(not visible(x, y) for y in range(top, bottom)))
    right = next(x + 1 for x in range(width - 1, left - 1, -1)
                 if any(not visible(x, y) for y in range(top, bottom)))
    return left, top, right, bottom


def load_sprite(path, scale=1.):
    if Image is not None:
        with open_sprite(path) as source:
            if WINDOWS or scale != 1 or source.size == (492, 492) or source.format == "WEBP":
                with io.BytesIO() as buffer:
                    sprite_pixels(source, color_key=WINDOWS, scale=scale).save(buffer, "PNG")
                    return tk.PhotoImage(data=buffer.getvalue())
    photo = tk.PhotoImage(file=path)
    # PNG-only Tk fallback. Resize in two passes to avoid allocating a huge
    # intermediate image for fractional scales with a large denominator.
    w, h = photo.width(), photo.height()
    if w == h == 492:
        scale /= 2
    if scale == 1:
        return photo
    if scale == .5:
        return photo.subsample(2)
    width, height = max(1, round(w*scale)), max(1, round(h*scale))
    rows = tk.PhotoImage(width=width, height=h)
    result = tk.PhotoImage(width=width, height=height)
    for x in range(width):
        src = int((x+.5)*w/width)
        photo.tk.call(rows, "copy", photo, "-from", src, 0, src+1, h, "-to", x, 0)
    for y in range(height):
        src = int((y+.5)*h/height)
        photo.tk.call(result, "copy", rows, "-from", 0, src, width, src+1, "-to", 0, y)
    return result


def raise_exit_dialog(root):
    # Newly shown native layers can cover a modal Tk window despite its grab.
    dialog = root.grab_current()
    if isinstance(dialog, Panel):
        dialog.lift()


class BubbleLayer(tk.Toplevel):
    """Give each bubble an independent opacity, including its native Text widget."""

    def __init__(self, parent, shade):
        super().__init__(parent, bg=shade)
        self.withdraw()
        self.overrideredirect(True)
        self.transient(parent)
        if WINDOWS:
            self.attributes("-transparentcolor", shade)
            self.bind("<Map>", self.on_map, add="+")
        self.canvas = tk.Canvas(self, bg=shade, borderwidth=0, highlightthickness=0,
                                confine=False, yscrollincrement=1)
        self.canvas.pack(fill="both", expand=True)
        self.viewport = None
        self.placement = None
        self.opacity = 1.0
        self.offset_y = 0
        self.content_bounds = None
        self.backdrop = self.artwork = self.bitmap = None
        self.preparing = False
        self.no_alpha = not WINDOWS or Image is None
        self.bind("<Destroy>", self.release_backdrop, add="+")

    def release_backdrop(self, event=None):
        if (event is None or event.widget == self) and getattr(self, "preview_timer", None):
            self.after_cancel(self.preview_timer)
            self.preview_timer = None
        if (event is None or event.widget == self) and self.backdrop:
            self.backdrop.close()
            self.backdrop = None

    def paint(self, image, x, y):
        self.artwork = image, x, y
        self.bitmap = None
        if self.winfo_ismapped():
            self.paint_backdrop()

    def paint_backdrop(self):
        if self.preparing or not self.artwork:
            return
        image, x, y = self.artwork
        if not self.no_alpha:
            try:
                # Keep native selectable text above the per-pixel background.
                if not self.backdrop:
                    self.backdrop = win32_sprite.LayeredSprite(win32.window_handle(self.master), click_through=True)
                width, height, top = self.viewport
                origin, scale = self.backdrop.geometry((width, height), host=win32.window_handle(self))
                if self.bitmap is None or self.backdrop.scale != scale:
                    size = tuple(round(n*scale) for n in image.size)
                    self.bitmap = win32_sprite.SpriteFrame.from_image(image.resize(size, Image.Resampling.LANCZOS))
                center = x + image.width/2, y - top + image.height/2
                was_hidden = self.backdrop.position is None
                self.backdrop.draw(self.bitmap, origin, center, scale, opacity=round(self.opacity*255))
                if was_hidden:
                    win32.bring_to_top(self)
                    raise_exit_dialog(self.master)
                return
            except OSError:
                self.release_backdrop()
                self.no_alpha = True
        if self.bitmap is None or not hasattr(self, "backdrop_photo"):
            if WINDOWS:
                image = image.copy()
                image.putalpha(image.getchannel("A").point([0]*128 + [255]*128))
            self.bitmap = self.backdrop_photo = ui.ImageTk.PhotoImage(image, master=self)
            self.canvas.delete("backdrop")
            self.canvas.create_image(x, y, anchor="nw", image=self.bitmap, tags="backdrop")
            self.canvas.tag_lower("backdrop")

    def fade(self, opacity, *, offset_y=0):
        self.opacity = opacity
        if self.offset_y != offset_y:
            self.offset_y = offset_y
            self.follow_parent(repaint=False)
        self.attributes("-alpha", opacity)
        self.paint_backdrop()

    def withdraw(self):
        if getattr(self, "backdrop", None):
            self.backdrop.hide()
        super().withdraw()

    def on_map(self, event):
        if event.widget == self:
            win32.disable_activation(self)
            if self.placement:
                win32.move(self, *self.placement)

    def set_viewport(self, width, height, top, bottom):
        self.viewport = width, max(1, bottom - top), top
        self.canvas.configure(scrollregion=(0, 0, width, height))
        self.canvas.yview_moveto(top / height)
        bubble_width, bubble_height, _ = self.viewport
        self.geometry(f"{bubble_width}x{bubble_height}")
        self.follow_parent()

    def follow_parent(self, *, repaint=True):
        if self.viewport is None:
            return
        width, height, top = self.viewport
        x, y = win32.window_origin(self.master) if WINDOWS else (self.master.winfo_rootx(), self.master.winfo_rooty())
        placement = x, y + top + self.offset_y
        if WINDOWS and self.content_bounds:
            area = work_area(self.master, (x + width // 2, y + self.master.winfo_height() // 2))
            x0, y0, x1, y1 = self.content_bounds
            placement = fit_position(*placement, (x0, y0 - top, x1, y1 - top), area)
        if placement == self.placement:
            return
        self.placement = placement
        if WINDOWS:
            if self.winfo_ismapped():
                win32.move(self, *placement)
                if repaint and self.backdrop:
                    self.paint_backdrop()
        else:
            self.geometry("{}x{}+{}+{}".format(width, height, *placement))

    def set_content_bounds(self, bounds):
        self.content_bounds = bounds
        if WINDOWS:
            self.follow_parent()

    def map_hidden(self):
        # The native text and the per-pixel backdrop are separate windows.
        self.preparing = True
        self.attributes("-alpha", 0.0)
        if self.backdrop:
            self.backdrop.hide()
        self.follow_parent()
        if self.state() == "withdrawn":
            self.deiconify()
            if WINDOWS:
                self.update_idletasks()
                win32.disable_activation(self)
                win32.move(self, *self.placement)
            self.lift(self.master)
            if WINDOWS:
                win32.bring_to_top(self)
            raise_exit_dialog(self.master)

    def show(self, *, opacity=1.0, offset_y=0):
        if self.state() == "withdrawn":
            self.map_hidden()
        else:
            self.follow_parent()
        self.preparing = False
        self.fade(opacity, offset_y=offset_y)


class PetWindow:
    def __init__(self, root, behavior, profiles, inbox, server=None, image_api=None, *, reading_preview=False):
        self.root, self.inbox, self.server = root, inbox, server
        self.napcat_monitor = None
        self.monitor_panel = None
        if server and WINDOWS and not server.agent_only:
            from napcat_alert.service import Monitor

            self.napcat_monitor = Monitor(ROOT / "napcat-monitor.json")
        self.images = ImageLoader(image_api, server.diagnostics if server else None)
        self.profile = next(iter(profiles.values()))
        self.states = {key: PetState(behavior) for key in profiles}
        self.state = self.states[self.profile.key]
        root.title(f"{self.profile.name} · 桌宠")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        shade = TRANSPARENT if WINDOWS else BACKGROUND
        if WINDOWS:
            root.attributes("-transparentcolor", shade)
        root.configure(bg=shade, cursor="arrow")
        left, top, right, bottom = work_area(root)
        self.width = min(510, right-left)
        self.height = min(690, bottom-top)
        self.base_canvas_size = self.width, self.height
        root.geometry(f"{self.width}x{self.height}+{max(left, right-self.width-12)}+{max(top, bottom-self.height-12)}")
        self.canvas = tk.Canvas(root, bg=shade, highlightthickness=0, cursor="arrow")
        self.canvas.pack(fill="both", expand=True)

        self.arc = None
        self.menu_commands = {"history": self.show_history, "settings": self.show_settings}
        if server:
            self.menu_commands["connection"] = self.show_connection
            if self.napcat_monitor is not None:
                self.menu_commands["monitor"] = self.show_monitor
        elif STANDING_AVAILABLE and not reading_preview:
            self.menu_commands["preview_posture"] = self.preview_other_posture
        self.exit_dialog = None
        self.menu_commands["quit"] = self.request_exit
        self.canvas.tag_bind("character", "<Button-3>", lambda event: self.show_menu(*event_position(event)))
        self.canvas.tag_bind("character", "<ButtonPress-1>", lambda event: self.start_drag(event_position(event)))
        self.canvas.bind("<B1-Motion>", lambda event: self.drag(event_position(event)))
        self.canvas.bind("<ButtonRelease-1>", lambda event: self.finish_drag(event_position(event)))
        self.lift = SeatedDrag(ROOT, behavior.get("seated_drag", {}))
        self.drag_resume = None
        self.layered_drag = False
        self.hint = None
        self.hint_layer = None
        self.sprite_layer = None
        self.sprite_fallback = "缺少 Pillow"
        self.interaction_timers = {}
        self.interaction_wakeup = False
        self.tray = None
        self.history_dialog = None
        self.message_raise = None

        self.frame_paths = SpriteCache()
        self.frame_visible_bounds = SpriteCache()
        self.sprite_frames = SpriteCache()
        self.display_defaults = dict(behavior["bubbles"], thinking_seconds=behavior["activities"]["thinking"]["seconds"],
                                     posture_minutes=behavior["postures"]["idle_seconds"] / 60,
                                     auto_posture=False, qq_emotion_images=False, bubble_percent=100, font_percent=100)
        self.display_options = dict(self.display_defaults)
        self.settings_dialog = None
        saved = read_display_settings()
        if getattr(server, "link", None) is not None:
            configure_pairing(server, ROOT, saved)
        self.panel_positions = panel_positions(saved)
        self.display_options["dialogue_filters"] = read_filters(saved.get("dialogue_filters"))
        style = saved.get("agent_picture_style")
        self.display_options["agent_picture_style"] = (
            style if isinstance(style, str) and style in agent_pictures.STYLES else "bubble")
        self.display_options["sprite_percent"] = saved_percent(saved.get("sprite_percent"))
        self.sprite_layout = SpriteLayout(self.width, self.height)
        self.scale_preview = False
        for key, (_, low, high) in DISPLAY_FIELDS.items():
            value = saved.get(key)
            if type(value) in (float, int) and low <= value <= high:
                self.display_options[key] = value
        for key in ("auto_posture", "qq_emotion_images"):
            if type(saved.get(key)) is bool:
                self.display_options[key] = saved[key]
        if not STANDING_AVAILABLE:
            self.display_options["auto_posture"] = False
        for state in self.states.values():
            state.thinking_seconds = self.display_options["thinking_seconds"]
        self.posture = PostureCycle(time.monotonic(), self.display_options["posture_minutes"] * 60,
                                    auto_switch=self.display_options["auto_posture"])
        self.reading_preview = reading_preview
        loop = behavior.get("reading_loop", {})
        loop_frames = reading_loop_frames(ROOT, loop, webp=WEBP)
        self.startup = StartupPlayer(ROOT, behavior.get("startup_enter", {}), webp=WEBP)
        if not self.startup.frames or not loop_frames:
            self.startup = None
        if loop_frames:
            self.reading = ReadingPlayer(
                {}, loop_frames=loop_frames, loop_fps=loop["fps"],
                actions=reading_actions(ROOT, behavior, webp=WEBP),
            )
        else:
            clips = reading_clips(ROOT, Path("art/preview/seated_idle")) if reading_preview else {}
            clips.update(reading_clips(ROOT))
            gaze = reading_gaze_clips(ROOT)
            # Tk's fallback subsamples pixels, which would flicker alongside the Pillow-scaled in-betweens.
            gaze_frames = reading_gaze_frames(ROOT, gaze) if Image is not None else {}
            self.reading = ReadingPlayer(clips, gaze=gaze, gaze_frames=gaze_frames)
        head_up = behavior.get("seated_head_up", {})
        head_frames = numbered_frames(ROOT, head_up, prefix="head_up", webp=WEBP)
        self.head_up = HeadUpPlayer(head_frames, head_up["fps"] if head_frames else 20)
        self.motion_sequences = {}
        for name, motion in behavior["motions"].items():
            sequence = motion.get("sequence")
            frames = load_motion_frames(ROOT, sequence)
            if frames:
                self.motion_sequences[name] = frames, sequence["fps"]
        seated = behavior["postures"]["seated"]
        opened = self.motion_sequences.get(seated["speaking"])
        closed = self.motion_sequences.get(seated["speaking_closed"])
        self.thinking_entrance = ThinkingEntrance(ROOT, behavior.get("seated_thinking_enter", {}), closed)
        self.sync_seated_speech = bool(opened and closed and
                                     len(opened[0]) == len(closed[0]) and opened[1] == closed[1])
        self.seated_expressions = load_seated_expressions(ROOT, behavior)
        self.reading_return = ReadingReturn(
            ROOT, load_reading_returns(ROOT, behavior, loop_frames, closed, self.seated_expressions),
        )
        self.reading_fades = {}
        for mood in self.reading_return.sequences:
            fade = self.seated_expressions.get(mood, {}).get("reading_fade")
            if fade:
                resume = behavior["seated_expressions"]["reading_fade_resume_frame"]
                self.reading_fades[mood] = ReadingAction(*fade, start=0, resume=resume, weight=0)
        if server:
            server.expressions = ("neutral", *(name for name in self.seated_expressions
                                               if name in self.reading_return.sequences))
            server.qq_emotion_images = self.display_options["qq_emotion_images"]
            server.picture_style = self.display_options["agent_picture_style"]
        self.reply_entrance = ReplyEntrance(ROOT)
        self.sequence_playing = False
        for event in ("<ButtonPress>", "<ButtonRelease>", "<MouseWheel>", "<KeyPress>"):
            root.bind_class("PetInput", event, self.note_input)
            root.bind_all(event, self.note_input, add="+")
        self.bubbles = {role: ChatBubble(BubbleLayer(root, shade), role, self.display_options, self.images)
                        for role in ("bot", "user")}
        # Bubble text consumes mouse events before Tk reaches the 'all' tag.
        for bubble in self.bubbles.values():
            widget = bubble.view.text
            widget.bindtags(("PetInput", *widget.bindtags()))
        root.bind("<Configure>", self.move_bubbles, add="+")
        self.last_scene = None
        self.clip_key = None
        self.clip_started_at = 0.0
        root.protocol("WM_DELETE_WINDOW", self.request_exit)
        root.update_idletasks()
        if WINDOWS:
            win32.disable_activation(root)
            root.bind("<Map>", self.on_map, add="+")
            root.deiconify()
            root.update_idletasks()
            if Image is not None:
                try:
                    self.sprite_layer = win32_sprite.LayeredSprite(win32.window_handle(root))
                except OSError:
                    self.sprite_fallback = "逐像素窗口初始化失败"
                    logging.exception("立绘逐像素透明窗口初始化失败，使用色键显示")
        self.tick()
        root.update_idletasks()
        if not WINDOWS:
            root.deiconify()
        if WINDOWS:
            self.tray = win32.TrayIcon(f"{self.profile.name} · 桌宠", ROOT / "art" / "xiaoke.ico")

    def on_map(self, event):
        if event.widget == self.root:
            win32.disable_activation(self.root)

    def note_input(self, event=None):
        self.posture.interact(time.monotonic())

    def preview_other_posture(self):
        if not STANDING_AVAILABLE:
            return
        self.startup = None
        self.posture.pose = "standing" if self.posture.pose == "seated" else "seated"
        self.note_input()
        self.render()

    def move_bubbles(self, event=None):
        if event is None or event.widget == self.root:
            if self.sprite_layer is not None:
                try:
                    if self.sprite_layer.position is not None:
                        origin, scale = self.sprite_layer.geometry((self.width, self.height))
                        if scale != self.sprite_layer.scale:
                            self.last_scene = None
                        else:
                            self.sprite_layer.move(origin)
                except OSError:
                    self.use_color_key()
            for bubble in self.bubbles.values():
                bubble.layer.follow_parent()
            if self.hint_layer is not None:
                self.hint_layer.follow_parent()
            self.place_side_dialogs()

    def move_windows(self, x, y):
        if WINDOWS:
            win32.move(self.root, x, y)
            self.move_bubbles()
        else:
            self.root.geometry(f"+{x}+{y}")

    def character_bounds(self):
        if self.sprite_layer is not None and self.sprite_layer.visible_bounds:
            return self.sprite_layer.visible_bounds
        bounds = self.canvas.bbox("character") or (0, 0, self.width, self.height)
        frame = self.last_scene[2] if self.last_scene else None
        if frame:
            path = frame_source(ROOT, frame)
            if photo := self.frame_paths.get(path):
                if path not in self.frame_visible_bounds:
                    self.frame_visible_bounds[path] = image_visible_bounds(path, photo, self.sprite_layout.ratio)
                if visible := self.frame_visible_bounds[path]:
                    x, y = bounds[:2]
                    return x + visible[0], y + visible[1], x + visible[2], y + visible[3]
        return bounds

    def restore_topmost(self):
        if self.root.state() in ("withdrawn", "iconic"):
            self.root.deiconify()
            self.root.update_idletasks()
        if not WINDOWS:
            self.root.lift()
            return
        x, y = win32.window_origin(self.root)
        bounds = self.character_bounds()
        center = (bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2
        if win32.work_area((x + center[0], y + center[1])) is None:
            cursor = win32.cursor_position() or (0, 0)
            self.move_windows(*fit_position(cursor[0] - center[0], cursor[1] - center[1],
                                            bounds, work_area(self.root, cursor)))
        self.root.attributes("-topmost", True)
        win32.bring_to_top(self.root, show=True)
        if self.sprite_layer is not None and self.sprite_layer.position is not None:
            try:
                self.sprite_layer.bring_to_top(show=True)
            except OSError:
                self.use_color_key()
        self.move_bubbles()
        for bubble in self.bubbles.values():
            if bubble.layer.winfo_ismapped():
                if bubble.layer.backdrop:
                    bubble.layer.backdrop.bring_to_top()
                win32.bring_to_top(bubble.layer)
        if self.hint_layer is not None and self.hint_layer.winfo_ismapped():
            win32.bring_to_top(self.hint_layer)
        if self.exit_dialog and self.exit_dialog.winfo_exists():
            self.exit_dialog.lift()

    def raise_for_message(self):
        self.message_raise = None
        self.restore_topmost()

    def start_drag(self, pointer):
        origin = win32.window_origin(self.root) if WINDOWS else (self.root.winfo_x(), self.root.winfo_y())
        self.lift.press(time.monotonic(), pointer, origin)

    def drag(self, pointer):
        if self.lift.pressed is not None:
            self.lift.pointer = pointer

    def update_drag(self, now):
        lift = self.lift
        if not lift.moving and lift.triggered(now):
            lift.moving = True
            if lift.clips and self.posture.pose == "seated" and not self.startup and self.reading.loop_frames:
                previous = self.last_scene[2] if self.last_scene else None
                if previous == self.reading.loop_frames[0]:
                    previous = None
                lift.begin(now, previous)
                self.drag_resume = None
                self.reading.frame(now, reading=False)
                self.head_up.started = self.reading_return.started = None
                self.thinking_entrance.frame(now, motion=None, user_visible=False, previous=None)
                self.reply_entrance = ReplyEntrance(ROOT)
                self.bubbles["bot"].pause(now)
        if lift.moving:
            x, y = lift.position(now, self.width, self.height, layout=self.sprite_layout)
            if not WINDOWS:
                x, y = fit_position(x, y, (0, 0, self.width, self.height), work_area(self.root))
            current = win32.window_origin(self.root) if WINDOWS else (self.root.winfo_x(), self.root.winfo_y())
            if current != (x, y):
                self.move_windows(x, y)
                # A move can change monitor DPI within this same input tick.
                before = self.sprite_layout
                self.update_sprite_layout()
                if WINDOWS and before != self.sprite_layout and lift.started is not None:
                    self.move_windows(*lift.position(now, self.width, self.height, layout=self.sprite_layout))

    def landing_bounds(self):
        # Use the seated silhouette, not the shorter swinging boots. This is
        # the same resampling and logical-coordinate conversion as draw_scene.
        path = ROOT / self.lift.clips["exit"][-1]
        layout = self.sprite_layout
        with open_sprite(path) as source:
            if self.sprite_layer is None:
                image = sprite_pixels(source, color_key=WINDOWS, scale=layout.ratio)
                x, y = (round(c) - size // 2 for c, size in zip(layout.center, image.size))
                return tuple(edge + offset for edge, offset in zip(image.getbbox(), (x, y, x, y)))
            image = sprite_pixels(source, scale=layout.bitmap_scale)
        return tuple(round((edge + offset) / layout.dpi)
                     for edge, offset in zip(image.getchannel("A").getbbox(), layout.offset * 2))

    def finish_drag(self, pointer):
        if self.lift.pressed is None:
            return
        now = time.monotonic()
        self.drag(pointer)
        self.update_drag(now)
        if WINDOWS and self.lift.moving:
            x, y = win32.window_origin(self.root)
            bounds = self.landing_bounds() if self.lift.started is not None else self.character_bounds()
            position = fit_position(x, y, bounds, work_area(self.root, pointer))
            if position != (x, y):
                self.move_windows(*position)
        self.lift.release(now, self.last_scene[2] if self.last_scene else None)
        self.note_input()

    def render_drag(self, now):
        self.update_drag(now)
        lift = self.lift
        if lift.started is None and self.drag_resume is None:
            return False
        bot = self.bubbles["bot"]
        frame = lift.frame(now)
        stage = lift.phase
        if frame is None and self.drag_resume is None:
            self.clip_key = None
            self.posture.interact(now)
            if not bot.speaking(now):
                self.reading.start_loop(now, 0)
            else:
                # A fresh expression entrance already builds its own two-frame
                # bridge. Neutral replies and interrupted speech need one here.
                pending = bot.pending[0] if bot.pending and not bot.active else None
                mood = pending.expression if pending else bot.response_expression
                clips = self.seated_expressions.get(mood, {})
                if not (pending and pending.reaction and clips.get("enter")):
                    closed = clips.get("speaking_closed") or self.thinking_entrance.closed
                    if closed:
                        self.drag_resume = now, bridge_frames(ROOT, lift.clips["exit"][-1], closed[0][0])
        if self.drag_resume is not None:
            start, bridge = self.drag_resume
            index = int((now - start) * lift.fps + 1e-7)
            if index < len(bridge):
                frame, stage = bridge[index], "resume"
            else:
                self.drag_resume = None
        if frame is None:
            bot.resume(now)
            return False
        self.bubbles["user"].render(self.width, self.height, now)
        self.sequence_playing = True
        self.clip_key = "seated", "drag_" + stage
        self.draw_scene("drag_" + stage, "neutral", frame, 0, self.state.behavior["motions"]["idle"])
        return True

    def menu_status(self):
        bot = self.bubbles["bot"]
        motion, expression = self.state.current(speaking=bot.speaking(time.monotonic()))
        if motion == "speaking" and bot.response_expression != "neutral":
            expression = bot.response_expression
        behavior = self.state.behavior
        pose = "坐姿" if self.posture.pose == "seated" else "站姿"
        label = behavior["motions"][motion]["label"]
        if self.lift.phase:
            label = {"enter": "拎起", "loop": "悬空", "exit": "落座"}[self.lift.phase]
            expression = "neutral"
        elif self.startup:
            label, expression = "入场", "neutral"
        elif self.last_scene and self.last_scene[0] == "expression_enter":
            label, expression = "表情", self.last_scene[1]
        elif self.last_scene and self.last_scene[0] == "listening":
            label, expression = "倾听", "neutral"
        elif self.last_scene and self.last_scene[0] in ("thinking_enter", "thinking"):
            label, expression = "思考", "neutral"
        elif self.last_scene and self.last_scene[0] == "head_down":
            label, expression = "低头看书", self.last_scene[1]
        elif self.reading.playing == "reading_fade":
            label, expression = "阅读", self.reading_return.expression
        return f"{pose} · {label} · {behavior['expressions'][expression]}"

    def show_menu(self, x, y):
        self.note_input()
        if self.arc and self.arc.winfo_exists():
            self.arc.destroy()
        left, top = (win32.window_origin(self.root) if WINDOWS else
                     (self.root.winfo_rootx(), self.root.winfo_rooty()))
        x0, y0, x1, y1 = self.character_bounds()
        sprite = left+x0, top+y0, left+x1, top+y1
        link = getattr(self.server, "link", None)
        cc = link is not None and link.app == "claude" and link.phase == "active"
        submit = self.interact
        send = None
        if cc:
            binding = link.binding

            def submit(**fields):
                self.copy_cc_interaction(binding, **fields)

            if link.cc_online:
                def send(**fields):
                    if link.binding is not binding or link is not getattr(self.server, "link", None):
                        self.show_hint("配对已变化，请重新打开互动菜单", failure=True)
                        return
                    phrase = cc_phrase(**fields)
                    if link.send_cc(self, phrase):
                        self.interaction_wakeup = True
                        self.record_interaction(phrase)

        self.arc = ArcMenu(self.root, sprite, work_area(self.root, (x, y)), self.menu_commands,
                           self.menu_status, submit, scale=self.sprite_layout.ui_scale, cc_copy=cc, cc_send=send)

    def copy_cc_interaction(self, binding, **fields):
        # Only the two copy buttons may write to the clipboard, never a frontend request.
        link = getattr(self.server, "link", None)
        if (not link or link.binding is not binding or link.app != "claude" or link.phase != "active"):
            self.show_hint("配对已变化，请重新打开互动菜单", failure=True)
            return
        if not self.interact(**fields):
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(cc_phrase(**fields))
        except tk.TclError:
            self.show_hint("复制失败，请在 Code 发送「小克互动」", failure=True)
            return
        link.last = "已复制 · 30 秒内粘贴到原对话并发送"
        self.show_hint(link.last)

    def poll_sprite_input(self):
        if self.sprite_layer is None and not self.layered_drag:
            return
        events = self.sprite_layer.events if self.sprite_layer else ()
        # The native sprite is outside Tk's modal grab.
        if events and isinstance(dialog := self.root.grab_current(), Panel):
            events.clear()
            dialog.lift()
        while events:
            action, point = events.popleft()
            if action == "drag":
                self.note_input()
                self.start_drag(point)
                self.layered_drag = True
            else:
                self.show_menu(*point)
        if self.layered_drag:
            point = win32.cursor_position()
            if win32_sprite.primary_button_down():
                if point is not None:
                    self.drag(point)
            else:
                self.layered_drag = False
                self.finish_drag(point or self.lift.pointer)

    def use_color_key(self):
        logging.exception("立绘逐像素透明显示失败，使用色键显示")
        self.sprite_layer.close()
        self.sprite_layer = None
        self.sprite_fallback = "逐像素窗口更新失败"
        self.sprite_frames.clear()
        # Keep polling an in-flight grab if the layered window falls back to Tk.
        self.last_scene = None

    def sprite_status(self):
        layer = self.sprite_layer
        if layer is None:
            return f"渲染 · 色键（{self.sprite_fallback}）"
        if layer.size is None:
            return "渲染 · 逐像素 Alpha"
        width, height = layer.size
        dpi = f"{layer.scale:.0%}" if layer.render_context else "系统缩放"
        return (f"渲染 · 逐像素 Alpha · {width}×{height} px · DPI {dpi}"
                f" · 立绘 {self.sprite_layout.bitmap_scale:.0%}")

    def draw_layered_sprite(self, path, center):
        layer = self.sprite_layer
        if layer is None:
            return False
        try:
            origin, scale = layer.geometry((self.width, self.height))
        except OSError:
            self.use_color_key()
            return False
        if scale != layer.scale:
            self.sprite_frames.clear()
        if path and path not in self.sprite_frames:
            try:
                with open_sprite(path) as source:
                    self.sprite_frames[path] = win32_sprite.SpriteFrame.from_image(sprite_pixels(
                        source, scale=self.sprite_layout.bitmap_scale))
            except (OSError, ValueError):
                self.sprite_frames[path] = None
        frame = self.sprite_frames.get(path)
        if frame is None:
            layer.hide()
            return False
        try:
            was_hidden = layer.position is None
            layer.draw(frame, origin, center, scale)
            if was_hidden:
                raise_exit_dialog(self.root)
        except OSError:
            self.use_color_key()
            return False
        return True

    def interact(self, action, consent, custom_text="", note=""):
        label = custom_text if action == "custom" else INTERACTIONS[action]
        mode = MODES[consent]
        link = getattr(self.server, "link", None)
        cc = link and link.app == "claude"
        if link and link.app in (AG, "claude"):
            make_steps = cc_interaction_steps if cc else ag_interaction_steps
            steps = make_steps(action, consent, custom_text, note)
            if len(json.dumps(steps, ensure_ascii=False)) > 4096:
                self.show_hint("互动内容过长，请缩短后重试", failure=True)
                return
            identifier = link.enqueue_action(self, steps)
            if not identifier:
                return
            self.interaction_wakeup = True
        elif self.server:
            profile = self.profile.key
            try:
                identifier = self.server.add_interaction(profile, action, consent, custom_text, note)
            except Full:
                self.show_hint("互动队列已满，请稍后再试", failure=True)
                return
            self.interaction_timers[identifier] = self.root.after(
                INTERACTION_TTL_SECONDS * 1000, self.interaction_timeout, profile, identifier)
            self.interaction_wakeup = True
            self.show_hint("等待 Agent 领取" if link else "已发送互动")
        else:
            self.show_hint("互动预览")
        source = "主动互动" if self.server else "互动预览"
        text = cc_phrase(action, consent, custom_text, note) if cc else f"{source} · {label}（{mode}）"
        if note and not cc:
            text += f"\n附言 · {note}"
        self.record_interaction(text)
        return identifier if self.server else None

    def record_interaction(self, text):
        marker = ChatMessage("interaction", text, (), speaks=False)
        self.state.messages.append(marker)
        self.append_history(marker)

    def interaction_timeout(self, profile, identifier):
        if self.interaction_timers.pop(identifier, None) is None:
            return
        reason = self.server.interaction_timeout(profile, identifier)
        if reason and self.profile.key == profile:
            self.show_hint(reason, failure=True)

    def show_hint(self, label, *, failure=False):
        if self.hint:
            self.root.after_cancel(self.hint)
        if self.sprite_layer is not None and self.hint_layer is None:
            self.hint_layer = BubbleLayer(self.root, TRANSPARENT)
        layer = self.hint_layer
        canvas = layer.canvas if layer is not None else self.canvas
        scale = self.sprite_layout.ui_scale
        bounds = ui.interaction_notice(canvas, self.width / 2, self.height * .55 + 88, label,
                                       min(round(360*scale), self.width - 24), failure=failure, scale=scale)
        if layer is not None:
            layer.set_content_bounds(bounds)
            layer.set_viewport(self.width, self.height, bounds[1], bounds[3])
            layer.show()
        self.hint = self.root.after(4500 if failure else 1800, self.clear_hint)

    def clear_hint(self):
        if self.hint_layer is not None:
            self.hint_layer.withdraw()
        else:
            self.canvas.delete("hint")
        self.hint = None

    def request_exit(self):
        dialog = self.exit_dialog
        if not dialog or not dialog.winfo_exists():
            if self.arc and self.arc.winfo_exists():
                self.arc.destroy()
            self.exit_dialog = dialog = ExitDialog(self.root, self.close)
            dialog.deiconify()
            dialog.update_idletasks()
            x, y = win32.window_origin(self.root) if WINDOWS else (self.root.winfo_rootx(), self.root.winfo_rooty())
            left, top, right, bottom = self.character_bounds()
            center = x + (left + right) // 2, y + (top + bottom) // 2
            width, height = dialog.winfo_width(), dialog.winfo_height()
            dialog.move_to(*fit_position(center[0] - width // 2, center[1] - height // 2,
                                         (0, 0, width, height), work_area(self.root, center)))
            if WINDOWS:
                dialog.attributes("-alpha", 1)
            dialog.grab_set()
        dialog.lift()
        dialog.cancel_button.focus_force()

    def close(self):
        if self.message_raise is not None:
            self.root.after_cancel(self.message_raise)
            self.message_raise = None
        if self.monitor_panel and self.monitor_panel.window.winfo_exists():
            self.monitor_panel.close()
        if self.napcat_monitor:
            self.napcat_monitor.close()
        if self.sprite_layer is not None:
            self.sprite_layer.close()
            self.sprite_layer = None
        if self.tray:
            self.tray.close()
            self.tray = None
        self.images.close()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.root.destroy()

    def show_monitor(self):
        from napcat_alert.panel import MonitorPanel

        if self.monitor_panel and self.monitor_panel.window.winfo_exists():
            if self.monitor_panel.window.closing:
                self.monitor_panel.window.transition(True)
            self.monitor_panel.window.lift()
            return
        self.monitor_panel = MonitorPanel(self.root, self.napcat_monitor)

    def append_history(self, message):
        if frontend := getattr(self.server, "frontend", None):
            frontend.append(message)
        if self.history_dialog and self.history_dialog.winfo_exists():
            self.history_dialog.add_message(message)

    def panel_target(self, key):
        saved = self.panel_positions.get(key)
        if WINDOWS and saved:
            # The saved origin is in Tk space. Sample inside the title bar.
            point = saved[0] + 32, saved[1] + 32
            metrics = win32_sprite.panel_monitor_metrics(point)
            if metrics:
                side, dpi = metrics
                scale = replace(self.sprite_layout, dpi=dpi, short_side=side).ui_scale
                return scale, work_area(self.root, point)
        return self.sprite_layout.ui_scale, panel_area(self.root)

    def show_history(self):
        if not self.history_dialog or not self.history_dialog.winfo_exists():
            self.history_dialog = HistoryPanel(self.root, self.images, self.profile.name,
                                               target=self.panel_target("history"))
            self.history_dialog.bind_position("history", self.remember_panel)
            for message in self.state.messages:
                self.history_dialog.add_message(message)
        self.show_side_dialog(self.history_dialog)

    def show_side_dialog(self, dialog):
        dialog.deiconify()
        dialog.update_idletasks()
        self.place_side_dialogs()
        dialog.transition(True)
        dialog.lift()
        dialog.focus_force()

    def remember_panel(self, dialog, position):
        key = dialog.position_key
        if position is None:
            if self.panel_positions.pop(key, None) is None:
                return
            self.place_side_dialogs()
        else:
            self.panel_positions[key] = position
            self.place_dialog(dialog, remember=True)
        try:
            write_display_settings({"panel_positions": self.panel_positions})
        except OSError:
            show_error("保存失败", "窗口位置仅本次生效，无法写入桌宠目录。", parent=dialog)
        self.rescale_panels(moved=dialog)

    def place_side_dialogs(self):
        dialogs = [d for d in (self.history_dialog, self.settings_dialog)
                   if d is not None and d.winfo_exists() and d.winfo_ismapped()]
        # Give an independently positioned panel priority over an auto-docked one.
        dialogs.sort(key=lambda d: d.position_key not in self.panel_positions)
        occupied = None
        for dialog in dialogs:
            occupied = self.place_dialog(dialog, occupied)

    def place_dialog(self, dialog, occupied=None, *, remember=False):
        left, top, right, bottom = dialog.screen_rect()
        if dialog.drag_start is not None:
            return left, right
        width, height = right - left, bottom - top
        saved = self.panel_positions.get(dialog.position_key)
        if saved is not None:
            x, y = saved
            area = work_area(self.root, (x + width // 2, y + height // 2))
            # Keep the title reachable even on a work area shorter than the panel.
            position = fit_position(x, y, (0, 0, min(width, area[2]-area[0]), min(height, area[3]-area[1])), area)
            if remember:
                self.panel_positions[dialog.position_key] = position
        else:
            x, y = win32.window_origin(self.root) if WINDOWS else (self.root.winfo_rootx(), self.root.winfo_rooty())
            x0, y0, x1, y1 = self.character_bounds()
            sprite = x + x0, y + y0, x + x1, y + y1
            area = work_area(self.root, (x + (x0 + x1) // 2, y + (y0 + y1) // 2))
            position = history_position(sprite, (width, height), area, occupied)
        if position != (left, top):
            dialog.move_to(*position)
        return position[0], position[0] + width

    def configure_access(self, dialog, mode):
        existing = dialog.access_draft or self.server.access_data
        return access_setup.configure(dialog, ROOT, existing, mode)

    def access_options(self):
        if not hasattr(getattr(self, "server", None), "access_data"):
            return {}
        return dict(active_mode="agent" if self.server.agent_only else "astrbot",
                    next_mode=access_setup.mode_of(self.server.access_data), access=self.configure_access,
                    link=getattr(self.server, "link", None))

    def show_settings(self):
        if not self.settings_dialog or not self.settings_dialog.winfo_exists():
            self.settings_dialog = SettingsPanel(
                self.root, self.display_options, self.display_defaults, self.save_settings,
                system_percent=self.sprite_layout.system_percent, trial=self.try_read,
                target=self.panel_target("settings"), **self.access_options())
            self.settings_dialog.bind_position("settings", self.remember_panel)
        self.show_side_dialog(self.settings_dialog)

    def try_read(self, dialog, speed, bubble_percent, font_percent):
        # A disposable layer keeps trial text out of real queues and history.
        previous = getattr(dialog, "trial_layer", None)
        if previous and previous.winfo_exists():
            previous.destroy()
        dialog.trial_layer = layer = BubbleLayer(self.root, TRANSPARENT)
        options = dict(self.display_options, reveal_chars_per_second=speed,
                       bubble_percent=bubble_percent, font_percent=font_percent, bot_seconds=5)
        sample = ChatBubble(layer, "bot", options, None)
        text = ("翻到这里，狐狸把一颗星星藏进了口袋。\n"
                "它走出森林才发现，整条小路都在发光。\n\n"
                "你问后来呢？\n等一下，让我把书翻过去。\n"
                "原来星光穿过了口袋上小小的针脚，一直照到了家门口。")
        sample.enqueue(ChatMessage("bot", text, (text,)))

        def cleanup(event):
            if event.widget == dialog and layer.winfo_exists():
                layer.destroy()

        token = dialog.bind("<Destroy>", cleanup, add="+")
        layer.bind("<Destroy>", lambda e: dialog.unbind("<Destroy>", token)
                   if e.widget == layer and dialog.winfo_exists() else None, add="+")

        def frame():
            if sample.sprite_layout != self.sprite_layout:
                sample.set_sprite_layout(self.sprite_layout)
            sample.render(self.width, self.height, time.monotonic())
            if sample.active:
                layer.preview_timer = layer.after(16, frame)
            else:
                layer.destroy()
        frame()

    def save_settings(self, dialog, entries):
        if dialog.slider.invalid:
            dialog.select(0)
            show_error("数值无效", f"立绘缩放请输入 {MIN_PERCENT}～{MAX_PERCENT} 之间的整数。",
                       parent=dialog)
            dialog.slider.entry.focus_set()
            return
        try:
            filters = dialog.filters.validate()
        except ValueError as error:
            dialog.select(4)
            return show_error("过滤规则无效", str(error), parent=dialog)
        values = {"sprite_percent": dialog.slider.percent, "dialogue_filters": filters,
                  "agent_picture_style": dialog.picture_style,
                  "auto_posture": STANDING_AVAILABLE and entries["auto_posture"].get(),
                  "qq_emotion_images": (self.display_options["qq_emotion_images"] if dialog.active_mode == "agent"
                                        else entries["qq_emotion_images"].get())}
        for key, (label, low, high) in DISPLAY_FIELDS.items():
            if key == "posture_minutes" and not STANDING_AVAILABLE:
                values[key] = self.display_options[key]
                continue
            try:
                value = float(entries[key].get().strip())
                if not low <= value <= high:
                    raise ValueError
            except ValueError:
                dialog.select(FIELD_PAGES[key][0])
                dialog.sliders[key].entry.focus_set()
                show_error("数值无效", f"「{label}」请输入 {low}～{high} 之间的数值。", parent=dialog)
                return
            values[key] = value
        try:
            if dialog.access_draft:
                access_setup.validate_connection(dialog.access_draft)
                current = json.loads((ROOT / "local-settings.json").read_text(encoding="utf-8-sig"))
                if current != self.server.access_data:
                    return show_error("接入配置已更改", "请重新启动后再调整，避免覆盖外部改动。", parent=dialog)
            write_display_settings(values)
            if dialog.access_draft:
                link = getattr(self.server, "link", None)
                if access_setup.mode_of(dialog.access_draft) != "agent" and link and link.app in (AG, "claude"):
                    if link.remember and not link.set_memory(False, False):
                        raise OSError
                    link.revoke(self)
                access_setup.write_access(ROOT, dialog.access_draft)
                self.server.access_data = dialog.access_draft
        except (OSError, ValueError):
            show_error("保存失败", "无法写入桌宠目录。", parent=dialog)
            return
        resize_bubbles = any(values[key] != self.display_options[key]
                             for key in ("bubble_percent", "font_percent"))
        self.display_options.update(values)
        if dialog.filters.changed:
            dialog.filters.link.filter_override = dialog.filters.drafts.get("once")
        if resize_bubbles:
            for bubble in self.bubbles.values():
                bubble.set_sprite_layout(self.sprite_layout)
        if self.server:
            self.server.qq_emotion_images = values["qq_emotion_images"]
            self.server.picture_style = values["agent_picture_style"]
        self.posture.configure(time.monotonic(), values["posture_minutes"] * 60,
                               auto_switch=values["auto_posture"])
        for state in self.states.values():
            state.thinking_seconds = values["thinking_seconds"]
        dialog.destroy()
        if dialog.access_draft:
            self.show_hint("接入设置已保存，下次启动生效")

    def show_connection(self):
        server = self.server
        if getattr(server, "agent_only", False):
            return access_setup.agent_diagnostics(self.root, ROOT, server, self)
        dialog = Panel(self.root, "连接诊断", "connection", 410, 500)
        address = f"127.0.0.1:{server.server_port}"
        dialog.box((24, 81, 386, 152))
        dialog.icon("link", 46, 104, 19)
        dialog.label(66, 104, address, bold=True)
        dialog.label(210, 104, "本机监听", 12, color="#547643")
        dialog.label(36, 131, f"BOT {mask(self.profile.bot)} · 你的 QQ {mask(self.profile.peer)}", 12, color=ui.MUTED)
        rows = []
        for i in range(4):
            y = 183+i*40
            dialog.icon("check", 36, y, 15)
            rows.append(dialog.label(53, y, "", 12, width=330))
            if i < 3:
                dialog.line(y+20)
        dialog.label(24, 343, f"上报地址   {address} / ••••••", 12, color=ui.MUTED)
        dialog.box((24, 364, 386, 421))
        text = tk.StringVar(dialog, value="等待测试")
        result = tk.Label(dialog.sheet, textvariable=text, wraplength=dialog.p(330), justify="left",
                          font=dialog.face(12), bg=ui.CARD, fg=ui.INK, anchor="w")
        dialog.window(result, 205, 392, 340, 50)
        dialog.line(436)

        def update_diagnostics():
            posts, matched, latest = server.diagnostics.snapshot()
            values = (self.sprite_status(), "互动桥接 · " + server.bridge_status(self.profile.key),
                      f"NapCat POST {posts} 次 · 私聊入窗 {matched} 条", latest or "还没有收到上报。")
            for item, value in zip(rows, values):
                dialog.sheet.itemconfigure(item, text=value)
            dialog.refresh_id = dialog.after(300, update_diagnostics)

        update_diagnostics()

        def copy_url():
            dialog.clipboard_clear()
            dialog.clipboard_append(server.napcat_url)
            text.set("已复制完整地址。粘贴到 NapCat HTTP 客户端的 URL。")

        def test():
            probes = probe_receiver(server.napcat_url)
            results = [label + ("通过" if probes[key] else "失败")
                       for key, label in (("fixed", "普通"), ("chunked", "分块"))]
            text.set("本机接收：" + " · ".join(results) + "。接下来用 QQ 私聊测试。")

        dialog.button(204, 462, "复制上报地址", copy_url, 128, "plain", icon="copy")
        dialog.button(331, 462, "测试本机接收", test, 110, "primary")
        dialog.present()
        return dialog

    def apply_event(self, event, profile=None):
        kind = event.get("type")
        if kind == "interaction.status":
            status = event.get("status")
            reasons = {"adapter_timeout": "OneBot 账号查询超时，请检查连接",
                       "no_platform": "无法匹配唯一的 OneBot 平台，请检查 QQ 号和平台配置",
                       "failed": "AstrBot 提交私聊请求失败，请查看插件日志"}
            if status not in ("submitted", "agent_started") and status not in reasons:
                return "unsupported"
            if profile == self.profile.key:
                timer = self.interaction_timers.pop(event.get("id"), None)
                if timer is not None:
                    self.root.after_cancel(timer)
                    if status in reasons:
                        self.show_hint(reasons[status], failure=True)
            return status
        if kind == "chat.message":
            if event.get("role") not in ("user", "bot") or not isinstance(event.get("text"), str):
                return "invalid_event"
        try:
            state = self.states[profile or self.profile.key]
            turn = state.turn_for_event(event) if kind == "reply.prepare" else None
            first_prepare = turn is not None and turn.reply_text is None
            result = state.apply(event)
        except (ValueError, KeyError, TypeError):
            return "unsupported"
        raise_pet = False
        if result == "applied" and state is self.state:
            if kind == "chat.message":
                self.note_input()
                message = state.messages[-1]
                self.bubbles[message.role].enqueue(message)
                self.append_history(message)
                raise_pet = not message.prepared
            elif (first_prepare and turn.reply_text is not None) or (
                kind == "reply.prepare" and event.get("part_id")
                and ("thinking", str(event.get("id"))) in state.activity
            ):
                raise_pet = True
        self.render()
        if raise_pet and self.server and self.message_raise is None:
            self.message_raise = self.root.after_idle(self.raise_for_message)
        if profile and profile != self.profile.key and kind == "expression.set":
            return "background_profile"
        return result

    def tick(self):
        if self.tray:
            while True:
                try:
                    action = self.tray.actions.get_nowait()
                except Empty:
                    break
                if action == "restore":
                    self.note_input()
                    self.restore_topmost()
                elif command := self.menu_commands.get(action):
                    command()
        self.poll_sprite_input()
        while True:
            try:
                profile, event, future = self.inbox.get_nowait()
            except Empty:
                break
            if future.set_running_or_notify_cancel():
                if isinstance(event, WindowAction):
                    future.set_result(self.interact(**event.fields))
                elif isinstance(event, (AgentEvent, LinkEvent, WakeEvent)):
                    future.set_result(event.apply(self))
                else:
                    future.set_result(self.apply_event(event, profile))
        render_started = time.monotonic()
        self.render()
        if self.last_scene and (frontend := getattr(self.server, "frontend", None)):
            frontend.publish(self.last_scene[0], self.last_scene[1], self.napcat_monitor)
        if (self.reading.gaze_moving or self.reading.loop_started is not None
                or self.head_up.started is not None or self.sequence_playing):
            target_interval = 16 if self.reading.gaze_moving else 20
            interval = max(1, target_interval - round((time.monotonic() - render_started) * 1000))
        else:
            animating = self.reading.playing or any(bubble.animating for bubble in self.bubbles.values())
            interval = 16 if animating or self.layered_drag else 40
        self.root.after(interval, self.tick)

    def fit_color_key_canvas(self, layout):
        width, height = layout.canvas_size(self.base_canvas_size)
        if (width, height) == (self.width, self.height):
            return layout
        # Preserve the screen-space shoe line as the transparent host grows.
        x, y = win32.window_origin(self.root)
        x += round((self.width - width) / 2)
        y += round((self.height - height) * .55)
        self.width, self.height = width, height
        self.root.geometry(f"{width}x{height}")
        self.root.update_idletasks()
        win32.move(self.root, x, y)
        return replace(layout, width=width, height=height)

    def update_sprite_layout(self):
        dpi, origin, side = 1., None, None
        if self.sprite_layer is not None:
            try:
                origin, dpi = self.sprite_layer.geometry((self.width, self.height))
            except OSError:
                self.use_color_key()
        elif WINDOWS:
            try:
                origin, dpi = win32_sprite.host_geometry(win32.window_handle(self.root), (self.width, self.height))
            except OSError:
                pass
        if origin is not None and WINDOWS:
            point = (origin[0]+round(self.width*dpi/2), origin[1]+round(self.height*dpi/2))
            side = win32_sprite.monitor_short_side(point)
        dialog = self.settings_dialog
        preview = bool(dialog and dialog.winfo_exists())
        percent = dialog.slider.percent if preview else self.display_options["sprite_percent"]
        layout = SpriteLayout(self.width, self.height, dpi, percent, side)
        if WINDOWS and self.sprite_layer is None:
            layout = self.fit_color_key_canvas(layout)
        self.root.ui_scale = layout.ui_scale
        if preview and dialog.slider.system_percent != layout.system_percent:
            dialog.slider.system_percent = layout.system_percent
            if percent is None and not dialog.slider.invalid:
                dialog.slider.set(None)
        changed = layout != self.sprite_layout
        if changed:
            screen_changed = (self.sprite_layout.dpi, self.sprite_layout.short_side) != (dpi, side)
            self.sprite_layout = layout
            self.sprite_frames.clear()
            self.frame_paths.clear()
            self.frame_visible_bounds.clear()
            for bubble in self.bubbles.values():
                bubble.set_sprite_layout(layout)
            if screen_changed:
                self.rescale_panels()
        # Avoid shifting the slider under the mouse while the user previews sizes.
        place = not preview and (self.scale_preview or changed)
        self.scale_preview = preview and (self.scale_preview or changed)
        return place

    def rescale_panels(self, *, moved=None):
        # A floating panel changes screens independently of the pet.
        if self.root.grab_current():
            return
        for old in ((moved,) if moved else (self.history_dialog, self.settings_dialog)):
            if not old or not old.winfo_exists() or old.closing or old.drag_start:
                continue
            if not moved and old.position_key in self.panel_positions:
                continue
            target = self.panel_target(old.position_key)
            if old.target == target:
                continue
            if old is self.history_dialog:
                scroll = old.viewport.yview()
                new = self.history_dialog = HistoryPanel(self.root, self.images, self.profile.name, target=target)
                new.select(old.page)
                for message in self.state.messages:
                    new.add_message(message)
                if scroll[1] < .999:
                    new.restore_scroll = scroll[0]
            else:
                new = self.settings_dialog = SettingsPanel(
                    self.root, self.display_options, self.display_defaults, self.save_settings,
                    system_percent=self.sprite_layout.system_percent, trial=self.try_read, target=target,
                    **self.access_options())
                new.set_access_draft(old.access_draft)
                new.filters.copy_from(old.filters)
                new.choose_picture_style(old.picture_style)
                for key, variable in old.variables.items():
                    new.variables[key].set(variable.get())
                if old.slider.invalid or old.slider.percent is not None:
                    new.slider.variable.set(old.slider.variable.get())
                else:
                    new.slider.set(None)
                new.select(old.page)
            new.bind_position(old.position_key, self.remember_panel)
            old.destroy()
            new.deiconify()
            new.update_idletasks()
            self.place_side_dialogs()
            new.transition(True)

    def render(self):
        place = self.update_sprite_layout()
        self.render_frame()
        if place and self.lift.pressed is None:
            if WINDOWS and self.last_scene:
                x, y = win32.window_origin(self.root)
                bounds = self.character_bounds()
                area = work_area(self.root, (x + self.width // 2, y + self.height // 2))
                position = fit_position(x, y, bounds, area)
                if position != (x, y):
                    self.move_windows(*position)
            self.place_side_dialogs()

    def render_frame(self):
        width, height = self.width, self.height
        now = time.monotonic()
        wake, self.interaction_wakeup = self.interaction_wakeup, False
        if self.render_drag(now):
            return
        if self.startup:
            # Keep handling inbox events, but don't start bubble timers or other
            # motion clocks until the book has landed in the reading pose.
            frame = self.startup.frame(now)
            if frame is not None:
                self.sequence_playing = True
                self.clip_key = "seated", "startup_enter"
                self.draw_scene("startup_enter", "neutral", frame, 0, self.state.behavior["motions"]["idle"])
                return
            self.reading.start_loop(now, self.startup.resume)
            self.startup = None
            self.posture.interact(now)
        bot = self.bubbles["bot"]
        seated = self.posture.pose == "seated"
        was_returning = self.reading_return.started is not None
        return_frame = self.reading_return.frame(now, seated=seated)
        returned = seated and was_returning and return_frame is None
        if returned and (fade := self.reading_fades.get(self.reading_return.expression)):
            self.reading.start_action(now, "reading_fade", fade)
        was_reading = returned or self.reading.loop_started is not None
        turning = seated and self.reading.page_turn_active(now)
        previous = self.last_scene[2] if self.last_scene else None
        requested, _ = self.state.current(speaking=bot.speaking(now))
        head_frame = None
        if (not turning and not return_frame and self.head_up.frames
                and (was_reading or self.head_up.started is not None)):
            bridge = ()
            # Lift the head on a local interaction without creating a fake QQ turn.
            if wake and self.reading.playing == "reading_fade" and requested == "idle":
                requested = "thinking"
            if self.reading.playing and requested in ("thinking", "speaking"):
                bridge = bridge_frames(ROOT, previous, self.head_up.frames[0])
            head_frame = self.head_up.frame(now, seated=seated,
                                            was_reading=was_reading, motion=requested, bridge=bridge)
        user = self.bubbles["user"]
        user.render(width, height, now)
        blocked = turning or return_frame is not None or head_frame is not None
        # Antigravity sends the user event only when its model starts working.
        link = getattr(self.server, "link", None)
        in_model = link is not None and link.app == AG and bool(link.turns)
        stage, thinking_frame = self.thinking_entrance.frame(
            now, motion=requested if seated and not blocked else None,
            user_visible=user.active and bool(self.state.thinking) and not in_model, previous=previous,
        )
        blocked = blocked or (stage is not None and requested == "speaking")
        next_reply = bot.pending[0] if bot.pending else None
        entrance = None
        if seated and next_reply and next_reply.speaks and next_reply.reaction:
            entrance = self.seated_expressions.get(next_reply.expression, {}).get("enter")
        waiting, entrance_frame = self.reply_entrance.frame(
            now, next_reply, entrance, ready=not bot.active and not blocked, previous=previous,
        )
        bot.render(width, height, now, defer_new=blocked or waiting)
        motion, expression = self.state.current(speaking=bot.speaking(now))
        if stage:
            motion, expression = "thinking", "neutral"
        if seated and motion == "idle" and not blocked and self.clip_key and self.clip_key[0] == "seated":
            last_action = self.clip_key[1]
            if last_action in ("speaking", "speaking_closed", "thinking", "listening", "thinking_enter", "head_up"):
                mood = self.clip_key[2] if last_action in ("speaking", "speaking_closed") else "neutral"
                return_frame = self.reading_return.start(now, mood, previous)
        behavior = self.state.behavior
        reading = motion == "idle" and not head_frame and not return_frame
        idle = reading and self.lift.pressed is None and not self.reading_preview
        pose = self.posture.update(now, idle=idle, allow_switch=self.reading.playing is None)
        reading_action, reading_frame = self.reading.frame(
            now, reading=pose == "seated" and (turning or reading),
        )
        if reading_action:
            pose, motion, expression = "seated", "idle", "neutral"
        action = motion
        if motion == "speaking":
            expression = bot.response_expression
            if not bot.revealing_text:
                action = "speaking_closed"
        name = behavior["postures"][pose][action]
        clip = behavior["motions"][name]
        expression_frames = clip.get("expression_frames", {}).get(expression)
        sequence = self.motion_sequences.get(name) if not expression_frames else None
        expression_set = self.seated_expressions.get(expression) if pose == "seated" and motion == "speaking" else None
        if expression_set:
            sequence = expression_set[action]
        self.sequence_playing = sequence is not None or entrance_frame is not None or return_frame is not None
        clip_key = pose, action, expression
        if return_frame:
            clip_key = pose, "head_down"
        elif head_frame:
            clip_key = pose, "head_up"
        elif thinking_frame:
            clip_key = pose, stage
        elif entrance_frame:
            clip_key = pose, "expression_enter", next_reply.expression
        elif sequence and pose == "seated" and motion == "speaking" and (expression_set or self.sync_seated_speech):
            # Both mouth variants share the same head, blink and body motion.
            clip_key = pose, "speaking", expression
        if clip_key != self.clip_key:
            self.clip_key = clip_key
            self.clip_started_at = now
        elapsed = now - self.clip_started_at
        if sequence:
            frames, fps = sequence
            phase = elapsed * fps / len(frames)
        else:
            phase = elapsed / clip["period"]
            frames = expression_frames or clip.get("frames", [])
        if "blink_every" in clip and (elapsed + 0.65) % clip["blink_every"] < 0.15:
            frames = (clip.get("blink_expression_frames", {}).get(expression)
                      or clip.get("blink_frames") or frames)
        frame = frames[int(phase * len(frames)) % len(frames)] if frames else None
        if return_frame:
            motion, expression, frame = "head_down", self.reading_return.expression, return_frame
        elif head_frame:
            frame = head_frame
        elif thinking_frame:
            motion, frame = stage, thinking_frame
        elif entrance_frame:
            motion, expression, frame = "expression_enter", next_reply.expression, entrance_frame
        elif reading_action or reading_frame:
            frame = reading_frame or "art/seated_idle/base.png"
        elif pose == "seated" and frame == "art/seated_idle/base.png" and self.reading.loop_frames:
            frame = self.reading.loop_frames[0]
        dy = 0 if frames or return_frame or head_frame or entrance_frame else round(sin(2 * pi * phase) * clip["amplitude"])
        self.draw_scene(motion, expression, frame, dy, clip)

    def draw_scene(self, motion, expression, frame, dy, clip):
        canvas = self.canvas
        width, height = self.width, self.height
        scene = (motion, expression, frame, dy, width, height, self.sprite_layout)
        if scene != self.last_scene or (self.sprite_layer is not None and self.sprite_layer.dpi_changed):
            canvas.delete("character")
            cx, cy = self.sprite_layout.center
            cy += dy * self.sprite_layout.ratio
            path = frame_source(ROOT, frame)
            if self.draw_layered_sprite(path, (cx, cy)):
                self.last_scene = scene
                return
            if path:
                if path not in self.frame_paths:
                    try:
                        self.frame_paths[path] = load_sprite(path, self.sprite_layout.ratio)
                    except (tk.TclError, OSError, ValueError):
                        self.frame_paths[path] = None
                image = self.frame_paths[path]
            else:
                image = None
            if image:
                canvas.create_image(cx, cy, image=image, tags="character")
            else:
                canvas.create_oval(cx-49, cy-49, cx+49, cy+49, fill="#24293d", width=4, outline=clip["color"], tags="character")
                canvas.create_text(cx, cy, text=self.profile.name, fill=TEXT, font=("Microsoft YaHei UI", 18, "bold"), tags="character")
            canvas.tag_lower("character")
            self.last_scene = scene


def setup(root):
    root.withdraw()
    if WINDOWS:
        side = win32_sprite.monitor_short_side((0, 0))
        if side:
            dpi = side/min(root.winfo_screenwidth(), root.winfo_screenheight())
            root.ui_scale = SpriteLayout(510, 690, dpi, short_side=side).ui_scale
    return access_setup.first_run(root, ROOT)


def create_receiver(data, inbox, diagnostics):
    agent = access_setup.validate_connection(data, allow_ephemeral=True) == "agent"
    if agent:
        token = data["agent_token"]
        profile = Profile("local-agent", "local-user", "小克")
        profiles = {profile.key: profile}
    else:
        profiles = read_profiles(data)
        token = data["secret"]
    server = Receiver(data["port"], token, profiles, inbox, diagnostics, agent_only=agent)
    server.access_data = data
    server.reserved_tokens = (data.get("secret"), data.get("agent_token"))
    try:
        server.frontend = Frontend.from_environment(server)
    except ValueError as exc:
        logging.warning("副窗口接口未启用 · %s", exc)
    return server


def demo(window):
    long_reply = "只是整理笔记。你凑这么近做什么？\n\n" + (
        "刚才翻到我们上一次的对话了。那些还没弄清楚的问题，我在这里一条条记下来。\n" * 7
    )
    preview_ref = ImageRef(file="base64://" + base64.b64encode((ROOT / "art" / "idle.png").read_bytes()).decode())
    reactions = [
        ("confused", "这本书的最后一页怎么写着第一章？", "嗯？你是不是把书拿倒了？"),
        ("scared", "刚才窗外那声雷，吓到你了吗？", "……我只是怕窗户没关好。"),
        ("surprised", "那本绝版的书，我找到了。", "真的？连附页也在吗？"),
        ("sad", "听说街角那家旧书店要关门了。", "以后，少了一个可以慢慢挑书的地方。"),
        ("happy", "这次有好消息。", "真的？快说给我听。"),
        ("embarrassed", "你今天的发饰很好看。", "是吗……你居然注意到了。"),
        ("annoyed", "我又忘记把书放回去了。", "书架就在你手边。"),
        ("angry", "我替你把书上没看完的那页折起来了。", "下次先问我。书页不是书签。"),
        ("neutral", "你接着看吧。", "嗯，刚好读到下一章。"),
    ]
    expression_stages = []
    for expression, prompt, reply in reactions:
        expression_stages.extend([
            (500, {"type": "chat.message", "role": "user", "text": prompt}),
            (600, {"type": "activity.start", "action": "thinking", "id": "demo-thinking"}),
            (1, {"type": "expression.set", "name": expression, "id": "demo-thinking"}),
            (1, {"type": "activity.end", "action": "thinking", "id": "demo-thinking"}),
            (5700 if expression == "neutral" else 10700, {"type": "chat.message", "role": "bot", "text": reply}),
        ])
    stages = cycle([
        *expression_stages,
        (700, {"type": "chat.message", "role": "user", "text": "小克，你在看什么？"}),
        (4800, {"type": "activity.start", "action": "thinking", "id": "demo-thinking"}),
        (1, {"type": "activity.end", "action": "thinking", "id": "demo-thinking"}),
        (1, {"type": "expression.set", "name": "embarrassed", "id": "demo-thinking"}),
        (7000, {"type": "chat.message", "role": "bot", "text": long_reply}),
        (5500, {"type": "chat.message", "role": "bot", "text": "[图片]", "parts": (preview_ref,)}),
        (2800, {"type": "activity.start", "action": "recording", "id": "demo-recording"}),
        (27000, {"type": "activity.end", "action": "recording", "id": "demo-recording"}),
    ])
    counter = iter(range(1, 10**9))
    source_id = ""

    def advance():
        nonlocal source_id
        delay, event = next(stages)
        payload = dict(event, message_id=f"demo-{next(counter)}")
        if event.get("role") == "user":
            source_id = payload["message_id"]
        elif event["type"] == "activity.start" and event["action"] == "thinking":
            payload["source_id"] = source_id
        window.apply_event(payload)
        window.root.after(delay, advance)
    startup_ms = round(window.startup.duration * 1000) if window.startup else 0
    window.root.after(startup_ms + 1200, advance)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--animation-preview", action="store_true")
    mode.add_argument("--reading-preview", action="store_true")
    args = parser.parse_args()
    root = tk.Tk()
    root.withdraw()
    inbox = Queue(maxsize=100)
    behavior = json.loads((ROOT / "behaviors.json").read_text(encoding="utf-8"))
    if args.animation_preview:
        preview_motions = json.loads((ROOT / "art" / "preview" / "motions.json").read_text(encoding="utf-8"))
        behavior["motions"].update(preview_motions)
    preview = Profile("demo-bot", "demo-user", "小克")
    profiles, server, image_api = {preview.key: preview}, None, None
    if args.live:
        try:
            first_launch = not (ROOT / "local-settings.json").exists()
            data = setup(root)
            if data is None:
                root.destroy()
                return
            diagnostics = Diagnostics(ROOT / "connection.log")
            server = create_receiver(data, inbox, diagnostics)
            profiles = server.profiles
            if not server.agent_only:
                image_api = data.get("napcat_image_api")
            diagnostics.record(f"本机启动成功 · 监听 127.0.0.1:{server.server_port}")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            show_error("无法启动桌宠", str(exc), parent=root)
            root.destroy()
            return
        Thread(target=server.serve_forever, daemon=True).start()
    window = PetWindow(root, behavior, profiles, inbox, server, image_api, reading_preview=args.reading_preview)

    if args.live and first_launch and server.agent_only:
        root.after_idle(window.show_connection)
    if not args.live and not args.reading_preview:
        demo(window)
    root.mainloop()


if __name__ == "__main__":
    main()
