"""Offline tests. Add AstrBot's core and data/plugins directories to PYTHONPATH for integration."""
import asyncio
import base64
from collections import deque
from importlib.util import find_spec
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Queue
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from state import PetState, onebot_event

BEHAVIOR = json.loads(Path(__file__).with_name("behaviors.json").read_text(encoding="utf-8"))
SESSION = "test:FriendMessage:22"


class FollowUpThinkingTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.state = PetState(BEHAVIOR, clock=lambda: self.now)
        self.message(1)
        self.activity(1, "start")
        self.now = 2
        self.message(2)

    def message(self, mid, text=None):
        role = "user" if text is None else "bot"
        self.state.apply(onebot_event({"message_id": mid, "message": text or "question"}, role))

    def activity(self, mid, action):
        self.state.apply({"type": "activity." + action, "action": "thinking",
                          "id": f"run{mid}", "source_id": str(mid)})

    def prepare(self, mid, text, stream=True):
        self.state.apply({"type": "reply.prepare", "stream_part": stream, "text": text,
                          "id": f"run{mid}", "source_id": str(mid), "expression": "happy"})

    def test_multiple_follow_ups_share_one_reply(self):
        self.message(3)
        self.activity(1, "end")
        self.prepare(1, "answer")
        self.assertEqual(self.state.current()[0], "thinking")
        self.message(4, "answer")
        self.assertEqual(self.state.current()[0], "idle")
        self.assertEqual(self.state.messages[-1].expression, "happy")
        self.assertEqual(len(self.state.messages), 4)

    def test_independent_turn_survives_first_reply(self):
        self.activity(2, "start")
        self.activity(1, "end")
        self.prepare(1, "first", stream=False)
        self.message(3, "first")
        self.assertEqual(list(self.state.thinking), ["run2"])
        self.activity(2, "end")
        self.prepare(2, "second")
        self.message(4, "second")
        self.assertEqual(self.state.current()[0], "idle")

    def test_new_input_after_generation_waits_for_its_own_reply(self):
        self.activity(1, "end")
        self.message(3)
        self.prepare(1, "answer", stream=False)
        self.message(4, "answer")
        self.assertEqual(list(self.state.thinking), ["qq:3"])

    def test_stream_does_not_absorb_input_after_first_prepare(self):
        self.prepare(1, "first")
        self.message(3)
        self.activity(1, "end")
        self.prepare(1, "tail")
        self.message(4, "first")
        self.message(5, "tail")
        self.assertEqual(list(self.state.thinking), ["qq:3"])
        self.assertFalse(self.state.messages[-1].reaction)

    def test_delayed_start_can_still_confirm_a_separate_turn(self):
        self.prepare(1, "first")
        self.message(3, "first")
        self.assertEqual(self.state.current()[0], "idle")
        self.activity(2, "start")
        self.assertEqual(list(self.state.thinking), ["run2"])
        self.prepare(2, "second")
        self.message(4, "second")
        self.assertEqual(self.state.current()[0], "idle")


