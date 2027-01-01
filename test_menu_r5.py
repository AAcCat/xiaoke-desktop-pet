"""R5.1 runtime contracts with transparent Tk windows and in-memory services."""
import gc
import io
import json
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import arc_menu
import agent_link
import desktop
from napcat_alert import panel as monitor
from napcat_alert.config import Config, Source
from napcat_alert.popup import notification_surface
from sprite_layout import SpriteLayout
from state import ChatMessage
import ui_panels
import ui_theme as ui

TEST_BOT, TEST_PEER = "1" * 9, "2" * 9


def tearDownModule():
    # Dispose Tk cycles on the main thread before later receiver tests start workers.
    gc.collect()


class DisplayScaleTest(unittest.TestCase):
    def test_physical_text_and_bitmap_targets(self):
        cases = ((1080, (1, 1.25, 1.5), 13), (1440, (1.25,), 18), (2160, (1, 1.5, 2), 28))
        for side, scales, target in cases:
            for dpi in scales:
                layout = SpriteLayout(510, 690, dpi, short_side=side)
                self.assertAlmostEqual(13*layout.ui_scale*dpi, target)
                self.assertAlmostEqual(layout.pixels, 246*target/13, delta=.5)
                for percent in (50, 133, 150, 200, 201, 300):
                    manual = SpriteLayout(510, 690, dpi, percent, side)
                    self.assertEqual(manual.pixels, round(246*percent/100))
                    self.assertAlmostEqual(manual.ui_scale, layout.ui_scale)
        for h, target in ((600, 12), (4320, 42)):
            self.assertEqual(round(13*SpriteLayout(510, 690, short_side=h).ui_scale), target)

    def test_manual_preview_repositions_without_rebuilding_panels(self):
        p = Mock(width=510, height=690, scale_preview=False, bubbles={},
                 sprite_layout=SpriteLayout(510, 690, 1, short_side=1080))
        p.sprite_layer.geometry.return_value = ((0, 0), 1)
        p.settings_dialog.slider.percent = 150
        p.settings_dialog.slider.system_percent = 100
        with patch.object(desktop, "WINDOWS", True), \
                patch.object(desktop, "win32_sprite", create=True) as screen:
            screen.monitor_short_side.return_value = 1080
            self.assertFalse(desktop.PetWindow.update_sprite_layout(p))
            self.assertEqual(p.sprite_layout.pixels, 369)
            self.assertEqual(p.root.ui_scale, 1)
            p.settings_dialog = None
            p.display_options = {"sprite_percent": 150}
            self.assertTrue(desktop.PetWindow.update_sprite_layout(p))
            self.assertFalse(desktop.PetWindow.update_sprite_layout(p))
            p.rescale_panels.assert_not_called()
            screen.monitor_short_side.return_value = 2160
            self.assertTrue(desktop.PetWindow.update_sprite_layout(p))
            p.rescale_panels.assert_called_once_with()
            self.assertEqual(p.sprite_layout.pixels, 369)
            self.assertAlmostEqual(p.root.ui_scale, 28/13)

    @unittest.skipUnless(ui.Image, "requires Pillow")
    def test_notification_uses_matching_avatar(self):
        directory = Path(monitor.__file__).parent / "portraits"
        faces = set()
        for name in ("claude", "cat", "generic"):
            tile = notification_surface(directory/(name+".bmp"), 500, 132)
            self.assertEqual(tile.getpixel((300, 80)), (255, 249, 240))
            faces.add(tile.crop((28, 25, 114, 111)).tobytes())
        self.assertEqual(len(faces), 3)


@unittest.skipUnless(desktop.WINDOWS, "requires Windows Tk")
class MonitorInputTest(unittest.TestCase):
    def test_account_form_recovers_keyboard_after_focus_loss(self):
        import ctypes as ct
        from ctypes import wintypes as wt

        win = desktop.win32
        get_focus = win.bind(win.user32, "GetFocus", wt.HWND)
        set_focus = win.bind(win.user32, "SetFocus", wt.HWND, wt.HWND)
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.overrideredirect(True)
        root.attributes("-alpha", 0)
        root.update()
        win.disable_activation(root)
        self.enterContext(patch.object(ui_panels, "reduced_motion", return_value=True))
        self.enterContext(patch.object(ui_panels.Panel, "attributes",
                                      lambda d, *args: tk.Toplevel.attributes(d, "-alpha", 0)))
        service = SimpleNamespace(config=Config(enabled=False), run=None, error="")
        service.save = lambda config: setattr(service, "config", config)
        panel = monitor.MonitorPanel(root, service)
        self.addCleanup(panel.close)

        def type_account(form):
            root.update()
            self.assertIs(root.grab_current(), form)
            fields = [w for w in form.sheet.winfo_children() if isinstance(w, tk.Entry)]
            self.assertEqual(len(fields), 4)
            self.assertIs(root.focus_get(), fields[0])
            for field, value in zip(fields, ("demo", "3000", "test", "123456")):
                # The user can switch away to copy an HTTP token or port.
                set_focus(None)
                root.update()
                field.event_generate("<ButtonPress-1>", x=5, y=5)
                field.event_generate("<ButtonRelease-1>", x=5, y=5)
                root.update()
                self.assertEqual(win.get_ancestor(get_focus(), win.GA_ROOT), win.window_handle(form))
                self.assertIs(root.focus_get(), field)
                for char in value:
                    form.event_generate("<KeyPress>", keysym=char)
                self.assertEqual(field.get(), value)
            self.assertEqual(fields[2]["show"], "*")
            SurfaceTest.click(form, "添加账号")

        with patch.object(ui_panels.Form, "wait_window", type_account):
            panel.add_account()
        self.assertEqual(service.config.sources, (Source("demo", 3000, "test", "123456"),))
        self.assertIsNone(root.grab_current())


