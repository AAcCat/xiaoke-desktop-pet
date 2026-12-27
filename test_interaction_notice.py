"""Offline interaction acknowledgements and notification layout."""
from queue import Queue
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import arc_menu
import agent_link
import desktop
from astrbot_plugin_claude_pet.interactions import INTERACTIONS
from sprite_layout import SpriteLayout
from receiver import Diagnostics, Receiver
from state import PetState
import ui_theme as ui


class NoticeTest(unittest.TestCase):
    def setUp(self):
        p = self.pet = desktop.PetWindow.__new__(desktop.PetWindow)
        p.root = Mock()
        p.profile = SimpleNamespace(key=("11", "22"))
        p.server = Receiver(0, "offline", {p.profile.key: None}, Queue(), Diagnostics(None))
        self.addCleanup(p.server.server_close)
        p.state = PetState({})
        p.history_dialog = None
        p.interaction_timers = {}
        p.show_hint = Mock()

    def send(self):
        p = self.pet
        p.interact("hug", "ask")
        return next(reversed(p.interaction_timers))

    def receipt(self, identifier, status, profile=None):
        return self.pet.apply_event({"type": "interaction.status", "id": identifier,
                                     "status": status}, profile or self.pet.profile.key)

    def test_note_is_one_interaction_and_one_history_record(self):
        p = self.pet
        p.interact("custom", "ask", "递一杯茶", "一起喝吗？")
        items = p.server.take_interactions(p.profile.key, supports_notes=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["note"], "一起喝吗？")
        self.assertEqual(items[0]["custom_text"], "递一杯茶")
        self.assertEqual(len(p.state.messages), 1)
        self.assertIn("附言 · 一起喝吗？", p.state.messages[-1].text)
        p.show_hint.assert_called_once_with("已发送互动")

    def test_cc_clipboard_only_on_explicit_menu_click(self):
        p = self.pet
        link = p.server.link = agent_link.SessionLink()
        link.app, link.phase = "claude", "active"
        p.interact("hug", "direct")
        p.root.clipboard_clear.assert_not_called()
        p.root.clipboard_append.assert_not_called()
        self.assertEqual(p.state.messages[-1].text, "抱抱")
        p.copy_cc_interaction(link.binding, action="pat", consent="direct")
        p.root.clipboard_clear.assert_not_called()
        link.reset_wake()
        p.copy_cc_interaction(link.binding, action="hug", consent="ask", note="今天辛苦啦")
        p.root.clipboard_append.assert_called_once_with("可以抱抱你吗？\n今天辛苦啦")
        self.assertEqual(p.state.messages[-1].text, p.root.clipboard_append.call_args.args[0])
        old = link.binding
        link.reset()
        p.copy_cc_interaction(old, action="hug", consent="direct")
        self.assertEqual(p.root.clipboard_append.call_count, 1)
        self.assertFalse(p.server.take_interactions(p.profile.key, supports_notes=True))

    def test_cc_copy_failure_preserves_manual_fallback(self):
        p = self.pet
        link = p.server.link = agent_link.SessionLink()
        link.app, link.phase = "claude", "active"
        p.root.clipboard_append.side_effect = tk.TclError()
        p.copy_cc_interaction(link.binding, action="hug", consent="direct")
        self.assertTrue(link.pending_action)
        self.assertIn("小克互动", p.show_hint.call_args.args[0])

    def test_success_is_silent_in_either_order(self):
        p = self.pet
        for order in (("submitted", "agent_started"), ("agent_started", "submitted")):
            identifier = self.send()
            p.server.take_interactions(p.profile.key)
            for status in order:
                self.assertEqual(self.receipt(identifier, status), status)
            self.assertFalse(p.interaction_timers)
            p.interaction_timeout(p.profile.key, identifier)
            p.show_hint.assert_called_once_with("已发送互动")
            p.show_hint.reset_mock()
            self.assertIn("抱抱", p.state.messages[-1].text)

    def test_out_of_order_failure_only_once_for_matching_profile(self):
        p = self.pet
        first, second = self.send(), self.send()
        self.receipt(first, "failed", ("11", "33"))
        self.receipt(second, "submitted")
        self.assertEqual(list(p.interaction_timers), [first])
        p.show_hint.reset_mock()
        self.receipt(first, "adapter_timeout")
        self.receipt(first, "adapter_timeout")
        p.show_hint.assert_called_once()
        self.assertTrue(p.show_hint.call_args.kwargs["failure"])
        self.assertIn("查询超时", p.show_hint.call_args.args[0])

    def test_unclaimed_timeout_and_missing_receipt(self):
        p = self.pet
        p.server.bridge_error = "插件口令不匹配"
        p.interaction_timeout(p.profile.key, self.send())
        p.show_hint.assert_called_with("插件口令不匹配", failure=True)
        self.assertFalse(p.server.take_interactions(p.profile.key))
        identifier = self.send()
        self.assertEqual(len(p.server.take_interactions(p.profile.key)), 1)
        p.interaction_timeout(p.profile.key, identifier)
        self.assertIn("回执超时", p.show_hint.call_args.args[0])

    def test_full_queue_does_not_replace_an_earlier_request(self):
        p = self.pet
        first = self.send()
        for _ in range(16):
            self.send()
        p.show_hint.assert_called_with("互动队列已满，请稍后再试", failure=True)
        self.assertEqual(p.server.take_interactions(p.profile.key)[0]["id"], first)
        self.assertEqual(len(p.state.messages), 16)

    def test_preview_does_not_claim_delivery(self):
        self.pet.server = None
        self.pet.interact("pat", "direct")
        self.pet.show_hint.assert_called_once_with("互动预览")
        self.assertFalse(self.pet.interaction_timers)


class MenuTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda _, exc, tb: self.errors.append(exc)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        self.enterContext(patch.object(arc_menu, "reduced_motion", return_value=True))
        self.enterContext(patch.object(arc_menu.ArcMenu, "fade",
                                       lambda window, _: window.attributes("-alpha", 0)))
        self.enterContext(patch.object(tk.Misc, "focus_force"))
        if arc_menu.WINDOWS:
            self.enterContext(patch.object(arc_menu.win32, "set_foreground_window"))
            self.enterContext(patch.object(arc_menu.win32_sprite, "primary_button_down", return_value=False))

    def open_menu(self, left=400, *, scale=1, area=(0, 0, 1200, 800), cc_copy=False):
        self.submit = Mock()
        self.menu = arc_menu.ArcMenu(self.root, (left, 250, left+200, 490), area,
                                     {"quit": Mock()}, lambda: "坐姿 · 阅读 · 自然", self.submit,
                                     scale=scale, cc_copy=cc_copy)
        self.root.update()
        self.click("interact")

    def click(self, key):
        m = self.menu
        (x, y, r, b), _ = m.buttons[key]
        m.select(key)
        m.canvas.event_generate("<Button-1>", x=(x+r)//2, y=(y+b)//2)
        self.root.update()

    def test_cc_copy_card_labels_and_hint(self):
        for scale in (1, 1.5, 2):
            self.open_menu(scale=scale, cc_copy=True)
            self.click("hug")
            self.menu.note.set("今天辛苦啦")
            canvas = self.menu.canvas
            texts = {canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"}
            self.assertTrue({"复制问句", "复制动作"} <= texts)
            self.assertIn("粘贴", canvas.itemcget(self.menu.feedback, "text"))
            self.assertLess(canvas.bbox(self.menu.feedback)[2], self.menu.width - 10*scale)
            self.click("ask")
            self.submit.assert_called_once_with(action="hug", consent="ask", note="今天辛苦啦")

    def test_all_methods_submit_once(self):
        for action in INTERACTIONS:
            for mode in arc_menu.MODES:
                with self.subTest(action=action, mode=mode):
                    self.open_menu(10 if mode == "ask" else 400)
                    if action in arc_menu.KISSES:
                        self.click("kiss")
                    self.click(action)
                    expected = dict(action=action, consent=mode, note="今天辛苦啦")
                    if action == "custom":
                        self.menu.entry.insert(0, "递一杯茶")
                        expected["custom_text"] = "递一杯茶"
                    self.menu.note_entry.insert(0, " 今天辛苦啦 ")
                    self.assertTrue(self.menu.note_entry.winfo_ismapped())
                    self.submit.assert_not_called()
                    self.click(mode)
                    self.submit.assert_called_once_with(**expected)
                    self.assertFalse(self.menu.winfo_exists())

    def test_back_validation_and_no_pillow(self):
        with patch.object(ui, "Image", None):
            self.open_menu()
            self.click("custom")
            self.menu.note.set("不能代替动作")
            self.menu.canvas.event_generate("<Button-1>", x=20, y=145)
            self.menu.canvas.event_generate("<Button-1>", x=170, y=183)
            self.root.update()
            self.assertEqual(self.menu.note.get(), "不能代替动作")
            self.assertTrue(self.menu.winfo_exists())
            self.click("ask")
            self.assertIn("互动内容", self.menu.canvas.itemcget(self.menu.feedback, "text"))
            self.click("back")
            self.click("kiss")
            self.click("kiss_lips")
            self.assertEqual(self.menu.note.get(), "")
            self.menu.note.set("茶"*201)
            self.click("direct")
            self.assertIn("200", self.menu.canvas.itemcget(self.menu.feedback, "text"))
            self.click("back")
            self.assertEqual(self.menu.stage, "actions")
            self.click("hug")
            self.submit.assert_not_called()
            self.click("ask")
            self.submit.assert_called_once_with(action="hug", consent="ask")

    def test_kiss_and_note_boundary(self):
        self.open_menu()
        self.click("kiss")
        m = self.menu
        self.assertEqual(m.action, "kiss_cheek")
        m.note.set("茶"*200)
        for key in arc_menu.KISSES:
            self.click(key)
            self.assertEqual(m.action, key)
            self.assertEqual(m.note.get(), "茶"*200)
            self.assertFalse(m.note_entry.placeholder.winfo_ismapped())
            self.assertEqual(m.canvas.itemcget(m.counter, "text"), "200 / 200")
            self.submit.assert_not_called()
        self.click("direct")
        self.submit.assert_called_once_with(action="kiss_lips", consent="direct", note="茶"*200)

    def test_dpi_hit_targets_and_negative_work_area(self):
        for dpi, percent in ((1, None), (1.25, None), (1.5, None), (2, None),
                             (1, 50), (2, 50), (1.25, 137), (1, 200)):
            with self.subTest(dpi=dpi, percent=percent):
                s = SpriteLayout(510, 690, dpi, percent, 1440 if dpi > 1 else 1080).ui_scale
                self.open_menu(-1195, scale=s, area=(-1200, 20, 0, 700))
                m = self.menu
                self.assertTrue(m.on_right)
                self.assertEqual(m.width, round(214*s))
                self.assertEqual(m.height, round(310*s))
                self.assertEqual(set(m.buttons), {*arc_menu.ACTIONS, "back"})
                self.click("custom")
                self.assertEqual(m.width, round(328*s))
                self.assertEqual(m.height, round(256*s))
                self.assertEqual(int(m.note_entry.cget("font").split()[-2]), -round(13*s))
                x, y = m.position
                self.assertTrue(-1200 <= x <= -m.width and 20 <= y <= 700-m.height)
                for key, (box, _) in m.buttons.items():
                    x, y, r, b = box
                    self.assertTrue(0 <= x < r <= m.width and 0 <= y < b <= m.height)
                    self.assertEqual(m.hit(SimpleNamespace(x=(x+r)/2, y=(y+b)/2)), key)
                m.entry.insert(0, "一起看书")
                self.click("ask")
                self.submit.assert_called_once_with(action="custom", consent="ask", custom_text="一起看书")

    def test_escape_focus_loss_and_reopen(self):
        self.open_menu()
        self.click("custom")
        m = self.menu
        m.note.set("草稿")
        m.escape()
        self.assertEqual((m.stage, m.note.get()), ("actions", ""))
        m.escape()
        self.assertEqual(m.stage, "main")
        m.escape()
        self.assertFalse(m.winfo_exists())
        self.submit.assert_not_called()
        self.open_menu()
        m = self.menu
        m.animate = True
        m.choose("hug")
        with patch.object(m, "focus_displayof", return_value=None):
            m.check_focus(None)
            m.check_focus(None)
            self.root.update_idletasks()
        self.assertTrue(m.closing)
        m.choose("direct")
        self.submit.assert_not_called()
        m.destroy()
        self.open_menu()
        self.assertIsNone(m.timer)
        self.assertIsNone(m.poll_timer)
        self.assertIsNone(m.focus_timer)
        self.assertFalse(m.note.trace_info() or m.custom.trace_info())
        self.assertIsNone(self.menu.timer)
        self.menu.close()

    @unittest.skipUnless(arc_menu.WINDOWS, "Windows position and desktop click handling")
    def test_mirrored_animation_and_submit_during_close(self):
        for left, direction in ((10, -1), (700, 1)):
            self.open_menu(left)
            m = self.menu
            m.animate = True
            clock = Mock(return_value=0.)
            with patch.object(arc_menu, "time", SimpleNamespace(monotonic=clock)), \
                    patch.object(arc_menu.win32, "move") as move, patch.object(m, "after") as after:
                m.choose("hug")
                self.assertEqual(m.pivot, 0 if direction < 0 else m.width)
                self.assertAlmostEqual(m.zoom, .98)
                self.assertEqual(m.opacity, 0)
                move.assert_called_with(m, m.position[0] + 8*direction, m.position[1])
                clock.return_value = .13
                after.call_args.args[1]()
                self.assertEqual(m.opacity, 1)
                self.assertLess(m.zoom, 1)
                clock.return_value = .16
                after.call_args.args[1]()
                self.assertEqual(m.zoom, 1)
                move.assert_called_with(m, *m.position)
                m.choose("ask")
                m.choose("direct")
                m.escape()
                self.submit.assert_called_once_with(action="hug", consent="ask")
                clock.return_value = .24
                after.call_args.args[1]()
                self.assertTrue(.98 < m.zoom < 1 and 0 < m.opacity < 1)
                clock.return_value = .33
                after.call_args.args[1]()
                self.assertFalse(m.winfo_exists())

    @unittest.skipUnless(arc_menu.WINDOWS, "Windows position and desktop click handling")
    def test_cc_online_send_and_copy_are_separate(self):
        link = agent_link.SessionLink()
        link.app, link.phase, link.cc_lease, link.cc_until = "claude", "active", "test", float("inf")
        pet = SimpleNamespace(root=self.root, note_input=Mock(), server=SimpleNamespace(link=link),
                              arc=None, menu_commands={"quit": Mock()}, menu_status=lambda: "阅读",
                              character_bounds=lambda: (120, 120, 320, 350), copy_cc_interaction=Mock(),
                              interact=Mock(), record_interaction=Mock(), show_hint=Mock(),
                              sprite_layout=SpriteLayout(510, 690, 1.25, 150))
        with patch.object(desktop, "work_area", return_value=(0, 0, 1200, 800)):
            desktop.PetWindow.show_menu(pet, 150, 180)
            self.menu = pet.arc
            self.root.update()
            self.click("interact")
            self.click("hug")
            self.assertTrue({"ask", "direct", "send_ask", "send_direct"} <= self.menu.buttons.keys())
            self.menu.note.set("辛苦啦")
            with patch.object(self.root, "after"):
                self.click("send_ask")
            self.assertEqual(link.cc_delivery[2], "可以抱抱你吗？\n辛苦啦")
            pet.record_interaction.assert_called_once_with(link.cc_delivery[2])
            pet.copy_cc_interaction.assert_not_called()
            pet.interact.assert_not_called()

    @unittest.skipUnless(arc_menu.WINDOWS, "Windows position and desktop click handling")
    def test_paired_cc_menu_uses_copy_callback(self):
        link = agent_link.SessionLink()
        link.app, link.phase = "claude", "active"
        pet = SimpleNamespace(root=self.root, note_input=Mock(), server=SimpleNamespace(link=link),
                              arc=None, menu_commands={"quit": Mock()}, menu_status=lambda: "阅读",
                              character_bounds=lambda: (120, 120, 320, 350), copy_cc_interaction=Mock(),
                              interact=Mock(), sprite_layout=SpriteLayout(510, 690, 1.25, 150))
        with patch.object(desktop, "work_area", return_value=(0, 0, 1200, 800)):
            desktop.PetWindow.show_menu(pet, 150, 180)
            self.menu = pet.arc
            self.root.update()
            self.assertTrue(self.menu.cc_copy)
            self.click("interact")
            self.click("hug")
            self.click("direct")
            pet.copy_cc_interaction.assert_called_once_with(link.binding, action="hug", consent="direct")
            pet.interact.assert_not_called()

    @unittest.skipUnless(arc_menu.WINDOWS, "Windows position and desktop click handling")
    def test_outside_press_closes_and_reopening_cancels_timers(self):
        pet = SimpleNamespace(root=self.root, note_input=Mock(), server=None, arc=None, menu_commands={"quit": Mock()},
                              character_bounds=lambda: (120, 120, 320, 350), menu_status=lambda: "阅读",
                              interact=Mock(), sprite_layout=SpriteLayout(510, 690, 1.25, 150))
        with patch.object(desktop, "work_area", return_value=(0, 0, 1200, 800)):
            desktop.PetWindow.show_menu(pet, 150, 180)
            old = pet.arc
            self.assertFalse(old.cc_copy)
            old.animate = True
            old.choose("interact")
            old.choose("pinch")
            self.assertAlmostEqual(old.scale, pet.sprite_layout.ui_scale)
            self.assertNotAlmostEqual(old.scale, pet.sprite_layout.ratio)
            old.cancel_timer("poll_timer")
            with patch.object(arc_menu.win32_sprite, "primary_button_down", return_value=True), \
                    patch.object(arc_menu.win32, "cursor_position", return_value=(1, 1)), \
                    patch.object(old, "winfo_containing", return_value=None):
                old.poll()
            self.assertTrue(old.closing)
            desktop.PetWindow.show_menu(pet, 150, 180)
            self.root.update()
            self.assertFalse(old.winfo_exists())
            self.assertIsNone(old.timer)
            self.assertEqual(pet.arc.stage, "main")
            pet.interact.assert_not_called()
            pet.arc.close()


class NoticeLayoutTest(unittest.TestCase):
    def test_long_and_short_hints_replace_all_decoration(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        canvas = tk.Canvas(root, width=510, height=690)
        other = canvas.create_rectangle(0, 0, 3, 3)
        for images in (ui.Image, None):
            with patch.object(ui, "Image", images):
                for label in ("已发送互动", "无法匹配唯一的 OneBot 平台，请检查 QQ 号和平台配置"):
                    bounds = ui.interaction_notice(canvas, 255, 468, label, 360, failure=len(label)>6)
                    items = canvas.find_withtag("hint")
                    self.assertEqual(len(items), len(canvas.find_all()) - 1)
                    self.assertEqual([canvas.itemcget(item, "text") for item in items
                                      if canvas.type(item) == "text"], [label])
                    self.assertGreater(bounds[0], 0)
                    self.assertLess(bounds[2], 510)
                    self.assertLessEqual(bounds[3], 500)
                canvas.delete("hint")
                self.assertEqual(canvas.find_all(), (other,))
