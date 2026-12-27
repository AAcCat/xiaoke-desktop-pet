"""Offline drag playback and transparent Win32 desktop preview."""
import json
from pathlib import Path
from queue import Queue
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import desktop
from seated_drag import SeatedDrag
from sprite_layout import MIN_PERCENT, MAX_PERCENT, SpriteLayout, saved_percent
from sprite_assets import BlendedFrame, WEBP
from state import ChatMessage

ROOT = Path(__file__).resolve().parent
BEHAVIOR = json.loads((ROOT / "behaviors.json").read_bytes())
CONFIG = BEHAVIOR["seated_drag"]


@unittest.skipUnless(WEBP, "needs WebP")
class DragTest(unittest.TestCase):
    def setUp(self):
        self.drag = SeatedDrag(ROOT, CONFIG)
        self.drag.press(0, (310, 550), (100, 100))

    def test_threshold_and_anchor(self):
        d = self.drag
        d.pointer = 313, 554
        self.assertFalse(d.triggered(.149))
        self.assertTrue(d.triggered(.15))
        d.pointer = 316, 550
        self.assertTrue(d.triggered(.01))
        d.begin(1, None)
        positions = [d.position(1+i/20, 510, 690) for i in range(5)]
        self.assertEqual(positions[0], (106, 100))
        self.assertEqual(positions[-1], (48, 178))
        self.assertEqual(sorted(y for x, y in positions), [y for x, y in positions])
        d.pointer = -510, 808
        self.assertEqual(d.position(2, 510, 690), (-778, 445))

    def test_all_frames_and_release_from_swing(self):
        d = self.drag
        d.begin(0, None)
        enter, loop, land = (d.clips[k] for k in ("enter", "loop", "exit"))
        self.assertEqual((len(enter), len(loop), len(land)), (10, 60, 12))
        for i, expected in enumerate(enter + loop + loop):
            self.assertEqual(d.frame(i / 20), expected)
        d.release(6.5, loop[-1])
        for i in range(2):
            self.assertIsInstance(d.frame(6.5 + i / 20), BlendedFrame)
        for i, expected in enumerate(land):
            self.assertEqual(d.frame(6.6 + i / 20), expected)
        self.assertIsNone(d.frame(7.2))
        self.assertIsNone(d.phase)

    def test_percent_range_dpi_and_physical_anchor(self):
        d = self.drag
        d.begin(0, None)
        d.pointer = -700, 480
        self.assertEqual((MIN_PERCENT, MAX_PERCENT), (50, 300))
        for value in (50, 150, 200, 201, 250, 300):
            self.assertEqual(saved_percent(value), value)
        for bad in (False, True, 100.5, 1, 49, 301, "150", None):
            self.assertIsNone(saved_percent(bad))
        for dpi in (1, 1.25, 1.5, 1.75, 2, 2.5):
            self.assertEqual(SpriteLayout(510, 690, dpi).pixels, min(492, round(246*dpi)))
            for percent in range(MIN_PERCENT, MAX_PERCENT + 1):
                layout = SpriteLayout(510, 690, dpi, saved_percent(percent))
                self.assertEqual(layout.pixels, round(246*(percent/100)))
                self.assertAlmostEqual(layout.center[1]+102.5*layout.ratio, 482)
                pos = d.position(1, 510, 690, layout=layout)
                for i in range(2):
                    projected = pos[i]+(layout.offset[i]+CONFIG["grab_anchor"][i]*layout.pixels/246)/dpi
                    self.assertAlmostEqual(projected, d.pointer[i], delta=.51)

    def test_fast_release_and_missing_assets(self):
        d = self.drag
        d.begin(1, None)
        previous = d.frame(1.2)
        d.release(1.21, previous)
        self.assertEqual([d.frame(1.21+i/20) for i in range(5)], list(d.clips["enter"][4::-1]))
        self.assertIsNone(d.frame(1.46))
        self.assertFalse(SeatedDrag(ROOT, CONFIG, webp=False).clips)
        self.assertFalse(SeatedDrag(ROOT, dict(CONFIG, exit={})).clips)