class SurfaceTest(unittest.TestCase):
    def setUp(self):
        self.root = root = tk.Tk()
        root.attributes("-alpha", 0)
        root.geometry("510x690+420+50")
        root.update()
        errors = []
        root.report_callback_exception = lambda _, error, tb: errors.append(error)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        self.addCleanup(root.destroy)
        self.enterContext(patch.object(ui_panels, "reduced_motion", return_value=True))
        self.enterContext(patch.object(tk.Misc, "focus_force", return_value=None))
        self.enterContext(patch.object(ui_panels.Panel, "attributes",
                                      lambda d, *args: tk.Toplevel.attributes(d, "-alpha", 0)))
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pet = desktop.PetWindow.__new__(desktop.PetWindow)
        self.pet.root = root
        self.pet.profile = desktop.Profile(TEST_BOT, TEST_PEER, "小克")
        self.pet.display_options = dict(json.loads((desktop.ROOT/"behaviors.json").read_bytes())["bubbles"],
                                        posture_minutes=15, thinking_seconds=180, auto_posture=False,
                                        qq_emotion_images=False, sprite_percent=None, bubble_percent=100,
                                        font_percent=100)
        self.pet.display_defaults = dict(self.pet.display_options)

    @staticmethod
    def find_button(panel, title):
        panel.update()  # Map embedded button windows before synthesizing input.
        for child in panel.sheet.winfo_children():
            if isinstance(child, tk.Canvas) and child.winfo_ismapped() and any(child.type(i) == "text" and child.itemcget(i, "text") == title
                                                    for i in child.find_all()):
                return child
        raise AssertionError(title)

    @staticmethod
    def click(panel, title):
        SurfaceTest.find_button(panel, title).event_generate("<Button-1>", x=5, y=6)

    def test_main_menu_status_commands_and_close(self):
        self.enterContext(patch.object(arc_menu, "reduced_motion", return_value=True))
        self.enterContext(patch.object(arc_menu.ArcMenu, "fade", lambda m, a: m.attributes("-alpha", 0)))
        self.enterContext(patch.object(arc_menu.ArcMenu, "poll"))
        if desktop.WINDOWS:
            self.enterContext(patch.object(arc_menu.win32, "set_foreground_window"))
        commands = {k: Mock() for k in ("history", "settings", "connection", "monitor", "quit")}
        for action in ("close", "settings"):
            m = arc_menu.ArcMenu(self.root, (510, 200, 750, 440), (0, 0, 1920, 1080), commands,
                                 lambda: "坐姿 · 阅读 · 自然", Mock(), scale=1.25)
            self.assertEqual(set(m.buttons), {"interact", "close", *commands})
            self.assertEqual(m.width, round(232*1.25))
            self.assertEqual(m.canvas.itemcget(m.title_item, "text"), "坐姿 · 阅读 · 自然")
            m.choose(action)
            self.assertFalse(m.winfo_exists())
        commands["settings"].assert_called_once()
        commands["quit"].assert_not_called()

    def test_history_limit_filter_and_follow(self):
        d = ui_panels.HistoryPanel(self.root, None, "小克")
        d.present()
        for i in range(101):
            d.add_message(ChatMessage("interaction", str(i), (str(i),)))
        d.add_message(ChatMessage("user", "你好", ("你好",)))
        self.assertEqual(len(d.cards), 100)
        self.root.after(55, self.root.quit)
        self.root.mainloop()
        self.assertEqual(d.viewport.yview()[1], 1)
        d.select(1)
        self.root.update()
        self.assertFalse(d.cards[-1][0].winfo_ismapped())
        self.assertTrue(d.cards[-2][0].winfo_ismapped())
        d.select(0)
        self.root.update()
        self.assertTrue(d.cards[-1][0].winfo_ismapped())

    def test_cross_monitor_drafts_and_unsaved_trial_speed(self):
        p = self.pet
        p.history_dialog = p.images = None
        p.panel_positions = {}
        p.sprite_layout = SpriteLayout(510, 690, 1, short_side=1080)
        p.character_bounds = lambda: (100, 100, 325, 320)
        p.settings_dialog = None
        p.try_read = Mock()
        p.show_settings()
        d = p.settings_dialog
        d.variables["reveal_chars_per_second"].set("64")
        d.variables["bubble_percent"].set("110")
        d.variables["font_percent"].set("133")
        d.variables["qq_emotion_images"].set(True)
        d.select(1)
        self.root.ui_scale = 28/13
        p.sprite_layout = SpriteLayout(510, 690, 1, short_side=2160)
        p.rescale_panels()
        d = p.settings_dialog
        self.assertEqual(d.page, 1)
        self.assertTrue(d.variables["qq_emotion_images"].get())
        self.assertEqual(d.slider.readout.get(), "自动 215%")
        self.assertIsNone(d.slider.percent)
        self.assertFalse(d.slider.invalid)
        d.try_read()
        p.try_read.assert_called_once_with(d, 64, 110, 133)
        d.dismiss()
        self.assertEqual(p.display_options["bubble_percent"], 100)
        self.assertEqual(p.display_options["font_percent"], 100)
        self.assertFalse(p.display_options["qq_emotion_images"])
        self.assertEqual(p.display_options["reveal_chars_per_second"], 12)

    def test_trial_replay_disposes_layer_without_changing_options(self):
        from test_chat_view import HiddenLayer
        p = self.pet
        p.width, p.height = 510, 690
        p.sprite_layout = SpriteLayout(p.width, p.height)
        d = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults, Mock(), trial=p.try_read)
        d.present()
        d.select(1)
        d.variables["reveal_chars_per_second"].set("100")
        d.variables["font_percent"].set("146")

        def hidden(*args):
            layer = HiddenLayer(*args)
            layer.no_alpha = True
            return layer

        with patch.object(desktop, "BubbleLayer", side_effect=hidden):
            d.try_read()
            self.root.update()
            first = d.trial_layer
            self.assertTrue(first.winfo_exists())
            d.try_read()
            self.assertFalse(first.winfo_exists())
            d.dismiss()
            self.root.update()
            self.assertFalse(d.trial_layer.winfo_exists())
        self.assertEqual(p.display_options["reveal_chars_per_second"], 12)
        self.assertEqual(p.display_options["font_percent"], 100)

    def test_restore_bubble_page_only(self):
        p = self.pet
        expected = dict(reveal_chars_per_second=12, min_display_seconds=1, reading_chars_per_second=18,
                        bot_seconds=10, user_seconds=5, bubble_percent=100, font_percent=100)
        self.assertEqual({k: p.display_defaults[k] for k in expected}, expected)
        p.display_options.update(reveal_chars_per_second=22, min_display_seconds=2.5, reading_chars_per_second=30,
                                 bot_seconds=25, user_seconds=20, bubble_percent=110, font_percent=142,
                                 sprite_percent=150)
        panel = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults, Mock())
        panel.present()
        panel.select(1)
        panel.variables["speaking_tail_seconds"].set("3")
        panel.set_access_draft({"access_mode": "agent"})
        self.root.update()
        controls = next(w for w in panel.sheet.winfo_children() if isinstance(w, tk.Frame))
        controls.winfo_children()[0].event_generate("<Button-1>", x=5, y=5)
        self.assertEqual({k: float(panel.variables[k].get()) for k in expected}, expected)
        self.assertEqual(panel.slider.percent, 150)
        self.assertEqual(panel.variables["speaking_tail_seconds"].get(), "3")
        self.assertEqual(panel.access_draft, {"access_mode": "agent"})
        self.assertEqual(p.display_options["reveal_chars_per_second"], 22)
        self.assertEqual(p.display_options["font_percent"], 142)
        panel.destroy()

    def test_bubble_layout_and_embedded_backgrounds_across_scales(self):
        p = self.pet
        for scale in (.85, 1, 1.25, 28/13/1.5, 1.5, 28/13):
            with self.subTest(scale=scale):
                panel = ui_panels.SettingsPanel(
                    self.root, p.display_options, p.display_defaults, Mock(),
                    target=(scale, (0, 0, 3840, 2160)))
                try:
                    panel.present()
                    panel.select(1)
                    panel.update()
                    self.assertAlmostEqual(panel.ui_scale, scale)
                    self.assertTrue(all(b["bg"] == ui.TAB for b in panel.tab_buttons))
                    trial = self.find_button(panel, "试读长消息")
                    self.assertEqual(trial["bg"], ui.CARD)
                    self.assertEqual(int(trial["highlightthickness"]), 0)
                    self.assertEqual(int(trial["bd"]), 0)
                    for event in ("<Enter>", "<Leave>"):
                        trial.event_generate(event)
                        self.assertEqual(trial["bg"], ui.CARD)
                    sheet = panel.sheet
                    rows = sorted((y, key, label, unit)
                                  for key, (page, y, label, unit) in ui_panels.FIELD_PAGES.items()
                                  if page == 1)
                    self.assertEqual(len(rows), 7)
                    self.assertEqual(rows[-1][1], "font_percent")
                    text_items = [item for item in sheet.find_withtag("page1")
                                  if sheet.type(item) == "text"]
                    previous_bottom = panel.coords(0, 122)[1]
                    for y, key, label, unit in rows:
                        track = panel.sliders[key]
                        self.assertTrue(track.winfo_ismapped())
                        self.assertTrue(track.entry.winfo_ismapped())
                        self.assertLess(track.winfo_x() + track.winfo_width(),
                                        panel.p(346))
                        labels = [sheet.bbox(i) for i in text_items
                                  if abs(sheet.coords(i)[1] - panel.coords(0, y)[1]) <= panel.p(12)]
                        self.assertEqual(len(labels), 2)
                        self.assertTrue(any(sheet.itemcget(i, "text") == label for i in text_items))
                        self.assertLess(max(box[2] for box in labels), track.winfo_x())
                        top = min(track.winfo_y(), track.entry.winfo_y(),
                                  *(box[1] for box in labels))
                        bottom = max(track.winfo_y() + track.winfo_height(),
                                     track.entry.winfo_y() + track.entry.winfo_height(),
                                     *(box[3] for box in labels))
                        self.assertGreaterEqual(top, previous_bottom)
                        previous_bottom = bottom
                    card = next(i for i in sheet.find_withtag("page1")
                                if sheet.type(i) == "polygon" and sheet.itemcget(i, "fill") == ui.CARD)
                    left, top, right, bottom = sheet.bbox(card)
                    self.assertLess(previous_bottom, top)
                    self.assertLess(bottom, sheet.bbox(panel.rule)[1])
                    self.assertGreater(trial.winfo_y(), top)
                    self.assertLess(trial.winfo_y() + trial.winfo_height(), bottom)
                    self.assertLess(trial.winfo_x() + trial.winfo_width(), right)
                    hint = next(i for i in text_items if "最长停留填 0" in sheet.itemcget(i, "text"))
                    self.assertLess(sheet.bbox(hint)[2], trial.winfo_x())
                    panel.select(4)
                    panel.update_idletasks()
                    for button in (*panel.filters.scopes.values(), panel.filters.enabled,
                                   *panel.filters.presets):
                        self.assertEqual(button["bg"], ui.PAPER)
                    panel.select(5)
                    panel.update_idletasks()
                    for button in panel.picture_buttons.values():
                        self.assertEqual(button["bg"], ui.SUB)
                finally:
                    panel.destroy()

    def test_secret_entry_button_matches_field(self):
        panel = ui_panels.Form(self.root, "测试", "settings", 240)
        try:
            entry = panel.entry("测试口令", 100, "demo", secret=True)
            panel.present()
            panel.update()
            eye = self.find_button(panel, "")
            self.assertEqual(eye["bg"], entry["bg"])
            self.assertEqual(entry["readonlybackground"], entry["bg"])
            face = next(i for i in eye.find_all() if eye.type(i) == "polygon")
            eye.event_generate("<Enter>")
            eye.event_generate("<Leave>")
            self.assertEqual(eye.itemcget(face, "fill"), entry["bg"])
            self.click(panel, "")
            self.assertEqual(entry["show"], "")
        finally:
            panel.destroy()

    def test_font_percent_trial_validation(self):
        trial = Mock()
        p = self.pet
        panel = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults,
                                        Mock(), trial=trial)
        try:
            panel.present()
            panel.select(1)
            slider = panel.sliders["font_percent"]
            self.assertEqual((slider.low, slider.high, slider.step, slider.value),
                             (80, 160, 1, 100))
            with patch.object(ui_panels, "show_error") as error:
                for raw in ("", "79", "161", "nan", "abc"):
                    with self.subTest(raw=raw):
                        slider.variable.set(raw)
                        self.assertTrue(slider.invalid)
                        panel.try_read()
                        trial.assert_not_called()
                        self.assertIn("正文字号", error.call_args.args[1])
                self.assertEqual(error.call_count, 5)
            for value in (80, 100, 160):
                slider.set(value)
                self.assertFalse(slider.invalid)
                panel.try_read()
                trial.assert_called_with(panel, 12, 100, value)
            self.assertEqual(p.display_options["font_percent"], 100)
        finally:
            panel.destroy()

    def _assert_access_panel_bounds(self, panel):
        sheet = panel.sheet
        sheet.update_idletasks()
        # Allow four design pixels for outlines and Tk's text bounding boxes.
        for item in sheet.find_all():
            if "frame" in sheet.gettags(item) or sheet.itemcget(item, "state") == "hidden":
                continue
            box = sheet.bbox(item)
            if not box or box[1] < panel.p(76):
                continue
            with self.subTest(title=panel.title(), kind=sheet.type(item), box=box):
                self.assertGreaterEqual(box[0], panel.p(20))
                self.assertLessEqual(box[2], panel.p(panel.panel_width - 20))

    def test_access_layout_across_scales(self):
        setup = desktop.access_setup
        decisions = []

        def visit(panel, focus=None):
            panel.present()
            self._assert_access_panel_bounds(panel)
            if panel.title() == "Claude Code · 桌面版兼容":
                self.find_button(panel, "安装兼容入口")
                self.find_button(panel, "移除兼容入口")
                with patch.object(setup.filedialog, "askdirectory", return_value=str(self.temp/"cc")), \
                        patch.object(setup.messagebox, "askokcancel", return_value=False):
                    self.click(panel, "安装兼容入口")
                    self.assertFalse(agent_link.claude_user_settings().exists())
            if panel.title() == "Claude Code · 主动互动":
                self.click(panel, "记住配对会话")
                self.assertEqual(server.link.remember, server.link.phase == "active")
                self._assert_access_panel_bounds(panel)
            if panel.title() == "反重力 · 主动互动":
                self.find_button(panel, "安装全局侧栏")
                self.find_button(panel, "移除全局版")
                self.find_button(panel, "移除旧项目版")
                with patch.object(setup.messagebox, "askokcancel", return_value=False), \
                        patch.object(setup.filedialog, "askdirectory", return_value="") as picker:
                    self.click(panel, "安装全局侧栏")
                    picker.assert_not_called()
                    self.click(panel, "移除旧项目版")
                    picker.assert_called_once()
                with patch.object(setup.messagebox, "askokcancel", return_value=True):
                    self.click(panel, "安装全局侧栏")
                    self.assertTrue(setup.agy_interaction.global_installed(self.temp/"agy_interaction.py"))
                    self._assert_access_panel_bounds(panel)
                    self.click(panel, "移除全局版")
                    self.assertFalse(setup.agy_interaction.global_directory().exists())
                self.find_button(panel, "记住配对会话")
                self.find_button(panel, "自动恢复主动互动")
                if server.link.phase == "active":
                    self.click(panel, "记住配对会话")
                    self.click(panel, "自动恢复主动互动")
                    self.assertTrue(server.link.remember)
                    self.assertEqual(server.link.auto_wake, server.link.read_reply)
                    self._assert_access_panel_bounds(panel)
            if panel.title() == "反重力 · 同步回复":
                self.assertEqual(str(panel.transient()), str(panel.master))
                self.assertTrue(any(focus.type(i) == "text" and focus.itemcget(i, "text") == "取消"
                                    for i in focus.find_all()))
                self.click(panel, decisions.pop(0))
                return
            if panel.title() == "AstrBot + NapCat 接入":
                for step in range(2, 5):
                    with self.subTest(step=step):
                        self.click(panel, "下一步")
                        self._assert_access_panel_bounds(panel)
                        if step == 3:
                            self.assertEqual(self.find_button(panel, "复制口令")["bg"], ui.CARD)
            panel.destroy()

        server = SimpleNamespace(server_port=18765, link=agent_link.SessionLink(), bridge_status=lambda _: "已连接",
                                 diagnostics=SimpleNamespace(snapshot=lambda: (1, 1, "自检成功")))
        server.link.configure_memory("test", self.temp, None, lambda record: None)
        (self.temp/"agy_interaction.py").write_text("# test")
        self.enterContext(patch.object(Path, "home", return_value=self.temp))
        with patch.object(ui_panels.Form, "modal", visit), \
                patch.object(ui_panels, "panel_area", return_value=(0, 0, 3840, 2160)):
            for scale in (1, 28/13/1.5, 28/13):
                with self.subTest(scale=scale):
                    self.root.ui_scale = scale
                    setup.first_run(self.root, self.temp)
                    setup.qq_steps(self.root, dict(bot="11", peer="22", port=18765, secret="demo"))
                    setup.agent_steps(self.root, setup.agent_prompt(self.temp, 18765))
                    panel = setup.agent_diagnostics(self.root, self.temp, server, self.pet)
                    self._assert_access_panel_bounds(panel)
                    self.assertEqual(self.find_button(panel, "复制表情提示词")["bg"], ui.CARD)
                    self.click(panel, "桌面版兼容")
                    self.click(panel, "互动与记忆")
                    self.click(panel, "开始配对")
                    link = server.link
                    self.assertEqual((link.app, link.phase), ("claude", "waiting"))
                    self.pet.server = server
                    agent_link.LinkEvent("claude", "c"*64, "pair", "a"*32).apply(self.pet)
                    panel.after(450, panel.quit)
                    panel.mainloop()
                    self._assert_access_panel_bounds(panel)
                    self.click(panel, "确认连接")
                    self.click(panel, "互动与记忆")
                    self.assertTrue(link.remember)
                    self.click(panel, "暂停同步")
                    self.assertEqual(link.phase, "paused")
                    self.click(panel, "恢复同步")
                    self.click(panel, "断开会话")
                    self.assertEqual(link.phase, "idle")
                    self.assertEqual(len(panel.tab_buttons), 2)
                    with patch.object(panel, "clipboard_clear"), \
                            patch.object(panel, "clipboard_append") as copy:
                        self.click(panel, "其他应用 · 复制提示词")
                        copy.assert_called_once_with(setup.agent_prompt(self.temp, 18765))
                        self.assertIn("agent_client.py", copy.call_args.args[0])
                    self.assertEqual(link.phase, "idle")
                    self.click(panel, "开始配对")
                    self.click(panel, "取消配对")
                    self.assertEqual(link.phase, "idle")
                    self.click(panel, "反重力 · 试用")
                    self.click(panel, "主动互动 · 设置侧栏")
                    self.click(panel, "开始配对")
                    self.assertEqual(link.app, agent_link.AG)
                    agent_link.LinkEvent(agent_link.AG, "a"*64, "pair", "0"*32, step="1").apply(self.pet)
                    panel.after(450, panel.quit)
                    panel.mainloop()
                    decisions.extend(("取消", "含回复" if scale == 1 else "仅提问和状态"))
                    self.click(panel, "确认连接")
                    self.assertEqual(link.phase, "pending")
                    self.assertFalse(link.read_reply)
                    self.click(panel, "确认连接")
                    self.assertFalse(decisions)
                    self.assertEqual(link.phase, "active")
                    self.assertEqual(link.read_reply, scale == 1)
                    self.click(panel, "主动互动 · 设置侧栏")
                    self._assert_access_panel_bounds(panel)
                    self.click(panel, "断开会话")
                    self.assertFalse(link.read_reply)
                    panel.destroy()

    def test_setup_and_local_probes(self):
        def complete(panel, focus):
            panel.present()
            if panel.title() == "欢迎使用小克桌宠":
                self.click(panel, "1  ·  AstrBot + NapCat 接入模式")
                return
            fields = [w for w in panel.sheet.winfo_children() if isinstance(w, tk.Entry)]
            fields[0].insert(0, TEST_BOT)
            fields[1].insert(0, TEST_PEER)
            self.click(panel, "下一步")
            with patch.object(panel.sheet, "clipboard_append") as copy, patch.object(panel.sheet, "clipboard_clear"):
                self.click(panel, "复制地址")
                url = copy.call_args.args[0]
                self.click(panel, "下一步")
                self.click(panel, "复制口令")
                self.assertEqual(url, "http://127.0.0.1:18765/onebot/" + copy.call_args.args[0])
            self.click(panel, "下一步")
            self.click(panel, "确认完成")

        with patch.object(desktop, "ROOT", self.temp), patch.object(ui_panels.Form, "modal", complete):
            data = desktop.setup(self.root)
            self.assertEqual(desktop.setup(self.root), data)
        self.assertEqual(data["bot"], TEST_BOT)
        self.assertEqual(data["access_mode"], "astrbot")
        p = self.pet
        p.sprite_status = lambda: "逐像素 Alpha"
        p.server = SimpleNamespace(diagnostics=SimpleNamespace(snapshot=lambda: (4, 2, "私聊匹配")),
                                   napcat_url="http://127.0.0.1:18765/private-test", server_port=18765,
                                   bridge_status=lambda _: "已连接")
        with patch("connection_probe.build_opener") as build:
            opener = build.return_value
            opener.open.side_effect = lambda *a, **kw: io.BytesIO(b'{"status":"probe_ok"}')
            d = p.show_connection()
            labels = " ".join(d.sheet.itemcget(i, "text") for i in d.sheet.find_all() if d.sheet.type(i) == "text")
            for hidden in (TEST_BOT, TEST_PEER, "private-test"):
                self.assertNotIn(hidden, labels)
            with patch.object(d, "clipboard_append") as copy, patch.object(d, "clipboard_clear"):
                self.click(d, "复制上报地址")
                copy.assert_called_once_with(p.server.napcat_url)
            self.click(d, "测试本机接收")
            calls = opener.open.call_args_list
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0].args[0].data, b"".join(calls[1].args[0].data))

    def test_builtin_agent_first_run_continues_without_clipboard(self):
        def complete(panel, focus):
            panel.present()
            if panel.title() == "欢迎使用小克桌宠":
                self.click(panel, "2  ·  Agent 应用自由接入模式")
            else:
                self.click(panel, "继续")

        with patch.object(ui_panels.Form, "modal", complete), \
                patch.object(tk.Misc, "clipboard_clear") as clear, \
                patch.object(tk.Misc, "clipboard_append") as copy:
            data = desktop.access_setup.first_run(self.root, self.temp)
        self.assertEqual(data["access_mode"], "agent")
        self.assertTrue((self.temp / "local-settings.json").exists())
        clear.assert_not_called()
        copy.assert_not_called()

    def test_first_run_agent_copy_and_settings(self):
        prompts = []
        def complete(panel, focus):
            panel.present()
            if panel.title() == "欢迎使用小克桌宠":
                self.click(panel, "2  ·  Agent 应用自由接入模式")
                return
            with patch.object(panel.sheet, "clipboard_append", prompts.append), patch.object(panel.sheet, "clipboard_clear"):
                self.assertTrue(any("追加到 AI 对话的全局规则并保存" in panel.sheet.itemcget(i, "text")
                                    for i in panel.sheet.find_all() if panel.sheet.type(i) == "text"))
                self.click(panel, "复制接入词")
            labels = [panel.sheet.itemcget(i, "text") for i in panel.sheet.find_all()
                      if panel.sheet.type(i) == "text"]
            self.assertTrue(any(all(name in text for name in ("Claude Code", "AGY", "反重力"))
                                and "Codex" not in text for text in labels))
            self.assertTrue(any("其他应用" in text and "Codex" in text for text in labels))
            self.assertFalse(any("Codex" in text and "继续" in text for text in labels))
            self.assertTrue(any("直接点右下角「继续」" in text and "无需复制" in text for text in labels))
            self.click(panel, "继续")
        with patch.object(desktop, "ROOT", self.temp), patch.object(ui_panels.Form, "modal", complete):
            data = desktop.setup(self.root)
            self.assertEqual(desktop.setup(self.root), data)
        self.assertEqual(data["access_mode"], "agent")
        self.assertNotIn("bot", data)
        self.assertNotIn("peer", data)
        self.assertIn("agent_client.py", prompts[0])
        self.assertNotIn(data["agent_token"], prompts[0])
        access = Mock(return_value=data)
        p = self.pet
        d = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults,
                                    Mock(), active_mode="astrbot", access=access)
        self.addCleanup(d.destroy)
        d.present()
        self.click(d, "接入")
        self.assertTrue(any("追加到 AI 对话的全局规则并保存" in d.sheet.itemcget(i, "text")
                            for i in d.sheet.find_all() if d.sheet.type(i) == "text"))
        self.click(d, "2  ·  Agent 应用自由接入模式")
        self.assertEqual(d.access_draft, data)
        self.assertTrue(d.mode_buttons["agent"].chosen)
        self.assertIn("待保存", d.sheet.itemcget(d.access_hint, "text"))

    def test_filter_editor_scopes_save_preview_and_cancel(self):
        p = self.pet
        link = agent_link.SessionLink()
        link.app, link.phase = "antigravity", "active"
        p.server = SimpleNamespace(agent_only=True, access_data={"access_mode": "agent"}, link=link)
        p.posture, p.states = Mock(), {}
        self.enterContext(patch.object(desktop, "DISPLAY_SETTINGS", self.temp/"display-settings.json"))

        def open_filters():
            d = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults,
                                        p.save_settings, **p.access_options())
            d.present()
            self.click(d, "过滤")
            return d

        panel = open_filters()
        self.assertFalse(panel.filters.on)
        self.click(panel, "过滤已关闭")
        panel.destroy()
        self.assertFalse(desktop.read_display_settings())
        panel = open_filters()
        editor = panel.filters
        self.assertFalse(editor.on)
        self.click(panel, "过滤已关闭")
        self.click(panel, "✓ 双星号 **")
        editor.custom[0].set("【")
        with patch.object(desktop, "show_error") as error:
            p.save_settings(panel, panel.variables)
            error.assert_called_once()
        self.assertFalse(desktop.read_display_settings())
        editor.custom[1].set("】")
        editor.sample.set("（看）【私有样例】**保留**你好")
        self.assertEqual(panel.sheet.itemcget(editor.preview, "text"), "气泡  **保留**你好")
        self.click(panel, "本次配对")
        self.assertTrue(editor.on)
        editor.toggle()
        self.assertEqual(set(editor.scopes), {"claude", agent_link.AG, "once"})
        self.click(panel, "Claude Code")
        self.assertFalse(editor.on)
        p.save_settings(panel, panel.variables)
        saved = desktop.read_display_settings()
        self.assertNotIn("私有样例", str(saved))
        self.assertEqual(list(saved["dialogue_filters"]), ["antigravity"])
        self.assertFalse(link.dialogue_pairs(p, link.app))
        panel = open_filters()
        self.assertEqual(panel.filters.key, "once")
        self.click(panel, "本次配对")
        panel.filters.restore()
        p.save_settings(panel, panel.variables)
        self.assertIn(("【", "】"), link.dialogue_pairs(p, link.app))
        self.assertIsNone(link.filter_override)
        panel = open_filters()
        panel.filters.select("once")
        panel.filters.toggle()
        link.reset()
        with patch.object(desktop, "show_error") as error:
            p.save_settings(panel, panel.variables)
            error.assert_called_once()
        self.assertIsNone(link.filter_override)
        panel.destroy()

    def test_agent_picture_switch_preview_save_and_cancel(self):
        p = self.pet
        p.server = SimpleNamespace(agent_only=True, access_data={"access_mode": "agent"},
                                   link=agent_link.SessionLink(), picture_style="bubble")
        p.posture, p.states = Mock(), {}
        self.enterContext(patch.object(desktop, "DISPLAY_SETTINGS", self.temp/"display-settings.json"))
        for save in (False, True):
            panel = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults,
                                            p.save_settings, **p.access_options())
            panel.present()
            self.click(panel, "表情")
            self.assertEqual(panel.picture_style, "bubble")
            self.assertEqual(len(panel.picture_photos), 8)
            self.click(panel, "小克贴纸")
            self.assertEqual(panel.picture_style, "sticker")
            self.assertEqual(len(panel.picture_photos), 8)
            self.assertEqual(p.server.picture_style, "bubble")
            if save:
                p.save_settings(panel, panel.variables)
            else:
                panel.destroy()
                self.assertFalse(desktop.read_display_settings())
        self.assertEqual(p.server.picture_style, "sticker")
        self.assertEqual(desktop.read_display_settings()["agent_picture_style"], "sticker")

    def test_cc_text_settings_and_app_switch(self):
        p = self.pet
        link = agent_link.SessionLink()
        p.server = SimpleNamespace(agent_only=True, access_data={"access_mode": "agent"}, link=link,
                                   picture_style="sticker", server_port=32109, bridge_status=lambda _: "就绪")
        p.display_options["agent_picture_style"] = "sticker"
        for scale in (.85, 1, 1.5, 2.16):
            with self.subTest(scale=scale), patch.object(ui_panels, "panel_area", return_value=(0, 0, 3840, 2160)), \
                    patch.object(ui_panels.Form, "clipboard_clear"), patch.object(ui_panels.Form, "clipboard_append") as clip:
                link.reset()
                self.root.ui_scale = scale
                panel = desktop.access_setup.agent_diagnostics(self.root, self.temp, p.server, p)
                for title in ("Claude Code", "反重力 · 试用", "Claude Code"):
                    self.click(panel, title)
                    self.click(panel, "复制表情提示词")
                    prompt = clip.call_args.args[0]
                    self.assertEqual("〔开心〕" in prompt, title == "Claude Code")
                    self.assertEqual("127.0.0.1" in prompt, title != "Claude Code")
                    self._assert_access_panel_bounds(panel)
                panel.destroy()
                link.app, link.phase = "claude", "paused"
                with patch.object(ui_panels.agent_pictures, "picture_path", side_effect=AssertionError):
                    panel = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults,
                                                    p.save_settings, **p.access_options())
                    panel.present()
                    self.click(panel, "表情")
                    self.assertTrue(panel.cc_text)
                    self.assertFalse(panel.picture_buttons or panel.picture_photos)
                    self.assertFalse(panel.restore_button.winfo_manager())
                    panel.choose_picture_style("sticker")
                    self.assertEqual(panel.picture_style, "sticker")
                    self._assert_access_panel_bounds(panel)
                link.reset()
                panel.select(5)
                self.assertEqual(len(panel.picture_photos), 8)
                self.assertEqual(panel.picture_style, "sticker")
                self.assertTrue(panel.restore_button.winfo_manager())
                link.app, link.phase = "claude", "active"
                panel.select(5)
                self.assertFalse(panel.picture_buttons or panel.picture_photos)
                panel.destroy()

    def test_expression_instructions_and_copy_across_scales(self):
        link = agent_link.SessionLink()
        link.app, link.phase = "antigravity", "active"
        link.filter_override = agent_link.filter_rules(True, [False]*4, [["【", "】"], ["", ""]])
        server = Mock(link=link, server_port=32109)
        server.bridge_status.return_value = "已连接"
        for scale in (.85, 1, 1.5, 2.16):
            with self.subTest(scale=scale), patch.object(ui_panels, "panel_area", return_value=(0, 0, 3840, 2160)), \
                    patch.object(ui_panels.Form, "clipboard_clear"), patch.object(ui_panels.Form, "clipboard_append") as clip:
                self.root.ui_scale = scale
                panel = desktop.access_setup.agent_diagnostics(self.root, self.temp, server, self.pet)
                self.root.update()
                sheet = panel.sheet
                item, = [i for i in sheet.find_all() if sheet.type(i) == "text"
                         and "追加到 AI 对话的全局规则并保存" in sheet.itemcget(i, "text")]
                self.assertLess(sheet.bbox(item)[2], panel.p(424))
                self.click(panel, "复制表情提示词")
                self.assertIn("已复制，请写入全局规则并保存", sheet.itemcget(item, "text"))
                self.assertLess(sheet.bbox(item)[2], panel.p(424))
                self.assertTrue(clip.call_args.args[0].startswith("【小克桌宠表情规则】"))
                self.assertIn("![](http://127.0.0.1:32109/xiaoke-emotes/happy.png)", clip.call_args.args[0])
                self.assertNotIn("![开心]", clip.call_args.args[0])
                self.assertIn("回复末尾", clip.call_args.args[0])
                self.assertIn("正文后换行，图片单独占一行", clip.call_args.args[0])
                self.assertIn("【动作描写】", clip.call_args.args[0])
                panel.destroy()

    def test_save_agent_mode_is_deferred_and_preserves_display_and_qq(self):
        p = self.pet
        old = dict(port=18765, secret="bridge-secret", bot="11", peer="22")
        desktop.access_setup.write_access(self.temp, old)
        p.server = SimpleNamespace(agent_only=False, access_data=old)
        p.posture, p.show_hint, p.states = Mock(), Mock(), {}
        p.display_options.update(sprite_percent=175, qq_emotion_images=True)
        with patch.object(desktop, "ROOT", self.temp), \
                patch.object(desktop, "DISPLAY_SETTINGS", self.temp/"display-settings.json"), \
                patch.object(desktop.access_setup, "agent_steps", return_value=True):
            for save in (False, True):
                d = ui_panels.SettingsPanel(self.root, p.display_options, p.display_defaults,
                                            p.save_settings, **p.access_options())
                d.present()
                d.select(3)
                d.choose_mode("agent")
                if not save:
                    d.destroy()
                    self.assertEqual(desktop.access_setup.first_run(self.root, self.temp), old)
                    continue
                p.save_settings(d, d.variables)
            saved = desktop.access_setup.first_run(self.root, self.temp)
            self.assertEqual(saved["access_mode"], "agent")
            self.assertEqual(saved["secret"], old["secret"])
            self.assertEqual(p.access_options()["active_mode"], "astrbot")
            self.assertEqual(p.access_options()["next_mode"], "agent")
            self.assertEqual(desktop.read_display_settings()["sprite_percent"], 175)
            self.assertTrue(desktop.read_display_settings()["qq_emotion_images"])

    def test_account_validation_confirmation_import_and_query(self):
        service = SimpleNamespace(config=Config(), run=None, error="")
        service.save = lambda config: setattr(service, "config", config)
        m = monitor.MonitorPanel(self.root, service)
        self.addCleanup(m.close)

        def fill(action, values, button):
            def submit(d, focus=None):
                d.present()
                fields = [w for w in d.sheet.winfo_children() if isinstance(w, tk.Entry)]
                for entry, value in zip(fields, values):
                    entry.delete(0, "end")
                    entry.insert(0, value)
                self.click(d, button)
                if d.winfo_exists():
                    d.destroy()
            with patch.object(ui_panels.Form, "modal", submit):
                action()

        source = Source("小克", 3000, "offline", "123456")
        fill(m.add_account, ["小克", "3000", "offline", "123456"], "添加账号")
        self.assertEqual(service.config.sources, (source,))
        with patch.object(monitor, "show_error") as error:
            fill(m.add_account, ["重复", "3000"], "添加账号")
            fill(m.set_target, ["xxx"], "保存")
            self.assertEqual(error.call_count, 2)
        fill(m.set_target, ["123456"], "保存")
        self.assertEqual(service.config.target, "123456")
        fill(m.remove, [], "取消")
        self.assertEqual(service.config.sources, (source,))
        fill(m.remove, [], "确认移除")
        self.assertFalse(service.config.sources)
        fill(m.add_folder, [str(self.temp), "测试"], "添加目录")
        self.assertEqual(service.config.folders[str(self.temp)], "测试")
        (self.temp/"status_sources.json").write_text('[{"name":"test","port":4000}]', encoding="utf-8")
        fill(m.import_old, [str(self.temp)], "导入")
        self.assertEqual(service.config.sources[0].port, 4000)
        m.toggle()
        self.assertFalse(service.config.enabled)
