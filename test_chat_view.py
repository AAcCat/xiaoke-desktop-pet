"""Measure the real Tk text widget without showing a visible desktop pet."""
import tkinter as tk
from concurrent.futures import Future
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ui_theme as ui
from sprite_layout import SpriteLayout
from chat_view import ChatBubble, USER_ENTER_DURATION, USER_ENTER_OFFSET
from desktop import BubbleLayer, TRANSPARENT
from state import ChatMessage


class HiddenLayer(BubbleLayer):
    def attributes(self, *args):
        if args and args[0] == "-alpha":
            self.requested_alpha = args[1]
            args = ("-alpha", 0)
        return super().attributes(*args)


class BubbleFrameTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.overrideredirect(True)
        self.root.attributes("-alpha", 0)
        self.root.geometry("510x690+60+60")
        self.root.update()
        self.layer = HiddenLayer(self.root, TRANSPARENT)
        self.layer.no_alpha = True  # Keep the background inside the transparent test window.

    def make_bubble(self, role):
        options = dict(user_seconds=1, bot_seconds=8, reveal_chars_per_second=10,
                       min_display_seconds=2, reading_chars_per_second=10)
        self.bubble = ChatBubble(self.layer, role, options, None)
        self.widget = self.bubble.view.text
        self.bubble.view.winfo_containing = lambda *_: None

    def render(self, now):
        self.bubble.render(510, 690, now)
        self.root.update()

    def frame(self):
        w = self.widget
        return (w.winfo_ismapped(), w.get("1.0", "end-1c"), self.bubble.drawn_bounds,
                w.winfo_width(), w.winfo_height(), w.yview())

    def test_user_first_visible_frame_and_queued_width_changes(self):
        self.make_bubble("user")
        messages = ["你好呀", "长消息应该从第一帧就按实际宽度换行。" * 3, "第一行\n第二行\n第三行", "好"]
        for text in messages:
            self.bubble.enqueue(ChatMessage("user", text, (text,)))
        shown = []
        show = self.layer.show

        def record_show(**kwargs):
            shown.append(self.frame())
            show(**kwargs)

        with patch.object(self.layer, "show", record_show):
            for index, text in enumerate(messages):
                start = index * 2
                self.render(start)
                self.assertEqual(len(shown), index + 1)
                mapped, content, bounds, width, height, view = shown[-1]
                self.assertTrue(mapped)
                self.assertEqual(content, text)
                self.assertFalse(self.bubble.popping or self.bubble.revealing)
                self.assertEqual(width, bounds[2] - bounds[0] - 22)
                self.assertEqual(height, bounds[3] - bounds[1] - 16)
                self.assertEqual(view, (0.0, 1.0))
                pixels = int(self.widget.tk.call(self.widget._w, "count", "-update", "-ypixels", "1.0", "end"))
                self.assertEqual(height, pixels + 6)
                for offset in (0.016, 0.05, 0.1, 0.32, 0.4, 0.5):
                    self.render(start + offset)
                    self.assertEqual(self.frame(), shown[-1])
                self.render(start + 1.5)

    def test_user_enters_as_one_layer_with_full_text(self):
        self.make_bubble("user")
        for start, text in ((0, "短消息"), (2, "第二条整段出现。" * 6)):
            self.bubble.enqueue(ChatMessage("user", text, (text,)))
            self.render(start)
            self.assertTrue(self.bubble.animating)
            self.assertEqual(self.layer.opacity, 0)
            self.assertEqual(self.layer.offset_y, USER_ENTER_OFFSET)
            initial = self.frame()
            self.assertEqual(initial[:2], (True, text))
            for fraction in (.25, .5, .75, 1.01):
                previous = self.layer.opacity
                self.render(start + USER_ENTER_DURATION * fraction)
                self.assertGreater(self.layer.opacity, previous)
                self.assertEqual(self.layer.requested_alpha, self.layer.opacity)
                self.assertEqual(self.frame(), initial)
            self.assertEqual((self.layer.opacity, self.layer.offset_y), (1, 0))
            self.assertFalse(self.bubble.animating)
            self.render(start + 1.5)

    def test_reopen_same_size_after_fade(self):
        self.make_bubble("user")
        for start, text in ((0, "你好"), (3, "再见")):
            self.bubble.enqueue(ChatMessage("user", text, (text,)))
            self.render(start)
            self.assertFalse(self.layer.preparing)
            self.assertEqual(self.frame()[:2], (True, text))
            self.render(start + 0.25)
            self.render(start + 1.3)
            self.render(start + 1.6)
            self.assertFalse(self.widget.winfo_ismapped())

    def test_long_user_text_is_complete_before_scrolling(self):
        self.make_bubble("user")
        text = "自动滚动前就有全部内容。" * 70
        self.bubble.enqueue(ChatMessage("user", text, (text,)))
        self.render(0)
        self.assertEqual(self.frame()[:2], (True, text))
        self.assertLess(self.widget.yview()[1], 1)
        self.render(2.9)
        self.assertEqual(self.widget.yview()[0], 0)
        self.render(3.1)
        self.assertGreater(self.widget.yview()[0], 0)

    def test_bubble_size_uses_screen_and_own_adjustment_only(self):
        for role in ("bot", "user"):
            self.make_bubble(role)
            b = self.bubble
            b.enqueue(ChatMessage(role, "测试", ("测试",)))
            self.render(0)
            for side, dpi, target in ((1080, 1, 13), (2160, 1.5, 28)):
                for percent in (80, 100, 120):
                    b.options["bubble_percent"] = percent
                    for portrait in (50, 150, 200, None):
                        layout = SpriteLayout(510, 690, dpi, portrait, side)
                        b.set_sprite_layout(layout)
                        self.root.update()
                        self.assertEqual(int(b.text_font.cget("size")), -round(target/dpi*percent/100))
                        self.assertEqual(b.bounds[2], layout.bubble_boundary(role == "bot"))
                        self.assertAlmostEqual(13*layout.ui_scale*dpi, target)
            b.view.destroy()
            self.layer.withdraw()

    def test_active_bubbles_reflow_on_font_change_only(self):
        for role in ("bot", "user"):
            self.make_bubble(role)
            b = self.bubble
            text = "两边气泡都要按字号正确换行。" * 12
            b.options.update(reveal_chars_per_second=100, bubble_percent=110, user_seconds=0)
            b.enqueue(ChatMessage(role, text, (text,)))
            for tick in range(25):
                self.render(tick / 10)
            layout = SpriteLayout(510, 690, 1, 150, 1080)
            self.assertTrue(b.active)
            b.set_sprite_layout(layout)
            original = b.scale, b.dx, b.dy, b.bounds[2]
            heights = {}
            for percent in (80, 160, 100):
                b.options["font_percent"] = percent
                b.set_sprite_layout(layout)
                self.root.update()
                self.assertEqual((b.scale, b.dx, b.dy, b.bounds[2]), original)
                self.assertEqual(int(b.text_font.cget("size")), -round(13*b.scale*percent/100))
                self.assertEqual(self.widget.get("1.0", "end-1c"), text)
                heights[percent] = b.pixels(self.widget)
                self.assertGreaterEqual(b.text_bounds[2], b.text_font.metrics("linespace"))
            self.assertLess(heights[80], heights[100])
            self.assertLess(heights[100], heights[160])
            b.view.destroy()
            self.layer.withdraw()

    def test_bot_scale_and_pop_anchor(self):
        self.make_bubble("bot")
        b = self.bubble
        b.enqueue(ChatMessage("bot", "好", ("好",)))
        self.render(0)
        for dpi, percent in ((1, None), (1.25, None), (1.5, None), (2, None),
                             (2, 50), (1, 137), (1, 200)):
            layout = SpriteLayout(510, 690, dpi, percent)
            b.set_sprite_layout(layout)
            s = layout.ui_scale
            self.assertEqual(int(b.text_font.cget("size")), -round(13*s))
            left, right, boundary, _ = b.bounds
            self.assertAlmostEqual(right-left, 80*s, delta=1)
            self.assertAlmostEqual(b.tail_x-left, 32*s)
            with patch.object(ui, "Image", None):
                for progress in (0, .25, .57, .78, 1):
                    b.draw_pop(510, progress)
                    ids = b.canvas.find_withtag("speech")
                    self.assertGreaterEqual(len(ids), 2)
                    for item in ids[:2]:
                        xy = b.canvas.coords(item)
                        tip = max(zip(xy[::2], xy[1::2]), key=lambda p: p[1])
                        self.assertAlmostEqual(tip[0], b.tail_x)
                        self.assertGreater(tip[1], boundary)
                    self.assertGreaterEqual(self.layer.content_bounds[0], 0)
                    self.assertLessEqual(self.layer.content_bounds[2], 510)
            self.assertEqual(b.drawn_bounds[::2], (left, right))

    def test_bot_long_wrap(self):
        self.make_bubble("bot")
        b = self.bubble
        text = "这是一段很长的消息。" * 60
        b.options["reveal_chars_per_second"] = 10000
        b.enqueue(ChatMessage("bot", text, (text,)))
        for now in (0, .02, .4, .52, .65):
            self.render(now)
        self.assertEqual(self.frame()[:2], (True, text))
        self.assertGreater(self.widget.yview()[0], 0)
        self.assert_at_bottom()
        left, right, _, _ = b.bounds
        self.assertAlmostEqual(b.tail_x-left, .35*(right-left))
        self.assertIn("speech", self.widget.tag_names("1.0"))
        self.assertEqual(str(self.widget.tag_cget("speech", "justify")), "center")

    def assert_at_bottom(self):
        w = self.widget
        self.assertEqual(w.yview()[1], 1)
        info = w.dlineinfo("end-1c")
        self.assertIsNotNone(info)
        self.assertLessEqual(info[1] + info[3], w.winfo_height())

    def start_reply(self, text, speed=10):
        self.make_bubble("bot")
        b = self.bubble
        b.options["reveal_chars_per_second"] = speed
        b.enqueue(ChatMessage("bot", text, (text,)))
        for now in (0, .02, .4):
            self.render(now)
        return b

    @patch("chat_view.reduced_motion", return_value=False)
    def test_reserve_and_manual_resume(self, _):
        prefix = "1\n2\n3\n4\n5"
        b = self.start_reply(prefix + "\n6\n7")
        for i in range(1, 10):
            self.render(.41 + i/10)
        self.render(1.35)
        self.assertEqual(self.frame()[1], prefix)
        self.assertTrue(0 < -self.widget.winfo_y() < b.line)
        self.render(1.41)
        self.assertEqual(self.frame()[1], prefix + "\n")
        self.assertEqual(self.widget.winfo_y(), 0)
        self.assert_at_bottom()
        with patch("chat_view.time.monotonic", return_value=1.41):
            b.wheel(SimpleNamespace(num=4))
        for now in (1.52, 1.63, 1.74, 5.40):
            self.render(now)
            self.assertLess(self.widget.yview()[1], 1)
            self.assertIsNone(b.bottom_at)
        self.render(5.42)
        self.assert_at_bottom()
        self.assertEqual(b.bottom_at, 5.42)

    @patch("chat_view.reduced_motion", return_value=True)
    def test_stream_mixed_wrap(self, _):
        text = "中，A🙂\n\n" * 4 + "连续折行" * 35
        b = self.start_reply(text, 22)
        for i in range(1, 201):
            b.options["reveal_chars_per_second"] = 22 if i < 25 else 100
            self.render(.4 + i*.02)
            self.assert_at_bottom()
            self.assertEqual(self.widget.winfo_y(), 0)
            if not b.revealing:
                break
        self.assertEqual(self.frame()[1], text)
        w = self.widget
        self.assertEqual(int(w.tk.call(w._w, "count", "-displaylines", "@0,0", "end")), 5)

    def test_media_reflow(self):
        job = Future()
        self.make_bubble("bot")
        b = self.bubble
        b.view.loader = SimpleNamespace(load=lambda ref: job)
        b.options["reveal_chars_per_second"] = 100
        text = "行\n" * 7
        b.enqueue(ChatMessage("bot", text, (text, object(), "尾")))
        for now in (0, .02, .4, .55, .7):
            self.render(now)
        self.assert_at_bottom()
        job.set_result(SimpleNamespace(native_format="ppm", note="",
                                       bubble=b"P6\n20 100\n255\n" + b"x"*6000))
        b.view.after_cancel(b.view.timer)
        b.view.poll_images()
        self.render(.72)
        self.assertEqual(len(b.view.photos), 1)
        self.assert_at_bottom()
        b.set_sprite_layout(SpriteLayout(110, 160))
        self.root.update()
        b.render(110, 160, .74)
        self.root.update()
        self.assert_at_bottom()

    def test_bot_keeps_pop_and_typewriter(self):
        self.make_bubble("bot")
        self.bubble.enqueue(ChatMessage("bot", "你好呀", ("你好呀",)))
        self.render(0)
        self.assertTrue(self.bubble.popping)
        self.assertFalse(self.widget.winfo_ismapped())
        self.render(0.02)
        self.render(0.4)
        self.assertEqual(self.frame()[:2], (True, ""))
        self.render(0.51)
        self.assertEqual(self.frame()[1], "你")
        self.render(0.62)
        self.render(0.73)
        self.assertEqual(self.frame()[1], "你好呀")
