"""Exercise exit requests with a transparent, offline desktop instance."""
from collections import deque
from concurrent.futures import Future
import gc
import json
from queue import Queue
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import desktop
import ui_theme as ui


def tearDownModule():
    # Finish Tk finalizers here, before the next module starts HTTP workers.
    gc.collect()


@unittest.skipUnless(desktop.WINDOWS, "requires Windows Tk")
class ExitConfirmationTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(desktop, "read_display_settings", return_value={}))
        self.enterContext(patch.object(desktop.win32, "TrayIcon", return_value=None))
        def transparent(panel, *args):
            if args[:1] == ("-alpha",) and len(args) == 2:
                args = ("-alpha", 0)
            return tk.Toplevel.attributes(panel, *args)

        self.enterContext(patch.object(desktop.ExitDialog, "attributes", transparent))
        root = tk.Tk()
        root.withdraw()
        root.attributes("-alpha", 0)
        errors = []
        root.report_callback_exception = lambda _, error, tb: errors.append(error)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        profile = desktop.Profile("demo", "peer", "小克")
        behavior = json.loads((desktop.ROOT / "behaviors.json").read_bytes())
        with patch.object(desktop.PetWindow, "tick", lambda _: None):
            self.pet = p = desktop.PetWindow(root, behavior, {profile.key: profile}, Queue())
        self.addCleanup(p.close)
        p.close = Mock()
        p.render = Mock()

    def test_menu_defaults_to_cancel(self):
        p = self.pet
        p.menu_commands["quit"]()
        p.root.update()
        dialog = p.exit_dialog
        self.assertIs(dialog.grab_current(), dialog)
        self.assertIs(dialog.focus_get(), dialog.cancel_button)
        dialog.cancel_button.event_generate("<Return>")
        self.assertFalse(dialog.winfo_exists())
        self.assertIsNone(p.root.grab_current())
        p.close.assert_not_called()

    def test_exit_panel_covers_button_corners_and_stays_above_new_bubble(self):
        p = self.pet
        p.request_exit()
        dialog = p.exit_dialog
        self.assertEqual(dialog.sheet["bg"], ui.KEY)
        for button in (dialog.cancel_button, dialog.exit_button):
            self.assertEqual(button["bg"], ui.PAPER)
        bubble = p.bubbles["user"]
        bubble.enqueue(desktop.ChatMessage("user", "新消息", ("新消息",)))
        bubble.render(p.width, p.height, 0)
        p.root.update()
        self.assertTrue(bubble.layer.winfo_ismapped())
        self.assertTrue(p.root.tk.call("wm", "stackorder", dialog, "isabove", bubble.layer))
        p.restore_topmost()
        p.root.update()
        self.assertTrue(p.root.tk.call("wm", "stackorder", dialog, "isabove", bubble.layer))
        self.assertIs(dialog.grab_current(), dialog)

    def test_window_close_reuses_dialog_and_all_dismissals_cancel(self):
        p = self.pet
        for action in ("escape", "close", "cancel", "system"):
            p.root.tk.call(p.root.protocol("WM_DELETE_WINDOW"))
            dialog = p.exit_dialog
            p.menu_commands["quit"]()
            p.root.update()
            self.assertIs(p.exit_dialog, dialog)
            if action == "escape":
                dialog.cancel_button.event_generate("<Escape>")
            elif action == "close":
                dialog.sheet.winfo_children()[0].event_generate("<Button-1>")
            elif action == "cancel":
                dialog.cancel_button.event_generate("<Button-1>")
            else:
                dialog.tk.call(dialog.protocol("WM_DELETE_WINDOW"))
            self.assertFalse(dialog.winfo_exists())
            self.assertIsNone(p.root.grab_current())
            p.close.assert_not_called()

    def test_tray_keeps_ticking_and_requires_confirmation(self):
        p = self.pet
        p.tray = Mock()
        p.tray.actions = Queue()
        p.tray.actions.put("quit")
        p.tray.actions.put("quit")
        with patch.object(p.root, "after") as after:
            p.tick()
            after.assert_called_once()
        p.root.update()
        p.render.assert_called_once()
        p.close.assert_not_called()
        p.exit_dialog.exit_button.event_generate("<Button-1>")
        p.close.assert_called_once_with()

    def test_dialog_blocks_native_clicks_but_not_incoming_messages(self):
        p = self.pet
        p.request_exit()
        future = Future()
        p.inbox.put((p.profile, "message", future))
        p.apply_event = Mock(return_value="received")
        layer = Mock(events=deque([("menu", (20, 30)), ("drag", (40, 50))]))
        with patch.object(p, "sprite_layer", layer), patch.object(p.root, "after"):
            p.tick()
            self.assertFalse(layer.events)
            self.assertIsNone(p.arc)
            self.assertFalse(p.layered_drag)
            self.assertEqual(future.result(timeout=0), "received")
            p.exit_dialog.cancel_button.event_generate("<Button-1>")
            p.tick()
            self.assertEqual(p.render.call_count, 2)
        p.close.assert_not_called()