class ProactiveStateTest(unittest.TestCase):
    def test_timeout_and_concurrent_input(self):
        state = PetState(BEHAVIOR, clock=lambda: 0, thinking_seconds=5)
        state.apply({"type": "proactive.start", "id": "a"})
        self.assertEqual(state.current()[0], "thinking")
        state.clock = lambda: 5
        self.assertEqual(state.current()[0], "idle")
        state.apply({"type": "chat.message", "role": "user", "message_id": 4, "text": "hello"})
        state.apply({"type": "proactive.start", "id": "b"})
        state.apply({"type": "reply.prepare", "stream_part": True, "id": "b", "text": "hi",
                     "source_id": "proactive:b", "expression": "happy"})
        state.apply({"type": "chat.message", "role": "bot", "message_id": 5, "text": "hi"})
        state.apply({"type": "proactive.end", "id": "b"})
        self.assertEqual(state.messages[-1].expression, "happy")
        self.assertEqual(list(state.thinking), ["qq:4"])
        self.assertEqual(state.current()[0], "thinking")

    def test_icon_echo_is_one_shot_and_specific_to_bot_image(self):
        state = PetState(BEHAVIOR, clock=lambda: 0)
        digest = "ab" * 16

        def picture(mid, file, role="bot"):
            segment = {"type": "image", "data": {"file": file + ".png"}}
            state.apply(onebot_event({"message_id": mid, "message": [segment]}, role))
            return state.messages[-1].qq_icon

        prepare = {"type": "reply.prepare", "stream_part": True, "id": "a",
                   "text": "hi", "expression": "happy", "icon_md5": digest}
        state.apply(prepare)
        self.assertFalse(picture(1, digest, "user"))
        self.assertFalse(picture(2, "cd" * 16))
        state.apply(onebot_event({"message_id": 3, "message": "hi"}, "bot"))
        self.assertTrue(picture(4, digest.upper()))
        self.assertFalse(picture(5, digest))
        state.apply(prepare)
        state.clock = lambda: 11
        self.assertFalse(picture(6, digest))

    def test_medallion_base64_echo(self):
        from hashlib import md5

        icons = Path(__file__).with_name("astrbot_plugin_claude_pet") / "emotion_icons"
        for mood in set(BEHAVIOR["expressions"]) - {"neutral"}:
            with self.subTest(mood=mood):
                png = (icons / f"{mood}.png").read_bytes()
                state = PetState(BEHAVIOR, clock=lambda: 0)
                state.apply({"type": "reply.prepare", "stream_part": True, "id": "a",
                             "text": "hi", "expression": mood,
                             "icon_md5": md5(png, usedforsecurity=False).hexdigest()})
                file = "base64://" + base64.b64encode(png).decode("ascii")
                segment = {"type": "image", "data": {"file": file}}
                state.apply(onebot_event({"message_id": 1, "message": [segment]}, "bot"))
                self.assertTrue(state.messages[-1].qq_icon)
                self.assertFalse(state.pending_icons)

    def test_cancel_only_failed_segment(self):
        state = PetState(BEHAVIOR)
        for part in ("a", "b"):
            state.apply({"type": "reply.prepare", "id": "turn", "part_id": part,
                         "stream_part": True, "text": "hi", "expression": "happy"})
        state.apply({"type": "reply.cancel", "id": "turn", "part_id": "b"})
        self.assertEqual([p.part_id for p in state.stream_parts], ["a"])

    def test_no_report_does_not_leave_thinking_active(self):
        state = PetState(BEHAVIOR, clock=lambda: 0)
        state.apply({"type": "proactive.start", "id": "a"})
        state.apply({"type": "reply.prepare", "id": "a", "part_id": "1",
                     "stream_part": True, "text": "hi", "expression": "happy"})
        state.apply({"type": "proactive.end", "id": "a"})
        self.assertEqual(state.current()[0], "thinking")
        state.clock = lambda: 2
        self.assertEqual(state.current()[0], "idle")
        state.clock = lambda: 61
        state.apply(onebot_event({"message_id": 1, "message": "hi"}, "bot"))
        self.assertEqual(state.messages[-1].expression, "neutral")


class InteractionNoteTest(unittest.TestCase):
    def test_fields_and_prompt(self):
        from astrbot_plugin_claude_pet.interactions import interaction_fields, interaction_prompt

        custom, note = '递给你"茶"', '我说"早安"\\好呀'
        for mode, phrase in (("ask", "动作还没有发生"), ("direct", "已经直接进行了互动")):
            for action in ("pat", "custom"):
                plain = interaction_fields(action, mode, custom)
                self.assertNotIn("note", plain)
                self.assertEqual(interaction_fields(action, mode, custom, "  "), plain)
                item = interaction_fields(action, mode, custom, f" {note} ")
                self.assertEqual(item, dict(plain, note=note))
                prompt = interaction_prompt(item)
                self.assertIn(phrase, prompt)
                self.assertIn("用户此时对你说：" + json.dumps(note, ensure_ascii=False), prompt)
                if action == "custom":
                    self.assertIn(json.dumps(custom, ensure_ascii=False), prompt)
        self.assertEqual(interaction_fields("pat", "ask", note="茶"*200)["note"], "茶"*200)
        with self.assertRaises(ValueError):
            interaction_fields("custom", "ask", note=note)
        for bad in (None, 1, "a\0b", "a\nb", "a\r", "a\u2028b", "茶"*201):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                interaction_prompt({"action": "pat", "consent": "ask", "note": bad})

    def test_queue_order_and_expiry(self):
        from receiver import Diagnostics, INTERACTION_TTL_SECONDS, Receiver

        profile = ("11", "22")
        with patch("receiver.ThreadingHTTPServer.__init__", return_value=None):
            server = Receiver(0, "offline-test", {profile: None}, Queue(), Diagnostics(None))
        with patch("receiver.monotonic", return_value=0) as clock:
            first = server.add_interaction(profile, "pat", "ask")
            blocked = server.add_interaction(profile, "hug", "direct", note="私语")
            self.assertNotIn("私语", server.diagnostics.latest)
            clock.return_value = 1
            last = server.add_interaction(profile, "pat", "direct")
            self.assertEqual([i["id"] for i in server.take_interactions(profile)], [first])
            self.assertEqual(server.take_interactions(profile), [])
            clock.return_value = INTERACTION_TTL_SECONDS
            server.bridge_checks[profile] = clock.return_value, True, False
            self.assertEqual([i["id"] for i in server.take_interactions(profile)], [last])
            self.assertIn("升级", server.interaction_timeout(profile, blocked))
            self.assertIn("回执", server.interaction_timeout(profile, last))
            self.assertEqual(server.take_interactions(profile, supports_notes=True), [])