@unittest.skipUnless(desktop.WINDOWS and WEBP, "requires Windows Tk and WebP")
class DragPreviewTest(unittest.TestCase):
    """Render actual sprites with zero opacity, synthetic gestures and a local clock."""
    def setUp(self):
        self.now = 100.
        self.enterContext(patch.object(desktop, "time", SimpleNamespace(monotonic=lambda: self.now)))
        self.enterContext(patch.object(desktop, "read_display_settings", return_value={}))
        self.enterContext(patch.object(desktop.win32, "TrayIcon", return_value=None))
        self.enterContext(patch.object(desktop.PetWindow, "tick", lambda _: None))
        draw = desktop.win32_sprite.LayeredSprite.draw
        def transparent(layer, *args, **kwargs):
            return draw(layer, *args, opacity=0)
        self.enterContext(patch.object(desktop.win32_sprite.LayeredSprite, "draw", transparent))
        self.enterContext(patch.object(desktop.BubbleLayer, "attributes",
                          lambda layer, *args: tk.Toplevel.attributes(layer, "-alpha", 0)))
        self.enterContext(patch.object(desktop, "work_area", return_value=(0, 0, 1280, 800)))
        root = tk.Tk()
        root.withdraw()
        root.attributes("-alpha", 0)
        self.errors = []
        root.report_callback_exception = lambda _, error, tb: self.errors.append(error)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        profile = desktop.Profile("demo", "peer", "小克")
        self.pet = p = desktop.PetWindow(root, BEHAVIOR, {profile.key: profile}, Queue())
        self.addCleanup(p.close)
        p.startup = None
        p.move_windows(300, 50)
        self.bot = p.bubbles["bot"]
        self.step(0)
        self.assertIsNotNone(p.sprite_layer)
        self.assertEqual(p.last_scene[2], p.reading.loop_frames[0])

    def step(self, t):
        self.now = 100. + t
        self.pet.render()
        self.pet.root.update()
        return self.pet.last_scene[0]

    def test_click_drag_queue_and_edge_landing(self):
        p = self.pet
        origin = desktop.win32.window_origin(p.root)
        p.start_drag((530, 520))
        p.drag((533, 524))
        self.step(.08)
        p.finish_drag((533, 524))
        self.assertIsNone(p.lift.phase)
        self.assertEqual(desktop.win32.window_origin(p.root), origin)
        p.start_drag((530, 520))
        p.drag((550, 520))
        self.assertEqual(self.step(.1), "drag_enter")
        self.assertEqual(self.step(.8), "drag_loop")
        ax, ay = p.sprite_layout.anchor(*CONFIG["grab_anchor"])
        self.assertEqual(desktop.win32.window_origin(p.root), (550-ax, 520-ay))
        p.apply_event({"type": "chat.message", "role": "user", "message_id": 1, "text": "你好"})
        p.apply_event({"type": "reply.prepare", "stream_part": True, "id": "turn", "text": "早",
                       "source_id": "1", "expression": "happy"})
        p.apply_event({"type": "chat.message", "role": "bot", "message_id": 2, "text": "早"})
        self.assertTrue(p.bubbles["user"].active)
        self.assertFalse(self.bot.active)
        self.assertTrue(self.bot.pending[0].reaction)
        p.drag((1279, 799))
        self.assertEqual(self.step(4.1), "drag_loop")
        p.finish_drag((1279, 799))
        final = desktop.win32.window_origin(p.root)
        bounds = p.landing_bounds()
        self.assertEqual((final[0]+bounds[2], final[1]+bounds[3]), (1280, 800))
        for i in range(len(p.lift.landing)):
            self.assertEqual(self.step(4.1 + i/20), "drag_exit")
            self.assertEqual(desktop.win32.window_origin(p.root), final)
            self.assertFalse(self.bot.active)
        t = 4.1 + len(p.lift.landing)/20
        self.assertEqual(self.step(t), "expression_enter")
        self.assertIsInstance(p.last_scene[2], BlendedFrame)
        self.assertEqual(self.step(t+.051), "expression_enter")
        self.assertIsInstance(p.last_scene[2], BlendedFrame)
        self.assertEqual(self.step(t+.12), "expression_enter")
        self.step(t+1)
        self.assertTrue(self.bot.active)
        self.assertEqual(self.bot.response_expression, "happy")
        self.assertFalse(self.bot.pending)

    def test_layered_input_neutral_reply_and_regrab(self):
        p = self.pet
        layer = p.sprite_layer
        layer.events.append(("drag", (540, 520)))
        with patch.object(desktop.win32, "cursor_position", return_value=(550, 520)), \
                patch.object(desktop.win32_sprite, "primary_button_down", return_value=True):
            p.poll_sprite_input()
            self.assertEqual(self.step(.05), "drag_enter")
            self.assertEqual(self.step(.55), "drag_loop")
        self.assertEqual(p.last_scene[2], p.lift.clips["loop"][0])
        # Compare the physical sprite anchor with the cursor inside the logical host.
        origin, scale = layer.geometry((p.width, p.height))
        left, top = desktop.win32.window_origin(p.root)
        for axis, expected in enumerate((550-left, 520-top)):
            anchor = CONFIG["grab_anchor"][axis] * layer.size[axis] / 246
            actual = (layer.position[axis] - origin[axis] + anchor) / scale
            self.assertAlmostEqual(actual, expected, delta=1)
        with patch.object(desktop.win32, "cursor_position", return_value=(550, 520)), \
                patch.object(desktop.win32_sprite, "primary_button_down", return_value=False):
            p.poll_sprite_input()
        self.assertFalse(p.layered_drag)
        self.assertEqual(len(p.lift.landing), 12)
        self.assertEqual(self.step(.6), "drag_exit")
        p.start_drag((550, 520))
        p.drag((510, 440))
        self.assertEqual(self.step(.65), "drag_enter")
        self.bot.enqueue(ChatMessage("bot", "正常回复", ("正常回复",)))
        self.assertEqual(self.step(1.25), "drag_loop")
        p.finish_drag((510, 440))
        end = 1.25 + len(p.lift.landing)/20
        self.assertEqual(self.step(end), "drag_resume")
        self.assertEqual(self.step(end+.05), "drag_resume")
        self.assertFalse(self.bot.active)
        self.assertEqual(self.step(end+.11), "speaking")
        self.assertTrue(self.bot.active)

    def test_interrupt_turn_and_head_down(self):
        p = self.pet
        p.reading.next_action = "turn"
        p.reading.action_due = self.now
        self.step(.02)
        self.assertTrue(p.reading.playing)
        p.start_drag((525, 420))
        self.assertEqual(self.step(.18), "drag_enter")
        self.assertIsNone(p.reading.playing)
        self.step(.43)
        p.finish_drag((525, 420))
        self.assertEqual(self.step(.44), "drag_exit")
        self.step(1.2)
        self.assertEqual(p.last_scene[2], p.reading.loop_frames[0])
        p.reading_return.start(self.now, "happy", None)
        self.assertEqual(self.step(1.25), "head_down")
        p.start_drag((500, 400))
        p.drag((530, 425))
        self.assertEqual(self.step(1.3), "drag_enter")
        self.assertIsNone(p.reading_return.started)

    def test_all_expression_exits_fade_once_then_resume_at_100(self):
        p = self.pet
        moods = set(BEHAVIOR["expressions"]) - {"neutral"}
        self.assertEqual(len(moods), 8)
        self.assertEqual(set(p.reading_fades), moods)
        for n, mood in enumerate(sorted(moods)):
            with self.subTest(mood=mood):
                start = n * 6
                p.reading_return.start(100 + start, mood, None)
                self.assertEqual(self.step(start), "head_down")
                self.step(start + .65)
                fade = p.reading_fades[mood]
                self.assertEqual(p.last_scene[2], fade.frames[0])
                for i in (0, 1, 24, 42, 88, 94, 99):
                    self.step(start + .7 + i / 20)
                    self.assertEqual(p.reading.playing, "reading_fade")
                    self.assertEqual(p.last_scene[2], fade.frames[i])
                self.step(start + 5.7)
                self.assertIsNone(p.reading.playing)
                self.assertEqual(p.last_scene[2], p.reading.loop_frames[100])
                self.assertNotIn("reading_fade", p.reading.actions)
        p.reading_return.start(148, "neutral", None)
        self.step(48)
        self.step(48.7)
        self.assertEqual(p.last_scene[2], p.reading.loop_frames[0])

    def test_one_reply_to_two_inputs_returns_to_reading(self):
        p = self.pet
        p.state.clock = lambda: self.now
        p.apply_event({"type": "chat.message", "role": "user", "message_id": 1, "text": "在吗"})
        run = {"action": "thinking", "id": "turn", "source_id": "1"}
        p.apply_event(dict(run, type="activity.start"))
        self.step(.8)
        p.apply_event({"type": "chat.message", "role": "user", "message_id": 2, "text": "还有件事"})
        for i in range(17, 121):
            self.step(i / 20)
        self.assertEqual(p.clip_key[1], "thinking")
        p.apply_event(dict(run, type="activity.end"))
        p.apply_event({"type": "reply.prepare", "stream_part": True, "id": "turn", "text": "我在呀",
                       "source_id": "1", "expression": "happy"})
        p.apply_event({"type": "chat.message", "role": "bot", "message_id": 3, "text": "我在呀"})
        stages = set()
        for i in range(121, 321):
            self.step(i / 20)
            stages.add(p.clip_key[1])
            if p.reading.playing == "reading_fade":
                break
        self.assertTrue({"speaking", "head_down"} <= stages)
        self.assertEqual(p.reading.playing, "reading_fade")
        self.step(i / 20 + 5.1)
        self.assertIsNotNone(p.reading.loop_started)
        self.assertEqual(p.state.current()[0], "idle")

    def test_confused_reply_and_interrupt_fade_with_new_input(self):
        p = self.pet
        p.apply_event({"type": "chat.message", "role": "user", "message_id": 1, "text": "看这里"})
        p.apply_event({"type": "reply.prepare", "stream_part": True, "id": "turn", "text": "嗯？",
                       "source_id": "1", "expression": "confused"})
        p.apply_event({"type": "chat.message", "role": "bot", "message_id": 2, "text": "嗯？"})
        stages = set()
        for i in range(150):
            self.step(i / 20)
            stages.add(p.clip_key[1])
            if p.reading.playing == "reading_fade":
                break
        self.assertTrue({"expression_enter", "speaking", "head_down"} <= stages)
        self.assertEqual(p.reading.playing, "reading_fade")
        self.assertEqual(p.reading_return.expression, "confused")
        previous = p.last_scene[2]
        p.apply_event({"type": "chat.message", "role": "user", "message_id": 3, "text": "还有一件事"})
        self.assertIsNone(p.reading.playing)
        self.assertIsInstance(p.last_scene[2], BlendedFrame)
        self.assertEqual(p.last_scene[2].previous, ROOT / previous)
        self.step(i / 20 + .1)
        self.assertEqual(p.last_scene[2], p.head_up.frames[0])

    def test_drag_interrupts_reading_fade_and_does_not_restart_it(self):
        p = self.pet
        p.reading_return.start(self.now, "surprised", None)
        self.step(.1)
        self.step(.7)
        self.step(1.9)
        previous = p.last_scene[2]
        self.assertEqual(previous, p.reading_fades["surprised"].frames[24])
        p.start_drag((420, 360))
        p.drag((430, 360))
        self.assertEqual(self.step(2), "drag_enter")
        self.assertEqual(p.last_scene[2].previous, ROOT / previous)
        self.assertIsNone(p.reading.playing)
        self.step(3)
        p.finish_drag((430, 360))
        self.step(4)
        self.assertEqual(p.last_scene[2], p.reading.loop_frames[0])

    def test_local_interaction_interrupts_fade_without_a_fake_turn(self):
        p = self.pet
        p.reading_return.start(self.now, "happy", None)
        self.step(0)
        self.step(.7)
        self.assertEqual(p.reading.playing, "reading_fade")
        with patch.object(p, "server", SimpleNamespace(add_interaction=lambda *_: "test")), \
                patch.object(p, "show_hint"):
            p.interact("pat", "ask")
        self.step(.75)
        self.assertEqual(p.clip_key[1], "head_up")
        self.assertIsInstance(p.last_scene[2], BlendedFrame)
        self.assertFalse(p.state.thinking)
        self.assertIsNone(p.reading.playing)
        p.apply_event({"type": "interaction.status", "id": "test", "status": "submitted"}, p.profile.key)

    def test_proactive_reply_interrupts_fade_without_waiting_for_user(self):
        p = self.pet
        p.reading_return.start(self.now, "sad", None)
        self.step(0)
        self.step(.7)
        self.step(1)
        p.apply_event({"type": "proactive.start", "id": "nudge"})
        self.assertIsNone(p.reading.playing)
        self.assertEqual(p.clip_key[1], "head_up")
        self.assertIsInstance(p.last_scene[2], BlendedFrame)
        self.assertFalse(p.bubbles["user"].active)
        self.step(1.1)
        self.assertEqual(p.last_scene[2], p.head_up.frames[0])

    def test_live_resize_during_messages_and_drag(self):
        p = self.pet
        p.bubbles["user"].enqueue(ChatMessage("user", "你好", ("你好",)))
        self.bot.enqueue(ChatMessage("bot", "正在测试气泡位置", ("正在测试气泡位置",)))
        for i in range(25):
            self.step(i/20)
        self.assertTrue(self.bot.active)
        original = p.sprite_layer.size
        p.settings_dialog = SimpleNamespace(winfo_exists=lambda: True,
                                           slider=SimpleNamespace(percent=50, system_percent=100, paint=lambda: None))
        for i, percent in enumerate((50, 137, 200, 250, 300)):
            p.settings_dialog.slider.percent = percent
            self.step(1.22+i*.04)
            layout = p.sprite_layout
            self.assertEqual(p.sprite_layer.size, (layout.pixels,)*2)
            for role, bubble in p.bubbles.items():
                self.assertEqual(bubble.bounds[2], layout.bubble_boundary(role == "bot"))
                self.assertAlmostEqual(bubble.layer.canvas.canvasy(0), bubble.layer.viewport[2], delta=1)
                self.assertTrue(bubble.view.text.winfo_ismapped())
                self.assertGreaterEqual(bubble.view.winfo_y(), 0)
                self.assertLessEqual(bubble.view.winfo_y()+bubble.view.winfo_height(), bubble.layer.winfo_height())
        p.settings_dialog = None
        self.step(1.4)
        self.assertEqual(p.sprite_layer.size, original)
        p.start_drag((400, 450))
        p.drag((560, 380))
        self.step(1.5)
        for i, percent in enumerate((50, 107, 151, 200, 251, 300)):
            p.display_options["sprite_percent"] = percent
            self.assertEqual(self.step(2.25 + .1*i), "drag_loop")
            layer = p.sprite_layer
            origin, dpi = layer.geometry((p.width, p.height))
            logical = desktop.win32.window_origin(p.root)
            for axis in range(2):
                anchor = CONFIG["grab_anchor"][axis]*layer.size[axis]/246
                actual = logical[axis]+(layer.position[axis]-origin[axis]+anchor)/dpi
                self.assertAlmostEqual(actual, p.lift.pointer[axis], delta=1)
        p.finish_drag((1279, 799))
        self.step(2.75 + (len(p.lift.landing)-1)/20)
        self.assertEqual(p.character_bounds(), p.landing_bounds())
        x, y = desktop.win32.window_origin(p.root)
        self.assertEqual((x+p.character_bounds()[2], y+p.character_bounds()[3]), (1280, 800))

    def test_max_zoom_fits_color_key_canvas(self):
        p = self.pet
        p.sprite_layer.close()
        p.sprite_layer = None
        with patch.object(desktop.win32_sprite, "host_geometry", return_value=((300, 50), 1.)):
            for i, percent in enumerate((150, 300, 201, 150)):
                p.display_options["sprite_percent"] = percent
                self.step(.1 * i)
                left, top, right, bottom = p.canvas.bbox("character")
                self.assertGreaterEqual(min(left, top), 0)
                self.assertLessEqual(right, p.canvas.winfo_width())
                self.assertLessEqual(bottom, p.canvas.winfo_height())
                self.assertEqual(right - left, round(246 * percent / 100))
        self.assertEqual((p.width, p.height), p.base_canvas_size)

    def test_monitor_change_during_drag_and_color_key(self):
        p = self.pet
        p.display_options["sprite_percent"] = 173
        p.start_drag((500, 420))
        p.drag((555, 470))
        self.step(.1)
        self.step(.85)
        layer = p.sprite_layer
        with patch.object(layer, "geometry", return_value=((200, 30), 2.)):
            p.drag((840, 515))
            self.step(.91)
            self.assertEqual(p.sprite_layout.dpi, 2.)
            self.assertEqual(layer.size, (426, 426))
            x, y = desktop.win32.window_origin(p.root)
            ax, ay = p.sprite_layout.anchor(*p.lift.anchor)
            self.assertEqual((x+ax, y+ay), p.lift.pointer)
        layer.close()
        p.sprite_layer = None
        self.step(1.)
        p.finish_drag((1250, 790))
        self.step(1. + (len(p.lift.landing)-1)/20)
        for actual, expected in zip(p.character_bounds(), p.landing_bounds()):
            self.assertAlmostEqual(actual, expected, delta=1)
        with patch.object(desktop, "Image", None):
            path = ROOT / "art" / "seated_idle" / "base.png"
            photo = desktop.load_sprite(path, .73)
            self.assertEqual((photo.width(), photo.height()), (180, 180))

    def test_pause_mid_speech_and_resume(self):
        p = self.pet
        self.bot.enqueue(ChatMessage("bot", "开口说话测试", ("开口说话测试",)))
        for i in range(50):
            self.step(i/20)
            if self.bot.active and self.bot.view.text.get("1.0", "end-1c"):
                break
        before = self.bot.view.text.get("1.0", "end-1c")
        self.assertTrue(before and self.bot.revealing)
        p.start_drag((500, 400))
        p.drag((530, 410))
        self.step(2.6)
        self.assertEqual(self.step(9), "drag_loop")
        self.assertEqual(self.bot.view.text.get("1.0", "end-1c"), before)
        p.finish_drag((530, 410))
        end = 9 + len(p.lift.landing)/20
        self.assertEqual(self.step(end), "drag_resume")
        self.assertEqual(self.step(end+.05), "drag_resume")
        self.assertEqual(self.step(end+.11), "speaking")
        self.assertIsNone(self.bot.paused_at)
        self.step(end+.26)
        self.step(end+.41)
        self.assertEqual(self.bot.view.text.get("1.0", "end-1c"), "开口说话测试")
