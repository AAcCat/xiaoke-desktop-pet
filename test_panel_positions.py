"""Exercise independent panel placement with hidden Tk windows and temporary settings."""
import gc
import json
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import desktop
import ui_panels
from sprite_layout import SpriteLayout


def tearDownModule():
    # Reclaim references to destroyed Tk panels on their owning thread.
    gc.collect()


class PositionTest(unittest.TestCase):
    def test_invalid_coordinates_and_negative_monitor(self):
        saved = {"history": [-700, 40], "settings": [True, 55], "other": [0, 0]}
        self.assertEqual(desktop.panel_positions({"panel_positions": saved}), {"history": (-700, 40)})
        for value in (None, [], {"settings": ["a", 2]}, {"history": [2**40, 3]}):
            self.assertEqual(desktop.panel_positions({"panel_positions": value}), {})

    def test_disconnected_monitor(self):
        pet = desktop.PetWindow.__new__(desktop.PetWindow)
        pet.root = None
        pet.panel_positions = {"settings": (-700, 40)}
        panel = SimpleNamespace(position_key="settings", drag_start=None,
                                screen_rect=lambda: (0, 0, 422, 548), move_to=Mock())
        with patch.object(desktop, "work_area", return_value=(0, 0, 1920, 1080)):
            pet.place_dialog(panel)
            panel.move_to.assert_called_once_with(0, 40)
        with patch.object(desktop, "work_area", return_value=(-1920, 0, 0, 1080)):
            pet.place_dialog(panel)
            panel.move_to.assert_called_with(-700, 40)


class DragPanelTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.overrideredirect(True)
        self.root.attributes("-alpha", 0)
        self.root.geometry("510x690+450+40")
        self.root.update()
        self.errors = []
        self.root.report_callback_exception = lambda _, error, tb: self.errors.append(error)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(temp) / "display-settings.json"
        self.enterContext(patch.object(desktop, "DISPLAY_SETTINGS", self.path))
        self.enterContext(patch.object(desktop, "work_area", return_value=(0, 0, 2000, 1200)))
        self.enterContext(patch.object(desktop, "panel_area", return_value=(0, 0, 2000, 1200)))
        if desktop.WINDOWS:
            self.metrics = self.enterContext(patch.object(desktop.win32_sprite, "panel_monitor_metrics",
                                                          return_value=(1080, 1)))
        self.enterContext(patch.object(ui_panels, "event_position", lambda e: (e.x_root, e.y_root)))
        self.enterContext(patch.object(ui_panels.Panel, "focus_force", lambda panel: None))
        self.enterContext(patch.object(ui_panels.Panel, "attributes",
                          lambda panel, *args: tk.Toplevel.attributes(panel, "-alpha", 0)))
        self.path.write_text('{"qq_emotion_images": true, "other": 1}', encoding="utf-8")
        self.time = 0
        self.open_panels()

    def open_panels(self):
        pet = self.pet = desktop.PetWindow.__new__(desktop.PetWindow)
        pet.root = self.root
        pet.sprite_layout = SpriteLayout(510, 690, 1.5)
        pet.character_bounds = lambda: (150, 100, 360, 330)
        pet.history_dialog = pet.settings_dialog = pet.images = pet.server = None
        pet.bubbles = {"bot": Mock(), "user": Mock()}
        pet.profile = SimpleNamespace(name="小克")
        pet.state = SimpleNamespace(messages=[])
        pet.posture, pet.states = Mock(), {}
        pet.display_defaults = {k: low for k, (_, low, _) in desktop.DISPLAY_FIELDS.items()}
        pet.display_defaults.update(bubble_percent=100, font_percent=100)
        pet.display_defaults.update(auto_posture=False, qq_emotion_images=False)
        pet.display_options = dict(pet.display_defaults, qq_emotion_images=True,
                                   sprite_percent=desktop.read_display_settings().get('sprite_percent'))
        pet.panel_positions = desktop.panel_positions(desktop.read_display_settings())
        pet.show_history()
        pet.show_settings()
        self.root.update()
        self.history, self.settings = pet.history_dialog, pet.settings_dialog

    def move(self, panel, dx, dy, y=22):
        left, top = panel.screen_rect()[:2]
        c = panel.sheet
        self.time += 1000
        c.event_generate("<ButtonPress-1>", x=100, y=y, rootx=left+100, rooty=top+y, time=self.time)
        c.event_generate("<B1-Motion>", x=100+dx, y=y+dy, rootx=left+100+dx, rooty=top+y+dy)
        self.root.update()
        self.pet.place_side_dialogs()
        c.event_generate("<ButtonRelease-1>", x=100, y=y, rootx=left+100+dx, rooty=top+y+dy)
        self.root.update()

    def test_scale_slider_range_step_and_settings(self):
        panel = self.settings
        slider = panel.slider
        self.assertIsNone(slider.percent)
        self.assertEqual(slider.value, 150)
        self.assertEqual(slider.readout.get(), "自动 150%")
        for x, expected in ((slider.left, 50), (slider.right, 300), ((slider.left+slider.right)//2, 175)):
            slider.event_generate("<Button-1>", x=x, y=12)
            self.root.update()
            self.assertEqual(slider.percent, expected)
        slider.focus_force()
        self.root.update()
        slider.event_generate("<Right>")
        self.root.update()
        self.assertEqual(slider.percent, 176)
        self.assertEqual(slider.readout.get(), "176%")
        slider.set(200)
        self.assertEqual(slider.percent, 200)
        slider.set(300)
        self.assertNotIn("sprite_percent", desktop.read_display_settings())
        self.pet.save_settings(panel, panel.variables)
        self.assertEqual(desktop.read_display_settings()["sprite_percent"], 300)
        self.history.destroy()
        self.open_panels()
        self.assertEqual(self.settings.slider.percent, 300)
        self.settings.slider.set(200)
        self.settings.destroy()
        self.pet.show_settings()
        self.assertEqual(self.pet.settings_dialog.slider.percent, 300)
        panel = self.pet.settings_dialog
        self.root.update()
        controls = next(w for w in panel.sheet.winfo_children() if isinstance(w, tk.Frame))
        controls.winfo_children()[0].event_generate("<Button-1>", x=5, y=5)
        self.assertIsNone(panel.slider.percent)

    def test_all_numeric_controls_sync_and_preserve_typed_precision(self):
        panel = self.settings
        self.assertEqual(set(panel.sliders), set(desktop.DISPLAY_FIELDS))
        for key, slider in panel.sliders.items():
            _, low, high = desktop.DISPLAY_FIELDS[key]
            with self.subTest(key=key):
                panel.select(ui_panels.FIELD_PAGES[key][0])
                self.root.update()
                slider.event_generate("<Button-1>", x=slider.right, y=12)
                self.root.update()
                if key == "posture_minutes":
                    self.assertEqual(slider.entry["state"], "disabled")
                    self.assertEqual(slider.value, low)
                    continue
                self.assertEqual(float(slider.entry.get()), high)
                slider.event_generate("<Button-1>", x=slider.left, y=12)
                self.assertEqual(float(slider.entry.get()), low)
                slider.entry.delete(0, "end")
                self.assertTrue(slider.invalid)
                typed = {"bubble_percent": 112.5, "font_percent": 137.5}.get(key, 8.125)
                slider.entry.insert(0, str(typed))
                self.assertEqual(slider.value, typed)
                self.assertFalse(slider.invalid)
        panel.slider.entry.delete(0, "end")
        panel.slider.entry.insert(0, "137")
        self.assertEqual(panel.slider.percent, 137)
        self.pet.save_settings(panel, panel.variables)
        saved = desktop.read_display_settings()
        self.assertEqual(saved["sprite_percent"], 137)
        for key in desktop.DISPLAY_FIELDS:
            if key != "posture_minutes":
                self.assertEqual(saved[key], {"bubble_percent": 112.5, "font_percent": 137.5}.get(key, 8.125))
        for bubble in self.pet.bubbles.values():
            bubble.set_sprite_layout.assert_called_once_with(self.pet.sprite_layout)

    def test_font_percent_step_validation_and_save(self):
        panel = self.settings
        panel.select(1)
        self.root.update()
        slider = panel.sliders["font_percent"]
        self.assertEqual((slider.low, slider.high, slider.step, slider.value), (80, 160, 1, 100))
        slider.focus_force()
        self.root.update()
        slider.event_generate("<Right>")
        self.root.update()
        self.assertEqual(slider.value, 101)
        with patch.object(desktop, "show_error") as error:
            for raw in ("", "79", "161", "nan", "abc"):
                with self.subTest(raw=raw):
                    panel.select(0)
                    slider.variable.set(raw)
                    self.pet.save_settings(panel, panel.variables)
                    self.assertEqual(panel.page, 1)
                    self.assertTrue(slider.invalid)
                    self.assertTrue(panel.winfo_exists())
                    self.assertNotIn("font_percent", desktop.read_display_settings())
                    self.assertIn("正文字号", error.call_args.args[1])
            self.assertEqual(error.call_count, 5)
        slider.set(143)
        self.pet.save_settings(panel, panel.variables)
        saved = desktop.read_display_settings()
        self.assertEqual(saved["font_percent"], 143)
        self.assertEqual(saved["bubble_percent"], 100)
        self.assertEqual(saved["other"], 1)
        self.assertEqual(self.pet.display_options["font_percent"], 143)

    def test_invalid_input_blocks_save_and_follow_system_recovers(self):
        panel = self.settings
        with patch.object(desktop, "show_error") as error:
            for invalid in ("", "49", "301", "120.5", "abc"):
                panel.slider.variable.set(invalid)
                self.pet.save_settings(panel, panel.variables)
                self.assertTrue(panel.winfo_exists())
                self.assertTrue(panel.slider.invalid)
            panel.slider.system_percent = 175
            panel.slider.set(None)
            self.assertEqual(panel.slider.entry.get(), "175")
            self.assertIsNone(panel.slider.percent)
            panel.variables["bot_seconds"].set("nan")
            self.pet.save_settings(panel, panel.variables)
            self.assertEqual(error.call_count, 6)
            self.assertNotIn("sprite_percent", desktop.read_display_settings())
        panel.sliders["bot_seconds"].set(0)
        self.pet.save_settings(panel, panel.variables)
        self.assertIsNone(desktop.read_display_settings()["sprite_percent"])

    def test_standing_badge_visibility_and_scale(self):
        title = "自动切换坐姿 / 站姿"
        hint = "当前仅支持坐姿，已保留空闲切换间隔。"

        def texts(canvas):
            return {canvas.itemcget(i, "text"): i for i in canvas.find_all()
                    if canvas.type(i) == "text"}

        for available in (False, True):
            for scale in (1, 1.25, 1.5, 2.16):
                with self.subTest(available=available, scale=scale), \
                        patch.object(ui_panels, "STANDING_AVAILABLE", available):
                    panel = ui_panels.SettingsPanel(
                        self.root, self.pet.display_options, self.pet.display_defaults,
                        Mock(), target=(scale, (0, 0, 3840, 2160)))
                    try:
                        tile = next(w for w in panel.sheet.winfo_children()
                                    if isinstance(w, tk.Canvas) and title in texts(w))
                        labels = texts(tile)
                        self.assertEqual("开发中" in labels, not available)
                        self.assertEqual(hint in texts(panel.sheet), not available)
                        self.assertEqual(tile["state"], "normal" if available else "disabled")
                        self.assertEqual(panel.sliders["posture_minutes"].locked, not available)
                        if not available:
                            badge = tile.bbox(labels["开发中"])
                            self.assertGreater(badge[0], tile.bbox(labels[title])[2])
                            self.assertLess(badge[2], panel.p(365))
                            self.assertGreaterEqual(badge[1], 0)
                            self.assertLessEqual(badge[3], panel.p(28))
                    finally:
                        panel.destroy()

    def test_seated_only_controls_and_saved_settings(self):
        panel = self.settings
        sheet = panel.sheet
        labels = {sheet.itemcget(item, "text"): item for item in sheet.find_all() if sheet.type(item) == "text"}
        self.assertIn("回复后表情停留", labels)
        interval = labels["空闲切换间隔"]
        self.assertEqual(sheet.itemcget(interval, "fill"), ui_panels.DISABLED_INK)
        widgets = sheet.winfo_children()
        checkbox = next(w for w in widgets if isinstance(w, tk.Canvas) and w["state"] == "disabled")
        self.assertIn("自动切换坐姿 / 站姿", [
            checkbox.itemcget(item, "text") for item in checkbox.find_all() if checkbox.type(item) == "text"])
        self.assertFalse(checkbox.bind("<space>"))
        checkbox.event_generate("<Button-1>", x=8, y=10)
        self.assertFalse(panel.variables["auto_posture"].get())
        entries = {str(w["textvariable"]): w for w in widgets if isinstance(w, tk.Entry)}
        minutes = entries[str(panel.variables["posture_minutes"])]
        self.assertEqual(minutes["state"], "disabled")
        self.assertEqual(entries[str(panel.variables["speaking_tail_seconds"])]["state"], "normal")
        self.pet.display_options["posture_minutes"] = 27
        panel.variables["posture_minutes"].set("27")
        controls = next(w for w in widgets if isinstance(w, tk.Frame))
        controls.winfo_children()[0].event_generate("<Button-1>", x=5, y=5)
        self.assertEqual(minutes.get(), "27")
        self.assertFalse(panel.variables["auto_posture"].get())
        panel.variables["auto_posture"].set(True)
        panel.variables["posture_minutes"].set("invalid")
        panel.variables["speaking_tail_seconds"].set("2.5")
        self.pet.save_settings(panel, panel.variables)
        saved = desktop.read_display_settings()
        self.assertFalse(saved["auto_posture"])
        self.assertEqual(saved["posture_minutes"], 27)
        self.assertEqual(saved["speaking_tail_seconds"], 2.5)
        self.assertFalse(self.pet.posture.configure.call_args.kwargs["auto_switch"])

    @unittest.skipUnless(desktop.WINDOWS, "monitor coordinates require Windows")
    def test_pinned_settings_use_their_own_monitor_and_keep_drafts(self):
        self.settings.select(1)
        self.settings.variables["bubble_percent"].set("110")
        self.settings.variables["font_percent"].set("138")
        self.settings.slider.set(150)
        self.metrics.return_value = (2160, 1.5)
        self.move(self.settings, 10, 15)
        pinned = self.pet.settings_dialog
        self.assertAlmostEqual(pinned.ui_scale, 28/13/1.5)
        self.assertEqual(pinned.page, 1)
        self.assertEqual(pinned.variables["bubble_percent"].get(), "110")
        self.assertEqual(pinned.variables["font_percent"].get(), "138")
        self.assertEqual(pinned.slider.percent, 150)
        self.assertEqual(self.history.ui_scale, 1)
        self.pet.rescale_panels()
        self.assertIs(self.pet.settings_dialog, pinned)
        pinned.destroy()
        self.pet.show_settings()
        pinned = self.pet.settings_dialog
        self.assertAlmostEqual(pinned.ui_scale, 28/13/1.5)
        self.assertEqual(pinned.variables["bubble_percent"].get(), "100")
        self.assertEqual(pinned.variables["font_percent"].get(), "100")
        self.pet.remember_panel(pinned, None)
        self.assertEqual(self.pet.settings_dialog.ui_scale, 1)

    def test_drag_persist_and_save_options(self):
        h, s = self.history.screen_rect(), self.settings.screen_rect()
        self.assertLess(h[2], s[0])
        self.settings.variables["qq_emotion_images"].set(False)
        self.move(self.settings, 30, 40)
        fixed = (s[0] + 30, s[1] + 40)
        self.assertEqual(self.settings.screen_rect()[:2], fixed)
        self.assertEqual(self.history.screen_rect(), h)
        self.assertTrue(desktop.read_display_settings()["qq_emotion_images"])
        self.pet.character_bounds = lambda: (200, 120, 410, 350)
        self.pet.place_side_dialogs()
        self.root.update()
        self.assertEqual(self.settings.screen_rect()[:2], fixed)
        self.assertNotEqual(self.history.screen_rect(), h)
        self.move(self.history, 40, 70)
        positions = {"settings": fixed, "history": (h[0]+90, h[1]+90)}
        self.assertEqual(self.pet.panel_positions, positions)
        self.pet.save_settings(self.settings, self.settings.variables)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(saved["qq_emotion_images"])
        self.assertEqual(saved["other"], 1)
        self.history.destroy()
        self.open_panels()
        self.assertEqual(self.pet.panel_positions, positions)
        self.assertEqual(self.settings.screen_rect()[:2], fixed)
        self.assertEqual(self.history.screen_rect()[:2], positions["history"])

    def test_only_header_drags_and_double_click_redocks_one(self):
        original = self.history.screen_rect()
        self.move(self.history, 60, 30, y=80)
        self.move(self.settings, 1, 1)
        self.assertFalse(self.pet.panel_positions)
        self.move(self.settings, 40, 60)
        self.move(self.history, 30, 60)
        fixed = self.settings.screen_rect()
        self.assertNotEqual(original, self.history.screen_rect())
        for stamp in (6000, 6100):
            self.history.sheet.event_generate("<ButtonPress-1>", x=72, y=21, time=stamp)
            self.history.sheet.event_generate("<ButtonRelease-1>", x=72, y=21, time=stamp+20)
        self.root.update()
        self.assertEqual(self.history.screen_rect(), original)
        self.assertEqual(self.settings.screen_rect(), fixed)
        self.assertEqual(desktop.panel_positions(desktop.read_display_settings()), {"settings": fixed[:2]})
