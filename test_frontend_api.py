"""Offline contract checks with no installed accounts, credentials, Tk or real send."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from desktop import PetWindow
from connection_probe import probe_receiver
from frontend_api import Frontend, PREFIX
from napcat_alert.config import Config, Source, save_config
from napcat_alert.service import Monitor, MonitorRun
from profiles import Profile
from receiver import Diagnostics, Receiver
from state import ChatMessage, PetState

TOKEN = "window-test-" + "x" * 32


class WindowAPI(unittest.TestCase):
    def setUp(self):
        self.profile = p = Profile("10001", "10002", "示例")
        self.server = s = Receiver(0, "private-bridge", {p.key: p}, Queue(), Diagnostics(None))
        self.addCleanup(s.server_close)
        t = Thread(target=s.serve_forever, args=(.01,), daemon=True)
        t.start()
        self.addCleanup(t.join, 1)
        self.addCleanup(s.shutdown)
        self.api = s.frontend = Frontend(s, TOKEN)
        self.api.publish("idle", "neutral", None)

    def call(self, path="snapshot", body=None, *, token=TOKEN, expected=200):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
            c.request("POST" if body is not None else "GET", path if path.startswith("/") else PREFIX+path,
                      None if body is None else json.dumps(body), headers)
            response = c.getresponse()
            self.assertEqual(response.status, expected)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return json.load(response)
        finally:
            c.close()

    def test_reusable_probe(self):
        self.assertEqual(probe_receiver(self.server.napcat_url), dict(fixed=True, chunked=True))
        self.assertEqual(self.server.diagnostics.snapshot()[:2], (0, 0))
        with self.assertRaises(ValueError):
            probe_receiver("http://example.invalid:18765/onebot/test")

    def test_invalid_bridge_receipts_never_reach_the_ui(self):
        for body in ({"type": [], "action": "thinking"},
                     {"type": "interaction.status", "status": [], "id": "test"},
                     {"type": "interaction.status", "status": "submitted", "id": []}):
            result = self.call("/events", body, token=self.server.secret, expected=400)
            self.assertEqual(result["status"], "invalid_request")
        self.assertTrue(self.server.inbox.empty())
        self.assertEqual(self.call("/health")["status"], "listening")

    def test_isolated_permissions(self):
        s = self.server
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(Frontend.from_environment(s))
        with patch.dict("os.environ", {"XIAOKE_FRONTEND_TOKEN": TOKEN,
                                       "XIAOKE_FRONTEND_INTERACTIONS": "1"}):
            self.assertTrue(Frontend.from_environment(s).allow_actions)
            with patch.object(s, "secret", TOKEN), self.assertRaises(ValueError):
                Frontend.from_environment(s)
        self.assertEqual(self.call(token=s.secret, expected=403)["status"], "forbidden")
        self.assertEqual(self.call("interactions", {}, expected=403)["status"], "read_only")
        self.assertFalse(self.call("capabilities")["interactions"])
        self.assertEqual(self.call("/interactions", {}, expected=403)["status"], "wrong_plugin_token")
        self.assertEqual(s.diagnostics.snapshot()[:2], (0, 0))
        s.frontend = None
        self.call(expected=404)
        self.call("interactions", {}, expected=404)
        self.assertEqual(self.call("/health")["status"], "listening")

    def test_two_readers_never_take_actions_or_expose_private_fields(self):
        self.server.add_interaction(self.profile.key, "hug", "ask", note="not exported from queue")
        self.server.diagnostics.record("private log content", napcat=True, matched=True)
        for i in range(101):
            self.api.append(ChatMessage("user", str(i), ("private image url",)))
        self.api.append(ChatMessage("bot", "啊"*4100, ()))
        a = self.call()
        self.assertEqual(a, self.call())
        self.assertEqual([m["id"] for m in a["messages"]], list(range(3, 103)))
        self.assertTrue(a["messages"][-1]["truncated"])
        self.assertEqual(len(a["messages"][-1]["text"]), 4096)
        self.assertEqual(a["diagnostics"]["matched"], 1)
        for secret in (TOKEN, self.server.secret, "private image", "private log", "not exported"):
            self.assertNotIn(secret, json.dumps(a))
        poll = dict(version=2, bot_qq=self.profile.bot, peer_qq=self.profile.peer,
                    interaction_modes=True, interaction_notes=True)
        self.assertEqual(len(self.call("/interactions", poll, token=self.server.secret)["interactions"]), 1)
        self.assertTrue(self.call()["diagnostics"]["bridge_online"])

    def test_opt_in_submits_through_existing_window(self):
        self.api.allow_actions = True
        action = dict(action="pat", consent="ask", note="一起读吗？")
        for bad in ({}, dict(action, action=[]), dict(action, note="a\nb"), dict(action, extra=True),
                    dict(action, action="custom"), dict(action, custom_text="wrong")):
            self.call("interactions", bad, expected=400)
        self.assertTrue(self.server.inbox.empty())
        # Use the real dispatch and action code with a stand-in for the Tk widgets.
        pet = PetWindow.__new__(PetWindow)
        pet.server, pet.profile, pet.inbox = self.server, self.profile, self.server.inbox
        pet.state, pet.root, pet.interaction_timers = PetState({}), Mock(), {}
        pet.tray = pet.history_dialog = pet.napcat_monitor = None
        pet.poll_sprite_input = pet.show_hint = pet.render = Mock()
        pet.reading = Mock(gaze_moving=True)
        pet.last_scene = ("listening", "neutral")
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.call, "interactions", action, expected=202)
            command = pet.inbox.get(timeout=2)
            pet.inbox.task_done()
            pet.inbox.put(command)
            pet.tick()
            result = job.result()
        self.assertEqual(result["status"], "queued")
        self.assertEqual(self.server.take_interactions(self.profile.key, supports_notes=True),
                         [dict(action, id=result["id"])])
        snapshot = self.call()
        self.assertEqual(snapshot["motion"], "listening")
        self.assertEqual(snapshot["messages"][0]["role"], "interaction")

    def test_cancel_when_ui_does_not_take_action(self):
        self.api.allow_actions = True
        result = self.call("interactions", dict(action="pat", consent="ask"), expected=503)
        self.assertEqual(result["status"], "unconfirmed")
        self.assertTrue(self.server.inbox.get_nowait()[2].cancelled())
        self.assertEqual(self.server.take_interactions(self.profile.key), [])

    def test_portable_monitor(self):
        with TemporaryDirectory() as tmp, patch.object(MonitorRun, "watch"):
            path = Path(tmp)/"test.json"
            save_config(path, Config(sources=(Source("示例", 3000, "hidden-token", "112233"),)))
            monitor = Monitor(path, popup=False)
            self.addCleanup(monitor.close)
            self.api.publish("idle", "neutral", monitor)
            run = monitor.run
            run.notify(("hidden path", "hidden account", "generic", False), "qr", "示例 待扫码登录")
            view = self.call()["monitor"]
            self.assertTrue(view["running"])
            self.assertEqual(view["alerts"][0]["kind"], "qr")
            self.assertEqual(view["accounts"], [{"name": "示例", "status": "checking"}])
            self.assertNotIn("hidden", json.dumps(view))
            self.assertNotIn("112233", json.dumps(view))
            monitor.save(Config(enabled=False))
            self.assertEqual(self.call()["monitor"]["state"], "paused")

    def test_documented_shapes(self):
        doc = json.loads((Path(__file__).parent/"docs"/"frontend-v1.openapi.json").read_bytes())
        self.assertEqual(set(doc["paths"]), {"/snapshot", "/capabilities", "/interactions"})
        schemas = doc["components"]["schemas"]
        self.api.append(ChatMessage("bot", "测试", ()))
        data = self.call()
        for name, obj in (("Snapshot", data), ("Capabilities", self.call("capabilities")),
                          ("Monitor", data["monitor"]), ("Message", data["messages"][0]),
                          ("Diagnostics", data["diagnostics"])):
            self.assertLessEqual(set(schemas[name]["required"]), set(obj))
            self.assertLessEqual(set(obj), set(schemas[name]["properties"]))