@unittest.skipUnless(find_spec("astrbot") and find_spec("astrbot_plugin_proactive_chat"),
                     "requires AstrBot and Proactive Chat")
class ProactiveIntegrationTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        root = cls.enterClassContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        cls.enterClassContext(patch.dict(os.environ, ASTRBOT_ROOT=root))
        from astrbot.core.star.star_handler import star_handlers_registry, star_map
        from astrbot_plugin_claude_pet import main
        from astrbot_plugin_proactive_chat.core.services.llm_service import LlmService
        from astrbot_plugin_proactive_chat.core.services.sender_service import SenderService

        cls.pet = main
        cls.LlmService, cls.SenderService = LlmService, SenderService
        cls.handlers = [h for h in star_handlers_registry._handlers if h.handler_module_path == main.__name__]
        cls.enterClassContext(patch.object(star_map[main.__name__], "activated", True))

    def setUp(self):
        self.state = PetState(BEHAVIOR)
        self.config = {"tts_settings": {"enable_tts": False}, "proactive_prompt": "hello"}
        self.events = []
        self.qq_icons = False
        self.bridge = self.pet.ClaudePetBridge(SimpleNamespace(), {
            "bot_qq": "11", "peer_qq": "22", "emotion_mode": "tool",
        })
        for h in self.handlers:
            self.enterContext(patch.object(h, "handler", getattr(self.bridge, h.handler_name)))

        async def publish(body):
            self.events.append(body)
            event = dict(body)
            if not self.qq_icons:
                event.pop("icon_md5", None)
            return {"status": self.state.apply(event), "qq_icon": "icon_md5" in event}

        self.bridge.publish = publish
        self.context = SimpleNamespace(send_message=AsyncMock(return_value=True))
        plugin = SimpleNamespace(
            context=self.context, session_data={SESSION: {"self_id": "11"}},
            config_service=SimpleNamespace(get_session_config=lambda _: self.config),
            session_service=SimpleNamespace(get_session_log_str=lambda *_: "test"),
            context_service=SimpleNamespace(sanitize_history_content=lambda history: history,
                                            make_temp_text_part=lambda _: None),
            telemetry=None, timezone=None,
        )
        self.sender = self.SenderService(plugin)
        self.llm = self.LlmService(plugin)
        self.event = self.sender.build_proactive_event(SESSION)

    async def deliver(self, reply):
        provider = SimpleNamespace(text_chat=AsyncMock(return_value=self.pet.LLMResponse(
            role="assistant", completion_text=reply)))
        self.llm.resolve_chat_provider = AsyncMock(return_value=provider)
        response, _ = await self.llm.generate_llm_response(
            SESSION, self.config, [], "persona", 0, event=self.event)
        self.prompt = provider.text_chat.await_args.kwargs["system_prompt"]
        self.assertEqual(self.prompt.count("[[pet_emotion="), 1)
        self.assertNotIn("express_emotion", self.prompt)
        self.assertEqual(self.state.current()[0], "thinking")
        original = self.event.send
        sent = await self.sender.send_proactive_message(
            SESSION, self.llm.extract_response_text(response), event=self.event,
            initial_chain=self.llm.extract_response_chain(response))
        self.assertEqual(self.event.send, original)
        self.assertEqual(self.state.current()[0], "thinking" if sent else "idle")
        return sent

    def receive(self):
        for i, call in enumerate(self.context.send_message.await_args_list):
            text = call.args[1].get_plain_text()
            self.assertNotIn("pet_emotion", text)
            self.state.apply(onebot_event({"message_id": i, "message": text}, "bot"))
        self.assertEqual(self.state.current()[0], "idle")
        return list(self.state.messages)

    async def test_split_after_cleanup(self):
        self.bridge.config["emotion_mode"] = "label"
        self.config["segmented_reply_settings"] = dict(
            enable=True, interval="0,0", split_mode="words", split_words=["。"],
            enable_content_cleanup=True, content_cleanup_rule="。$")
        self.assertTrue(await self.deliver("[[pet_emotion=embarrassed]]\n早。嗯。嗯。"))
        messages = self.receive()
        self.assertEqual([m.text for m in messages], ["早", "嗯", "嗯"])
        self.assertEqual([m.reaction for m in messages], [True, False, False])
        self.assertTrue(all(m.expression == "embarrassed" and m.speaks for m in messages))
        self.assertFalse(self.state.stream_parts)

    async def test_qq_icons_through_local_receiver(self):
        from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import AiocqhttpMessageEvent
        from astrbot_plugin_proactive_chat.core.adapters.astrbot_event import PlatformStatus
        from chat_view import ChatBubble
        from receiver import Diagnostics, Receiver

        # Use the actual HTTP acknowledgement and OneBot conversion, never a QQ client.
        inbox = Queue()
        server = Receiver(0, "offline-test", {("11", "22"): None}, inbox, Diagnostics(None))
        server.expressions = tuple(BEHAVIOR["expressions"])
        self.bridge.emotions = server.expressions
        self.bridge.config.update(secret=server.secret, port=server.server_port)
        del self.bridge.publish
        self.config["segmented_reply_settings"] = dict(enable=True, interval="0,0")
        platform = SimpleNamespace(meta=lambda: SimpleNamespace(id="test", name="aiocqhttp"),
                                   status=PlatformStatus.RUNNING, send_by_session=AsyncMock())
        self.context.platform_manager = SimpleNamespace(platform_insts=[platform])

        def apply_events():
            while (job := inbox.get()) is not None:
                _, body, answer = job
                answer.set_result(self.state.apply(body))

        consumer = Thread(target=apply_events, daemon=True)
        consumer.start()
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            cases = [(False, "happy"), *((True, mood) for mood in server.expressions)]
            for index, (enabled, mood) in enumerate(cases):
                with self.subTest(enabled=enabled, mood=mood):
                    server.qq_emotion_images = enabled
                    platform.send_by_session.reset_mock()
                    self.event = self.sender.build_proactive_event(SESSION)
                    self.assertTrue(await self.deliver(f"[[pet_emotion={mood}]]\n早。嗯。"))
                    self.context.send_message.assert_not_awaited()
                    calls = platform.send_by_session.await_args_list
                    prefix = enabled and mood != "neutral"
                    self.assertEqual(len(calls), 2 + int(prefix))
                    for i, call in enumerate(calls):
                        payload = await AiocqhttpMessageEvent._parse_onebot_json(call.args[1])
                        is_icon = prefix and i == 0
                        self.assertEqual([p["type"] for p in payload], ["image"] if is_icon else ["text"])
                        if is_icon:
                            from PIL import Image
                            encoded = payload[0]["data"]["file"].removeprefix("base64://")
                            png = base64.b64decode(encoded, validate=True)
                            self.assertEqual(png, (self.pet.ICON_DIR / f"{mood}.png").read_bytes())
                            with Image.open(BytesIO(png)) as icon:
                                self.assertEqual((icon.format, icon.mode, icon.size), ("PNG", "RGBA", (208, 208)))
                                self.assertEqual(icon.getchannel("A").getextrema(), (0, 255))
                        self.state.apply(onebot_event({"message_id": index * 3 + i, "message": payload}, "bot"))
                        message = self.state.messages[-1]
                        self.assertEqual(message.qq_icon, is_icon)
                        self.assertEqual(len(message.parts), 1)
                        bubble = SimpleNamespace(pending=deque())
                        ChatBubble.enqueue(bubble, message)
                        if is_icon:
                            self.assertFalse(bubble.pending)
                            self.assertFalse(message.speaks or message.reaction)
                            self.assertEqual(self.state.current()[0], "thinking")
                            continue
                        position = i - int(prefix)
                        self.assertEqual(message.expression, mood)
                        self.assertEqual(message.reaction, position == 0 and mood != "neutral")
                        self.assertEqual(bubble.pending[0].parts, (("早。", "嗯。")[position],))
                    self.assertFalse(self.state.pending_icons)
        finally:
            server.shutdown()
            server.server_close()
            inbox.put(None)
            consumer.join(1)
            worker.join(1)

    async def test_qq_icon_stream(self):
        from astrbot.core.message.message_event_result import MessageChain

        async def parts():
            for text in ("[[pet_emo", "tion=happy]]\n第一段", "第二段"):
                yield MessageChain([self.pet.Plain(text=text)])

        async def stream(chunks):
            async for chunk in chunks:
                await self.event.send(chunk)

        self.event.platform_meta = SimpleNamespace(id="test", name="aiocqhttp")
        self.event.message_obj.message_id = "ordinary"
        self.event.set_extra("claude_pet_thinking", "abc")
        self.event.send = AsyncMock()
        self.event.send_streaming = stream
        self.bridge.config["emotion_mode"] = "label"
        self.bridge.publish = AsyncMock(return_value={"status": "applied", "qq_icon": True})
        await self.bridge.require_reply_emotion(self.event, self.pet.ProviderRequest(prompt="hi"))
        await self.event.send_streaming(parts())
        chains = [c.args[0].chain for c in self.event.send.await_args_list]
        self.assertEqual([self.pet.plain_text(c) for c in chains], ["", "第一段", "第二段"])
        self.assertEqual([len(c) for c in chains], [1, 1, 1])
        self.assertIsInstance(chains[0][0], self.pet.Image)

    async def test_icon_failure_preserves_original_message_and_does_not_retry(self):
        from astrbot.core.message.message_event_result import MessageChain, MessageEventResult

        for error in (False, RuntimeError("image rejected"), True):
            with self.subTest(error=error):
                event = self.sender.build_proactive_event(SESSION)
                event.platform_meta = SimpleNamespace(id="test", name="aiocqhttp")
                event.set_extra("claude_pet_thinking", "def")
                event.set_extra(self.pet.EMOTION_KEY, "angry")
                self.qq_icons = True
                original = MessageChain([self.pet.Plain(text="hi"), self.pet.Image.fromBytes(b"other")])
                tail = MessageChain([self.pet.Plain(text="bye")])
                result = MessageEventResult()
                result.chain = original.chain + tail.chain
                event.set_result(result)
                capture = AsyncMock(side_effect=[error, True, True])
                event.send = capture
                await self.bridge.prepare_reply(event)
                self.assertTrue(await event.send(original))
                self.assertTrue(await event.send(tail))
                await self.bridge.restore_result_send(event)
                prefix, body, last = [call.args[0] for call in capture.await_args_list]
                self.assertEqual(len(prefix.chain), 1)
                self.assertIsInstance(prefix.chain[0], self.pet.Image)
                self.assertIs(body, original)
                self.assertIs(last, tail)
                self.assertEqual(len(body.chain), 2)
                self.assertEqual(body.chain + last.chain, result.chain)

    async def test_concurrent_segments_wait_for_icon(self):
        from astrbot.core.message.message_event_result import MessageChain, MessageEventResult

        event = self.event
        event.platform_meta = SimpleNamespace(id="test", name="aiocqhttp")
        event.set_extra("claude_pet_thinking", "abc")
        event.set_extra(self.pet.EMOTION_KEY, "happy")
        result = MessageEventResult()
        result.chain = [self.pet.Plain(text="first"), self.pet.Plain(text="last")]
        event.set_result(result)
        sent = []

        async def send(message):
            if isinstance(message.chain[0], self.pet.Image):
                await asyncio.sleep(0)
                sent.append("icon")
            else:
                sent.append(message.get_plain_text())

        event.send = send
        self.qq_icons = True
        await self.bridge.prepare_reply(event)
        await asyncio.gather(*(event.send(MessageChain([part])) for part in result.chain))
        await self.bridge.restore_result_send(event)
        self.assertEqual(sent, ["icon", "first", "last"])

    async def test_proactive_icon_failure_does_not_fail_text(self):
        self.qq_icons = True
        self.event.platform_meta = SimpleNamespace(id="test", name="aiocqhttp")
        self.context.send_message.side_effect = [False, True]
        self.assertTrue(await self.deliver("[[pet_emotion=happy]]\nhello"))
        self.assertFalse(self.event.proactive_send_failed)
        prefix, body = [call.args[1] for call in self.context.send_message.await_args_list]
        self.assertIsInstance(prefix.chain[0], self.pet.Image)
        self.assertEqual(body.get_plain_text(), "hello")
        self.assertEqual(len(body.chain), 1)

    async def test_interaction_poll_and_onebot_submission(self):
        from astrbot_plugin_claude_pet.interactions import DESCRIPTIONS, INTERACTIONS, MODES
        from receiver import Diagnostics, Receiver

        server = Receiver(0, "offline-test", {("11", "22"): None}, Queue(), Diagnostics(None))
        self.addCleanup(server.server_close)
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(server.shutdown)
        self.bridge.config.update(secret=server.secret, port=server.server_port)
        body = {"version": 2, "bot_qq": "11", "peer_qq": "22"}

        def poll(**fields):
            return self.bridge._request("interactions", dict(body, **fields), server.secret)

        # A full queue can exceed the old 4096-byte response limit.
        custom = "扮演茶会的主人，" + "递给你一杯加了蜂蜜的红茶" * 60
        expected = []
        self.assertEqual(set(INTERACTIONS), {"pat", "pinch", "hug", "kiss_cheek", "kiss_forehead",
                                             "kiss_lips", "custom"})
        for action in INTERACTIONS:
            for mode in ("ask", "direct"):
                identifier = server.add_interaction(("11", "22"), action, mode, custom if action == "custom" else "")
                expected.append((identifier, action, mode))
        self.assertEqual(poll()["interactions"], [])
        self.assertIn("升级", server.bridge_status(("11", "22")))
        self.assertEqual(poll(peer_qq="33", interaction_modes=True)["status"], "profile_mismatch")
        items = poll(interaction_modes=True)["interactions"]
        self.assertEqual([(i["id"], i["action"], i["consent"]) for i in items], expected)
        self.assertEqual(poll(interaction_modes=True)["interactions"], [])
        noted = server.add_interaction(("11", "22"), "custom", "ask", custom, "一起喝吗？")
        tail = server.add_interaction(("11", "22"), "hug", "direct")
        self.assertEqual(poll(interaction_modes=True)["interactions"], [])
        self.assertEqual(poll(interaction_modes=True, interaction_notes=1)["interactions"], [])
        self.assertIn("升级", server.bridge_status(("11", "22")))
        extra = poll(interaction_modes=True, interaction_notes=True)["interactions"]
        self.assertEqual([i["id"] for i in extra], [noted, tail])
        self.assertEqual(extra[0]["note"], "一起喝吗？")
        self.assertNotIn("note", extra[1])
        items.extend(extra)
        self.assertNotIn(custom, server.diagnostics.latest)
        client = SimpleNamespace(call_action=AsyncMock(return_value={"user_id": 11}))
        adapter = SimpleNamespace(meta=lambda: SimpleNamespace(id="test", name="aiocqhttp"),
                                  get_client=lambda: client, convert_message=AsyncMock(side_effect=lambda event: event),
                                  handle_msg=AsyncMock())
        self.bridge.context = SimpleNamespace(platform_manager=SimpleNamespace(platform_insts=[adapter]))
        for item in items:
            self.assertEqual(await self.bridge.submit_interaction(item, "11", "22"), "submitted")
            payload = adapter.handle_msg.await_args.args[0]
            self.assertEqual((payload.message_type, payload.self_id, payload.user_id), ("private", 11, 22))
            self.assertEqual(payload.sender["nickname"], "用户")
            self.assertTrue(payload.raw_message.startswith("【桌宠互动】用户"))
            self.assertIn(DESCRIPTIONS.get(item["action"], custom), payload.raw_message)
            self.assertEqual("custom_text" in item, item["action"] == "custom")
            self.assertIn("动作还没有发生" if item["consent"] == "ask" else "已经直接进行了互动",
                          payload.raw_message)
            if item["id"] == noted:
                self.assertIn("一起喝吗？", payload.raw_message)
        self.assertEqual(adapter.handle_msg.await_count, len(INTERACTIONS)*len(MODES) + 2)

    async def test_invalid_interactions_never_submit(self):
        for fields in ({"action": "pat"}, {"action": "wave", "consent": "direct"},
                       {"action": "hug", "consent": "bad"}, {"action": "custom", "consent": "ask"},
                       {"action": "custom", "consent": "direct", "custom_text": "   "},
                       {"action": "custom", "consent": "ask", "custom_text": "hi\nthere"}):
            self.assertEqual(await self.bridge.submit_interaction(fields, "11", "22"), "failed")

    async def test_failed_send(self):
        self.context.send_message.return_value = False
        self.assertFalse(await self.deliver("[[pet_emotion=angry]]\nhello"))
        self.assertFalse(self.state.stream_parts)
        self.assertEqual([e["type"] for e in self.events],
                         ["proactive.start", "reply.prepare", "reply.cancel", "proactive.end"])

    async def test_failure_of_first_fragment_keeps_tracking(self):
        self.config["segmented_reply_settings"] = dict(
            enable=True, interval="0,0", split_mode="words", split_words=["。"])
        self.context.send_message.side_effect = [False, True]
        self.assertTrue(await self.deliver("[[pet_emotion=happy]]\n早。好。"))
        self.assertEqual([e["type"] for e in self.events],
                         ["proactive.start", "reply.prepare", "reply.cancel", "reply.prepare", "proactive.end"])
        self.assertEqual(len(self.state.stream_parts), 1)
        self.assertIn("好", self.state.stream_parts[0].text)

    async def test_all_fragments_failed_clean_up_on_task_completion(self):
        self.config["segmented_reply_settings"] = dict(
            enable=True, interval="0,0", split_mode="words", split_words=["。"])
        self.context.send_message.return_value = False
        original = self.event.send

        async def generate_and_send():
            self.llm.resolve_chat_provider = AsyncMock(return_value=SimpleNamespace(
                text_chat=AsyncMock(return_value=self.pet.LLMResponse(
                    role="assistant", completion_text="[[pet_emotion=happy]]\n早。好。"))))
            response, _ = await self.llm.generate_llm_response(
                SESSION, self.config, [], "persona", 0, event=self.event)
            return await self.sender.send_proactive_message(
                SESSION, response.completion_text, event=self.event)

        self.assertFalse(await asyncio.create_task(generate_and_send()))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(self.event.send, original)
        self.assertFalse(self.state.stream_parts)
        self.assertEqual(self.state.current()[0], "idle")
        self.assertEqual([e["type"] for e in self.events],
                         ["proactive.start", "reply.prepare", "reply.cancel",
                          "reply.prepare", "reply.cancel", "proactive.end"])

    async def test_local_bridge_transport_errors(self):
        from http.client import IncompleteRead
        from urllib.request import HTTPRedirectHandler
        with patch.object(self.pet.urllib.request, "build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.read.side_effect = [IncompleteRead(b""), b"[" * 2000, b'{"status": "ok"}']
            for expected in ("unconfirmed", "unconfirmed", "ok"):
                result = self.bridge._request("events", {}, "test-only")
                self.assertEqual(result["status"], expected)
            redirects = [h for h in build.call_args.args if isinstance(h, HTTPRedirectHandler)]
            self.assertEqual(len(redirects), 1)
            self.assertIsNone(redirects[0].redirect_request(None, None, 302, "", {}, ""))

    async def test_missing_label(self):
        self.bridge.config["emotion_mode"] = "label"
        self.assertTrue(await self.deliver("hello"))
        self.assertEqual(self.receive()[0].expression, "neutral")

    async def test_offline_bridge_does_not_block_qq(self):
        self.bridge.publish = AsyncMock(return_value={"status": "unconfirmed"})
        self.config["segmented_reply_settings"] = dict(enable=True, interval="0,0")
        self.llm.resolve_chat_provider = AsyncMock(return_value=SimpleNamespace(
            text_chat=AsyncMock(return_value=self.pet.LLMResponse(
                role="assistant", completion_text="[[pet_emotion=happy]]\n早。嗯。"))))
        response, _ = await self.llm.generate_llm_response(
            SESSION, self.config, [], "persona", 0, event=self.event)
        self.assertTrue(await self.sender.send_proactive_message(
            SESSION, response.completion_text, event=self.event))
        self.assertEqual([m.text for m in self.receive()], ["早。", "嗯。"])
        calls = [c.args[0]["type"] for c in self.bridge.publish.await_args_list]
        self.assertEqual(calls.count("reply.prepare"), 1)

    async def test_unavailable_label(self):
        self.assertTrue(await self.deliver("[[pet_emotion=sad]]\nhello"))
        self.assertNotIn("sad", self.prompt)
        self.assertEqual(self.receive()[0].expression, "neutral")

    async def test_loaded_expressions(self):
        from posture import reading_loop_frames
        from sprite_assets import load_motion_frames, load_reading_returns, load_seated_expressions

        root = Path(__file__).resolve().parent
        idle = reading_loop_frames(root, BEHAVIOR["reading_loop"])
        closed = BEHAVIOR["motions"]["seated_speaking_closed"]["sequence"]
        expressions = load_seated_expressions(root, BEHAVIOR)
        returns = load_reading_returns(root, BEHAVIOR, idle,
                                       (load_motion_frames(root, closed), closed["fps"]), expressions)
        self.assertEqual(BEHAVIOR["expressions"], self.pet.EMOTION_NAMES)
        self.assertEqual(set(returns), set(BEHAVIOR["expressions"]))
        for mood, (frames, fps) in returns.items():
            self.assertEqual((len(frames), fps), (14, 20))
            if mood == "neutral":
                self.assertEqual(frames[-1], idle[0])
            else:
                clips = expressions[mood]
                self.assertEqual(frames[0], clips["speaking_closed"][0][0])
                self.assertEqual(frames[-1], clips["reading_fade"][0][0])
                for action, count in (("enter", 16), ("speaking", 100), ("speaking_closed", 100),
                                      ("reading_fade", 100)):
                    self.assertEqual((len(clips[action][0]), clips[action][1]), (count, 20))
        self.bridge.emotions = self.pet.available_emotions([*returns, "unknown"])
        for name in ("scared", "sad", "surprised", "confused"):
            self.event = self.sender.build_proactive_event(SESSION)
            self.assertTrue(await self.deliver(f"[[pet_emotion={name}]]\n{name}"))
            self.assertIn(name, self.prompt)
            self.assertNotIn("unknown", self.prompt)
        self.assertEqual([m.expression for m in self.receive()], ["scared", "sad", "surprised", "confused"])

    async def test_confused_tool_requires_desktop_support(self):
        self.assertNotIn("confused", self.bridge.emotions)
        await self.bridge.express_emotion(self.event, "confused")
        self.assertIsNone(self.event.get_extra(self.pet.EMOTION_KEY))
        self.bridge.emotions = self.pet.available_emotions(["neutral", "confused"])
        self.assertIn("confused 是疑惑", self.pet.emotion_prompt("tool", self.bridge.emotions))
        await self.bridge.express_emotion(self.event, "confused")
        self.assertEqual(self.event.get_extra(self.pet.EMOTION_KEY), "confused")
        self.assertEqual(self.events[-1]["name"], "confused")

    async def test_interrupted_before_send(self):
        async def generate():
            await self.llm.dispatch_llm_request_hooks(self.event, self.pet.ProviderRequest(prompt="hi"))
        await asyncio.create_task(generate())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual([e["type"] for e in self.events], ["proactive.start", "proactive.end"])
        self.assertEqual(self.state.current()[0], "idle")

    async def test_other_chat_ignored(self):
        for session in ("test:GroupMessage:22", "test:FriendMessage:33"):
            event = self.sender.build_proactive_event(session)
            event.message_obj.self_id = "11"
            req = self.pet.ProviderRequest(prompt="hi", system_prompt="persona")
            await self.llm.dispatch_llm_request_hooks(event, req)
            self.assertEqual(req.system_prompt, "persona")
        self.assertFalse(self.events)

    async def test_ordinary_modes(self):
        from astrbot.core.message.message_event_result import MessageChain, MessageEventResult
        self.bridge.ensure_polling = lambda: None
        self.qq_icons = True
        for mode in ("tool", "label"):
            self.context.send_message.reset_mock()
            self.bridge.config["emotion_mode"] = mode
            event = self.sender.build_proactive_event(SESSION)
            event.platform_meta = SimpleNamespace(id="test", name="aiocqhttp")
            event.message_obj.message_id = mode
            await self.bridge.start_thinking(event, None)
            req = self.pet.ProviderRequest(prompt="hi")
            await self.llm.dispatch_llm_request_hooks(event, req)
            self.assertEqual(event.get_extra(self.pet.MODE_KEY), mode)
            if mode == "tool":
                self.assertIn("向用户输出正式回复", req.system_prompt)
                self.assertIn("express_emotion", req.system_prompt)
                await self.bridge.express_emotion(event, "happy")
            else:
                self.assertIn("[[pet_emotion=", req.system_prompt)
                response = self.pet.LLMResponse(role="assistant", completion_text="[[pet_emotion=happy]]\nhi")
                await self.llm.dispatch_llm_response_hooks(event, response)
                self.assertEqual(response.completion_text, "hi")
            await self.bridge.finish_generation(event, None, None)
            result = MessageEventResult()
            result.chain = [self.pet.Plain(text="hi")]
            event.set_result(result)
            await self.bridge.prepare_reply(event)
            await event.send(MessageChain(result.chain))
            prefix, sent = [call.args[1].chain for call in self.context.send_message.await_args_list]
            self.assertEqual(len(result.chain), 1)
            self.assertEqual(sent, result.chain)
            self.assertEqual(len(prefix), 1)
            self.assertIsInstance(prefix[0], self.pet.Image)
            await self.bridge.restore_result_send(event)
            self.state.apply(onebot_event({"message_id": mode, "message": "hi"}, "bot"))
            self.assertEqual(self.state.messages[-1].expression, "happy")
            self.assertFalse(self.state.thinking)
        self.assertFalse(any(e["type"].startswith("proactive.") for e in self.events))
