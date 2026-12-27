"""Two local modes, with synthetic conversations and no external applications."""
import http.client
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image

import access_setup
import agent_client
import agent_link
import agent_pictures
import agy_interaction
import desktop
from receiver import Diagnostics
from state import PetState

TOKEN = "agent-test-" + "x"*32
WINDOW = "window-test-" + "x"*32


class SetupTest(unittest.TestCase):
    def test_cc_spoken_lines(self):
        for key, label in desktop.INTERACTIONS.items():
            raw = "一起散步" if key == "custom" else label
            self.assertEqual(agent_link.cc_phrase(key, "direct", raw), raw)
            question = agent_link.cc_phrase(key, "ask", raw)
            self.assertTrue(question.endswith("？"))
            for mode in ("ask", "direct"):
                steps = agent_link.cc_interaction_steps(key, mode, raw, "今天辛苦啦")
                ctx = agent_link.cc_context(steps)
                self.assertEqual(ctx, "> " + (question if mode == "ask" else raw) + "\n> 今天辛苦啦")
                for term in ("用户", "桌宠互动", "请求", "已经直接", "唤醒编号", "附言"):
                    self.assertNotIn(term, ctx)
        self.assertEqual(agent_link.cc_phrase("custom", "ask", "要喝茶吗？"), "要喝茶吗？")

    def test_filter_selection_custom_pairs_and_off(self):
        def clean(text, pairs):
            return agent_link.dialogue(text, ("happy",), pairs)[0]

        raw = " **重点**（说明） *旁白* (动作) "
        self.assertEqual(clean(raw, ()), raw)
        self.assertEqual(agent_link.dialogue("**重点**\n[emotion:happy]", ("happy",), ()),
                         ("**重点**", "happy"))
        self.assertEqual(clean("**重点**照常*隐藏*", (("*", "*"),)), "**重点**照常")
        self.assertEqual(clean("**动作**照常*强调*", (("**", "**"),)), "照常*强调*")
        rules = agent_link.filter_rules(True, [False]*4, [["【", "】"], ["<a>", "</a>"]])
        pairs = agent_link.filter_pairs(rules)
        self.assertEqual(clean("【动作【嵌套】】（保留）<a>移除</a>你好", pairs), "（保留）你好")
        self.assertEqual(clean("【未闭合", pairs), "【未闭合")
        self.assertEqual(clean("`【保留】` [文档](https://example.com)", pairs),
                         "`【保留】` [文档](https://example.com)")
        self.assertEqual(clean("||自定义||你好", (("||", "||"),)), "你好")
        self.assertEqual(clean("【自定义】", pairs), "")
        self.assertEqual(clean("（保留）(移除)", (("(", ")"),)), "（保留）")
        self.assertEqual(clean("〔.*内容.*〕答复", (("〔.*", ".*〕"),)), "答复")

    def test_invalid_profile_disables_only_that_app(self):
        rules = agent_link.filter_rules(True)
        for bad in ({"enabled": 1}, {"custom": [["【", ""], ["", ""]]}, {"presets": [True]},
                    {"custom": [["*", "*"], ["", ""]]}, {"custom": [["A"*9, "B"], ["", ""]]},
                    {"enabled": True, "presets": [False]*4}, {"custom": [None, None]}):
            self.assertEqual(agent_link.read_filters({"claude": bad, agent_link.AG: rules}), {agent_link.AG: rules})

    def test_only_two_builtin_apps_and_generic_codex(self):
        self.assertEqual(list(agent_link.APPS), ["claude", agent_link.AG])
        self.assertEqual(set(agent_link.CONFIGS), set(agent_link.APPS))
        self.assertEqual(agent_link.read_filters({"codex": agent_link.filter_rules(True)}), {})
        link = agent_link.SessionLink()
        link.wait("codex")
        self.assertEqual(link.phase, "idle")
        data = dict(session_id="synthetic", turn_id="one",
                    hook_event_name="UserPromptSubmit", prompt="连接小克")
        self.assertIsNone(agent_link.normalize("codex", data))
        with self.assertRaises(ValueError):
            agent_link.LinkEvent.parse(dict(app="codex", session="a"*64,
                                            kind="pair", turn="b"*32))
        with patch.object(sys, "argv", ["agent_link.py", "--xiaoke-link", "codex"]), \
                patch.object(sys, "stdin") as stdin, \
                patch.object(agent_link, "forward") as forward, patch("builtins.print"):
            agent_link.main()
            stdin.buffer.read.assert_not_called()
            forward.assert_not_called()
        prompt = access_setup.agent_prompt(Path("synthetic"), 32109)
        self.assertIn("agent_client.py", prompt)
        self.assertIn("--check", prompt)
        self.assertNotIn("--xiaoke-link", prompt)

    def test_legacy_codex_removal_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "synthetic-project"
            project.mkdir()
            script = root / "agent_link.py"
            script.write_text("# synthetic", encoding="utf-8")
            path = project / ".codex" / "hooks.json"
            with self.assertRaises(ValueError):
                agent_link.configure_project(project, "codex", script)
            with self.assertRaises(ValueError):
                agent_link.hook_entries("codex", script, sys.executable)
            self.assertFalse(path.exists())
            self.assertFalse(agent_link.configure_project(
                project, "codex", script, remove=True))
            self.assertFalse(path.exists())

            path.parent.mkdir()
            command = subprocess.list2cmdline([
                sys.executable, "-I", "-S", "-B", str(script.resolve()),
                "--xiaoke-link", "codex"])
            entry = {"hooks": [{"type": "command", "command": command, "timeout": 2}]}
            keep = {"hooks": [{"type": "command", "command": "keep"}]}
            events = ("UserPromptSubmit", "Stop", "Interrupt", "SessionEnd")
            before = {"hooks": {event: [keep, entry] for event in events}, "other": 7}
            path.write_text(json.dumps(before), encoding="utf-8")
            saved = path.read_bytes()
            other = root / "other.py"
            other.write_text("# other", encoding="utf-8")
            self.assertFalse(agent_link.configure_project(
                project, "codex", other, remove=True))
            self.assertEqual(path.read_bytes(), saved)
            self.assertTrue(agent_link.configure_project(
                project, "codex", script, remove=True))
            self.assertEqual(json.loads(path.read_bytes()),
                             {"hooks": {event: [keep] for event in events}, "other": 7})
            backups = list(path.parent.glob("hooks.json.xiaoke-*.bak"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), saved)
            self.assertFalse(agent_link.configure_project(
                project, "codex", script, remove=True))
            for invalid in ('{"hooks":', '{"hooks":1}', '{"hooks":{},"hooks":{}}'):
                path.write_text(invalid, encoding="utf-8")
                with self.assertRaises(ValueError):
                    agent_link.configure_project(project, "codex", script, remove=True)
                self.assertEqual(path.read_text(encoding="utf-8"), invalid)

    def test_expression_prompt_matches_runtime(self):
        names = json.loads((desktop.ROOT/"behaviors.json").read_bytes())["expressions"]
        self.assertEqual(set(names) - {"neutral"}, set(agent_pictures.MOODS))
        prompt = access_setup.expression_prompt((), 32109)
        self.assertNotIn("[emotion:", prompt)
        self.assertEqual(prompt.count("http://127.0.0.1:32109/"), 8)
        for url, name in agent_pictures.urls(32109).items():
            self.assertIn(f"![]({url})", prompt.splitlines())
            self.assertNotIn(f"![{names[name]}]", prompt)
        self.assertEqual(prompt.count("![]("), 8)
        for phrase in ("回复末尾", "正文后换行", "图片单独占一行", "方括号必须留空",
                       "绝不附加情绪名称", "严格格式", "不要为附图调用工具"):
            self.assertIn(phrase, prompt)
        self.assertNotIn("回复开头", prompt)
        filtered = access_setup.expression_prompt((("【", "】"), ("*", "*")), 32109)
        self.assertTrue(filtered.startswith(prompt))
        self.assertIn("【动作描写】", filtered)
        self.assertIn("台词放在外面", filtered)
        for name in names:
            self.assertEqual(agent_link.dialogue(f"你好！\n[emotion:{name}]", names), ("你好！", name))

    def test_cc_natural_cues_only_at_end(self):
        names = agent_pictures.MOODS
        self.assertEqual(set(agent_link.CC_CUES.values()), set(names))
        with patch.object(agent_pictures, "urls", side_effect=AssertionError):
            prompt = access_setup.expression_prompt((("【", "】"),), 32109, app="claude")
        for unwanted in ("http", "127.0.0.1", "![]", "[emotion:", "xiaoke-emotes"):
            self.assertNotIn(unwanted, prompt)
        self.assertIn("【动作描写】", prompt)
        for cue, name in agent_link.CC_CUES.items():
            self.assertIn(cue, prompt)
            self.assertEqual(agent_link.dialogue("好呀。"+cue+"\r\n", names, (), app="claude"), ("好呀。", name))
            self.assertEqual(agent_link.dialogue("（点头）好呀。"+cue, names, app="claude"), ("好呀。", name))
            for app in (None, agent_link.AG):
                self.assertEqual(agent_link.dialogue("好呀。"+cue, names, (), app=app), ("好呀。"+cue, None))
        self.assertEqual(list(agent_link.CC_CUES), [f"〔{value}〕" for value in agent_pictures.MOODS.values()])
        self.assertNotIn("〔轻笑〕", prompt)
        for cue, expected in (("〔轻笑〕", "happy"), ("〔\u200c惊讶〕", "surprised")):
            self.assertEqual(agent_link.dialogue("嗯。"+cue, names, (), app="claude"), ("嗯。", expected))
        for raw in ("（轻笑）", "〔开心〕你好", "好呀〔开心〕。", "好呀〔笑〕", "〔快乐〕", "好呀😊",
                    "引用 \\〔轻笑〕", "> 好呀。〔轻笑〕", "    〔轻笑〕", "`示例〔轻笑〕", "```\n示例〔轻笑〕"):
            self.assertEqual(agent_link.dialogue(raw, names, (), app="claude"), (raw, None))

    def test_picture_at_start_and_legacy_final_line(self):
        allowed = agent_pictures.urls(32109)
        url = next(iter(allowed))
        pic = f"![开心]({url})"
        empty = f"![]({url})"
        for raw, want in (
            (empty+" 你好！", "你好！"),
            (empty+"你好！", "你好！"),
            (empty+"\n正文", "正文"),
            (empty+"\r\n正文\r\n第二行", "正文\r\n第二行"),
            ("\r\n  "+empty+"\t正文", "正文"),
            (f"![](<{url}>) 正文", "正文"),
            (empty+"\n    缩进正文", "    缩进正文"),
            (empty+" **挥手**（动作）你好", "**挥手**（动作）你好"),
            (empty+" 正文 ![示例](https://example.org/a.png)",
             "正文 ![示例](https://example.org/a.png)"),
            (pic+"\n正文", "正文"),
            ("答复\r\n"+pic+"\n", "答复"),
            ("答复\n"+empty, "答复"),
            (empty, ""),
            (empty+" \r\n  ", ""),
            (pic, ""),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(agent_pictures.extract_picture(raw, allowed), (want, "happy"))

    def test_picture_rejects_non_protocol_content(self):
        allowed = agent_pictures.urls(32109)
        url = next(iter(allowed))
        pic = f"![]({url})"
        for raw in ("```md\n"+pic, "~~~\n"+pic, "    "+pic, "`"+pic+"`", "\\"+pic,
                    "```md\n"+pic+" 正文\n```", "\n    "+pic+" 正文",
                    "正文 "+pic, "正文\n"+pic+" 正文", "正文\n"+pic+"\n其他",
                    "![](https://example.org/happy.png) 正文",
                    pic+"(其他)", pic.replace("happy.png", "neutral.png")+" 正文",
                    pic.replace("32109", "32108")+" 正文",
                    pic.replace("127.0.0.1", "localhost")+" 正文",
                    pic[:-1]+"?test) 正文", pic[:-1]+"#x) 正文",
                    pic+" "+"a"*8192,
                    pic.replace("32109", "32108"), pic.replace("127.0.0.1", "example.org"),
                    pic[:-1]+"?test)", pic[1:], "a"*8192+"\n"+pic):
            with self.subTest(raw=raw[:120]):
                self.assertEqual(agent_pictures.extract_picture(raw, allowed), (raw, None))
        self.assertEqual(agent_pictures.extract_picture(pic, {}), (pic, None))

    def test_picture_cache_and_aspect_ratio(self):
        source = BytesIO()
        Image.new("RGBA", (208, 104), (70, 120, 180, 255)).save(source, "PNG")
        path = Mock()
        path.resolve.return_value = path
        path.stat.return_value.st_size = len(source.getvalue())
        path.read_bytes.return_value = source.getvalue()
        agent_pictures.png_bytes.cache_clear()
        self.addCleanup(agent_pictures.png_bytes.cache_clear)
        with patch.object(agent_pictures, "picture_path", return_value=path):
            data = agent_pictures.png_bytes("bubble", "happy")
            self.assertIs(data, agent_pictures.png_bytes("bubble", "happy"))
            path.read_bytes.assert_called_once_with()
            with Image.open(BytesIO(data)) as image:
                self.assertEqual((image.size, image.mode), ((40, 40), "RGBA"))
                self.assertEqual(image.getchannel("A").getbbox(), (0, 10, 40, 30))
            self.assertEqual(agent_pictures.png_bytes("sticker", "happy"), source.getvalue())

    def test_dialogue_filters_only_delimited_spans(self):
        for text, want, marker in (
            ("**挥手**，（歪头（看向门外））你好呀！\n[emotion:happy]", "你好呀！", "happy"),
            ("你（小声）来啦！*笑* (招手)", "你来啦！", None),
            ("**起身\n走近**\n早安。\n（挥手）", "早安。", None),
            ("早安。\n（挥手）\n再见！", "早安。\n再见！", None),
            ("早安！[emotion:unsupported]", "早安！", None),
            ("**XX**，（XXX）\n[emotion:happy]", "", "happy"),
            ("真开心！", "真开心！", None),
            ("没关系😊\n[emotion:neutral]", "没关系😊", "neutral"),
        ):
            with self.subTest(text=text):
                self.assertEqual(agent_link.dialogue(text, ("neutral", "happy")), (want, marker))
        for text in ("print(x) 和 [文档](https://example.org/a)", "`**示例**（保留）`", "`[emotion:happy]`",
                     "* 一\n* 二", "2*3*4 和 2 ** 3 ** 4", "```\n[emotion:happy]",
                     "```py\nprint('（示例）')\n[emotion:happy]\n```", "前文（未闭合", "前文**未闭合"):
            with self.subTest(text=text):
                self.assertEqual(agent_link.dialogue(text, ("neutral", "happy")), (text, None))

    def test_fresh_agent_avoids_busy_default_port(self):
        with patch.object(access_setup.socket, "socket") as socket, \
                patch.object(access_setup, "agent_steps", return_value=True):
            probe = socket.return_value.__enter__.return_value
            probe.bind.side_effect = [OSError(), None]
            probe.getsockname.return_value = ("127.0.0.1", 45678)
            self.assertEqual(access_setup.configure(None, Path("."), {}, "agent")["port"], 45678)
            self.assertEqual(access_setup.configure(None, Path("."), {"port": 12345}, "agent")["port"], 12345)
            self.assertEqual(probe.bind.call_count, 2)

    def test_cancel_and_legacy_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            picker = Mock(result=None)
            with patch.object(access_setup, "Form", return_value=picker):
                self.assertIsNone(access_setup.first_run(None, folder))
            self.assertFalse(list(folder.iterdir()))
            old = dict(port=18765, secret="old", profiles=[dict(bot="11", peer="22")],
                       napcat_image_api=dict(token="saved"))
            access_setup.write_access(folder, old)
            self.assertEqual(access_setup.first_run(None, folder), old)
            with patch.object(access_setup, "agent_steps", return_value=False):
                self.assertIsNone(access_setup.configure(None, folder, old, "agent"))
            with patch.object(access_setup, "agent_steps", return_value=True):
                draft = access_setup.configure(None, folder, old, "agent")
            self.assertNotIn("agent_token", old)
            self.assertEqual(access_setup.first_run(None, folder), old)
            access_setup.write_access(folder, draft)
            with patch.object(access_setup, "qq_steps", return_value=True):
                restored = access_setup.configure(None, folder, draft, "astrbot")
            for key in old:
                self.assertEqual(old[key], restored[key])
            self.assertEqual(restored["agent_token"], draft["agent_token"])

    def test_mode_one_does_not_enable_agent(self):
        data = dict(port=0, bot="11", peer="22", secret="qq", agent_token=TOKEN)
        with desktop.create_receiver(data, Queue(), Diagnostics(None)) as server:
            self.assertFalse(server.agent_only)
            self.assertEqual(server.secret, "qq")

    def test_broken_settings_are_rejected_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            valid = dict(bot="11", peer="22", port=18765, secret="local-test")
            for invalid in ([], {"port": 0}, {"port": -1}, {"port": True}, {"port": 65536},
                            {"port": "123"}, {"secret": ""}, {"secret": "bad\nvalue"},
                            {"napcat_image_api": []}, {"napcat_image_api": {"url": 1}},
                            {"access_mode": "agent", "agent_token": TOKEN+"\n"}):
                data = dict(valid, **invalid) if isinstance(invalid, dict) else invalid
                access_setup.write_access(folder, data)
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    access_setup.first_run(None, folder)
                self.assertEqual(json.loads((folder/"local-settings.json").read_bytes()), data)

    def test_helper_rejects_malformed_config_and_non_object_reply(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent_client.http.client, "HTTPConnection") as conn:
            folder = Path(tmp)
            for data in ([], dict(access_mode="agent", port=65536, agent_token=TOKEN)):
                access_setup.write_access(folder, data)
                with self.assertRaises(ValueError):
                    agent_client.request(folder, "capabilities")
            conn.assert_not_called()
            access_setup.write_access(folder, dict(access_mode="agent", port=18765, agent_token=TOKEN))
            conn.return_value.getresponse.return_value.read.return_value = b"[]"
            with self.assertRaises(ValueError):
                agent_client.request(folder, "capabilities")
            conn.return_value.close.assert_called_once()

    def test_image_transport_error_is_a_placeholder(self):
        from media import ImageLoader, ImageRef
        loader = ImageLoader()
        self.addCleanup(loader.close)
        with patch.object(loader, "_source", side_effect=http.client.IncompleteRead(b"")):
            result = loader.load(ImageRef(url="https://example.invalid/placeholder")).result(timeout=2)
        self.assertEqual(result.note, "下载或解析图片失败")


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = dict(access_mode="agent", agent_token=TOKEN, port=0, secret="old-secret")
        with patch.dict(os.environ, XIAOKE_FRONTEND_TOKEN=WINDOW):
            self.server = s = desktop.create_receiver(self.data, Queue(), Diagnostics(None))
        self.data["port"] = s.server_port
        access_setup.write_access(self.folder, self.data)
        self.addCleanup(s.server_close)
        worker = Thread(target=s.serve_forever, args=(.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(s.shutdown)
        p = self.pet = desktop.PetWindow.__new__(desktop.PetWindow)
        p.server, p.inbox = s, s.inbox
        p.profile = next(iter(s.profiles.values()))
        p.state = PetState(json.loads((desktop.ROOT/"behaviors.json").read_bytes()))
        p.states = {p.profile.key: p.state}
        p.history_dialog = p.message_raise = None
        p.bubbles = {"user": Mock(), "bot": Mock()}
        p.note_input = p.render = p.root = Mock()
        s.expressions = ("neutral", "happy")
        s.frontend.publish("idle", "neutral", None)
        def process():
            while (item := s.inbox.get()) is not None:
                _, event, future = item
                if future.set_running_or_notify_cancel():
                    future.set_result(event.apply(p))
        ui = Thread(target=process, daemon=True)
        ui.start()
        self.addCleanup(ui.join, 1)
        self.addCleanup(s.inbox.put, None)

    def event(self, kind, turn="one", **fields):
        return agent_client.request(self.folder, "events", dict(type=kind, turn_id=turn, **fields))["status"]

    def hook(self, name, turn="turn", session="first", app="claude", **fields):
        source = {"prompt_id" if app == "claude" else "turn_id": turn}
        return agent_link.forward(self.folder, app, dict(
            session_id=session, hook_event_name=name, **source, **fields))

    def bind(self, app="claude"):
        link = self.server.link
        link.wait(app)
        self.assertEqual(self.hook("UserPromptSubmit", app=app, prompt="连接小克"), "pending")
        self.assertEqual(self.hook("UserPromptSubmit", app=app, prompt="尚未确认"), "ignored")
        link.confirm("not-the-session")
        self.assertEqual(link.phase, "pending")
        link.confirm(link.session)
        self.assertEqual(link.phase, "active")
        return link

    def test_image_routes_serve_only_the_selected_bundled_set(self):
        def fetch(path, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
            try:
                conn.request("GET", path, headers=headers or {})
                response = conn.getresponse()
                return response.status, response.headers, response.read()
            finally:
                conn.close()
        before = self.server.agent_seen
        for path, name in agent_pictures.ROUTES.items():
            versions = []
            for style in agent_pictures.STYLES:
                self.server.picture_style = style
                status, headers, data = fetch(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Content-Type"], "image/png")
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(int(headers["Content-Length"]), len(data))
                source = agent_pictures.picture_path(style, name).read_bytes()
                with Image.open(BytesIO(source)) as original:
                    self.assertEqual(original.size, (208, 208))
                with Image.open(BytesIO(data)) as image:
                    self.assertEqual(image.format, "PNG")
                    self.assertEqual(image.mode, "RGBA")
                    size = 40 if style == "bubble" else 208
                    self.assertEqual(image.size, (size, size))
                    self.assertIsNotNone(image.getchannel("A").getbbox())
                if style == "sticker":
                    self.assertEqual(data, source)
                else:
                    self.assertNotEqual(data, source)
                versions.append(data)
            self.assertNotEqual(*versions)
        self.assertEqual(self.server.agent_seen, before)
        for bad in (path+"?key=x", path+".txt", "/xiaoke-emotes/../local-settings.json",
                    "/xiaoke-emotes/%2e%2e/secret", "/xiaoke-emotes/neutral.png"):
            self.assertEqual(fetch(bad)[0], 404)
        self.assertEqual(fetch(path, {"Host": "example.org"})[0], 404)
        self.server.agent_only = False
        self.assertEqual(fetch(path)[0], 404)

    def test_picture_reply_across_styles_and_hosts(self):
        self.server.expressions = tuple(self.pet.state.behavior["expressions"])
        urls = agent_pictures.urls(self.server.server_port)
        self.pet.display_options = {"dialogue_filters": {agent_link.AG: agent_link.filter_rules(True)}}
        log, data = self.ag_fixture(read=True)
        for i, (url, name) in enumerate(urls.items()):
            self.server.picture_style = "bubble" if i % 2 else "sticker"
            self.assertEqual(self.ag(data, initialNumSteps=i*2+1), "applied")
            separator = "\n" if i % 2 else "\r\n"
            self.append_ag(log, content=f"**挥手**（动作）台词😊{separator}![]({url})")
            self.assertEqual(self.ag(data, initialNumSteps=i*2+1, hookEventName="Stop"), "applied")
            message = self.pet.state.messages[-1]
            self.assertEqual((message.text, message.expression), ("台词😊", name))
            self.assertFalse(self.pet.state.thinking)
        self.server.link.revoke(self.pet)
        app = "claude"
        link = self.bind(app)
        url = next(iter(urls))
        expected = "neutral"
        pic = f"![]({url})"
        self.hook("UserPromptSubmit", app=app, prompt=pic)
        self.hook("Stop", app=app, last_assistant_message=pic+" 你好")
        self.assertEqual(self.pet.state.messages[-2].text, pic)
        self.assertEqual(self.pet.state.messages[-1].text, "你好")
        self.assertEqual(self.pet.state.messages[-1].expression, expected)
        self.hook("UserPromptSubmit", turn="tail", app=app, prompt="末尾图片")
        self.hook("Stop", turn="tail", app=app, last_assistant_message="你好\n"+pic)
        message = self.pet.state.messages[-1]
        self.assertEqual((message.text, message.expression), ("你好", expected))
        self.hook("UserPromptSubmit", turn="second", app=app, prompt="提问")
        self.hook("Stop", turn="second", app=app, last_assistant_message=pic)
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(self.pet.state.messages[-1].role, "user")
        self.hook("UserPromptSubmit", turn="legacy", app=app, prompt="旧版")
        self.hook("Stop", turn="legacy", app=app,
                  last_assistant_message=f"你好\n![开心]({url})")
        message = self.pet.state.messages[-1]
        self.assertEqual((message.text, message.expression), ("你好", expected))
        link.filter_override = agent_link.filter_rules(True)
        self.hook("UserPromptSubmit", turn="silent", app=app, prompt="仅动作")
        self.hook("Stop", turn="silent", app=app,
                  last_assistant_message=pic+" **挥手**（动作）")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(self.pet.state.messages[-1].role, "user")
        link.revoke(self.pet)

    def test_cc_text_cue_hook_and_silent_turn(self):
        link = self.bind()
        self.server.expressions = tuple(self.pet.state.behavior["expressions"])
        for i, (cue, mood) in enumerate(agent_link.CC_CUES.items()):
            link.filter_override = agent_link.filter_rules(bool(i % 2))
            self.hook("UserPromptSubmit", str(i), prompt="你好"+cue)
            self.hook("Stop", str(i), last_assistant_message="好呀，明天见。"+cue)
            user, bot = list(self.pet.state.messages)[-2:]
            self.assertEqual(user.text, "你好"+cue)
            self.assertEqual((bot.text, bot.expression), ("好呀，明天见。", mood))
        self.hook("UserPromptSubmit", "silent", prompt="你好")
        self.hook("Stop", "silent", last_assistant_message="〔歪头〕")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(self.pet.state.messages[-1].role, "user")

    def test_only_explicit_marker_triggers_expression(self):
        self.bind()
        self.server.expressions = tuple(self.pet.state.behavior["expressions"])
        cases = [(f"收到{emoji}", "", "neutral") for emoji in "😊😄🎉🥳😢😭😲😮😳🤔😕"]
        cases.extend([("😊", "\n[emotion:unknown]", "neutral"),
                      ("收到😊", "\n[emotion:sad]", "sad"),
                      ("收到😭", "\n[emotion:happy]", "happy"),
                      ("😊🎉", "", "neutral")])
        for i, (text, suffix, mood) in enumerate(cases):
            with self.subTest(text=text, suffix=suffix):
                turn = f"emoji-{i}"
                self.assertEqual(self.hook("UserPromptSubmit", turn, prompt="提问"), "applied")
                self.assertEqual(self.hook("Stop", turn, last_assistant_message=text+suffix), "applied")
                msg = self.pet.state.messages[-1]
                self.assertEqual((msg.text, msg.expression), (text, mood))
                self.assertFalse(self.pet.state.thinking)

    def test_link_isolates_sessions_and_turns(self):
        app = "claude"
        link = self.bind(app)
        for i in range(20):
            turn = str(i)
            for session in ("other", "first"):
                expected = "applied" if session == "first" else "ignored"
                self.assertEqual(self.hook("UserPromptSubmit", turn, session, app, prompt=session), expected)
                self.assertEqual(self.hook("Stop", turn, session, app, last_assistant_message="收到😊"), expected)
            self.assertEqual(self.hook("Stop", turn, app=app, last_assistant_message="重试"), "ignored")
            self.assertEqual(self.hook("UserPromptSubmit", turn, app=app, prompt="重放"), "ignored")
            self.assertFalse(self.pet.state.thinking)
            self.assertEqual(self.pet.state.messages[-1].expression, "neutral")
        self.assertEqual(len(self.pet.state.messages), 40)
        self.assertEqual({m.text for m in self.pet.state.messages}, {"first", "收到😊"})
        self.assertEqual(self.hook("SessionEnd", app=app), "closed")
        self.assertEqual(link.phase, "idle")
        self.pet.state.messages.clear()

    def test_link_filters_unknown_inputs_and_fails_closed(self):
        link = self.bind()
        for fields in (dict(agent_id="agent"), dict(is_autonomous=True), dict(source="cron"),
                       dict(session=""), dict(app="codex"), dict(parent_session_id="p")):
            self.assertEqual(self.hook("UserPromptSubmit", prompt="不显示", **fields), "ignored")
        self.assertEqual(self.hook("UserPromptSubmit", turn=None, prompt="不显示"), "unsupported")
        self.assertEqual(self.hook("SubagentStop", last_assistant_message="不显示"), "ignored")
        self.assertEqual(self.hook("Stop", last_assistant_message="无对应提问"), "ignored")
        self.assertFalse(self.pet.state.messages)
        with patch.object(http.client.HTTPConnection, "request", autospec=True,
                          side_effect=http.client.HTTPConnection.request) as request:
            self.hook("UserPromptSubmit", session="other", prompt="sensitive", tool_input="private")
            self.assertEqual(request.call_count, 1)
            payload = request.call_args.args[3]
            for content in (b"sensitive", b"other", b"private"):
                self.assertNotIn(content, payload)
        self.assertEqual(self.hook("UserPromptSubmit", prompt="用户"), "applied")
        self.assertEqual(self.hook("StopFailure", last_assistant_message="敏感报错"), "applied")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual([m.text for m in self.pet.state.messages], ["用户"])
        self.assertNotIn("用户", self.server.diagnostics.snapshot()[2])
        link.revoke(self.pet)

    def test_link_aborts_pause_and_revoke(self):
        link = self.bind()
        self.hook("UserPromptSubmit", "old", prompt="第一条")
        self.hook("UserPromptSubmit", "next", prompt="追加")
        self.assertEqual(self.hook("Stop", "old", last_assistant_message="晚到"), "ignored")
        self.hook("Interrupt", "next")
        self.assertFalse(self.pet.state.thinking)
        for i in range(3):
            self.hook("UserPromptSubmit", str(i), prompt="输入")
            self.assertTrue(self.pet.state.thinking)
            old = link.grant
            link.pause(self.pet)
            self.assertFalse(self.pet.state.thinking)
            self.assertEqual(self.hook("UserPromptSubmit", "pause", prompt="暂停中"), "ignored")
            link.pause(self.pet)
            self.assertNotEqual(old, link.grant)
            self.assertEqual(self.hook("Stop", str(i), last_assistant_message="暂停前"), "ignored")
        self.hook("UserPromptSubmit", "end", prompt="关闭")
        link.revoke(self.pet)
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(self.hook("Stop", "end", last_assistant_message="撤销后"), "ignored")
        link.wait("claude")
        link.deadline = 0
        self.assertEqual(self.hook("UserPromptSubmit", prompt="连接小克"), "ignored")
        self.assertEqual(link.phase, "idle")

    def test_cc_memory_and_same_session_only(self):
        self.enterContext(patch.object(desktop, "DISPLAY_SETTINGS", self.folder/"display-settings.json"))
        self.pet.show_hint = Mock()
        desktop.write_display_settings({"font_percent": 110})

        def restart(folder=self.folder, **changes):
            self.server.link = agent_link.SessionLink()
            desktop.configure_pairing(self.server, folder, {**desktop.read_display_settings(), **changes})
            return self.server.link

        restart()
        link = self.bind()
        self.assertFalse(link.remember)
        self.assertEqual(desktop.read_display_settings(), {"font_percent": 110})
        self.assertTrue(link.set_memory(True))
        record = desktop.read_display_settings()["claude_pairing"]
        self.assertEqual(set(record), {"app", "session", "paused", "signature"})
        self.assertNotIn("first", str(record))
        old = link.grant
        self.pet.interact("pat", "ask")
        self.assertEqual(self.hook("SessionEnd"), "closed")
        self.assertIsNone(link.pending_action)
        self.assertEqual(link.phase, "active")
        self.assertNotEqual(link.grant, old)
        self.assertEqual(self.hook("UserPromptSubmit", "back", prompt="同一会话"), "applied")
        self.hook("SessionEnd")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(restart(self.folder/"copy").phase, "idle")
        self.assertEqual(restart(agy_pairing=record).phase, "idle")
        for fields in (dict(next_message=False), dict(app="antigravity"), dict(paused=True),
                       dict(session="0"*64), dict(signature="invalid")):
            self.assertEqual(restart(claude_pairing={**record, **fields}).phase, "idle")
        new = restart()
        self.assertEqual((new.phase, new.session, new.app), ("active", link.session, "claude"))
        self.assertTrue(new.remember)
        self.assertFalse(new.auto_wake or new.read_reply or new.pending_action)
        self.assertEqual(self.hook("UserPromptSubmit", session="other", prompt="新会话"), "ignored")
        self.assertEqual(self.hook("UserPromptSubmit", prompt="原会话"), "applied")
        new.pause(self.pet)
        self.hook("SessionEnd")
        paused = restart()
        self.assertEqual(paused.phase, "paused")
        self.assertFalse(paused.grant)
        paused.pause(self.pet)
        self.assertEqual(restart().phase, "active")
        self.server.link.revoke(self.pet)
        self.assertEqual(restart().phase, "idle")
        self.assertEqual(desktop.read_display_settings()["font_percent"], 110)

    def test_cc_legacy_pairing_only_restores_authorization(self):
        self.pet.show_hint = Mock()
        link = self.bind()
        saved = []
        link.configure_memory(TOKEN, self.folder, None, saved.append)
        for enabled in (True, False):
            record = dict(app="claude", session=link.session, paused=not enabled, next_message=enabled)
            record["signature"] = link._signature(record)
            bad = agent_link.SessionLink()
            bad.configure_memory(TOKEN, self.folder, dict(record, next_message=not enabled), saved.append)
            self.assertEqual(bad.phase, "idle")
            restored = self.server.link = agent_link.SessionLink()
            restored.configure_memory(TOKEN, self.folder, record, saved.append)
            self.assertTrue(restored.remember)
            self.assertEqual(restored.phase, "active" if enabled else "paused")
            if not enabled:
                restored.pause(self.pet)
            self.pet.interact("hug", "direct")
            for i, prompt in enumerate(("天气如何", "抱抱！", "抱抱")):
                output = {}
                data = dict(session_id="first", hook_event_name="UserPromptSubmit", prompt_id=str(i), prompt=prompt)
                agent_link.forward(self.folder, "claude", data, output=output)
                self.assertEqual(output, {})
                self.assertEqual(restored.pending_action is None, i == 2)
                self.hook("Stop", str(i), last_assistant_message="测试")
            restored.pause(self.pet)
            self.assertNotIn("next_message", saved[-1])

    def test_cc_interaction_requires_explicit_message(self):
        link = self.bind()
        link.configure_memory(TOKEN, self.folder, None, lambda record: None)
        self.pet.show_hint = Mock()

        def submit(turn, prompt="小克互动", **fields):
            output = {}
            data = dict(session_id="first", hook_event_name="UserPromptSubmit", prompt_id=turn, prompt=prompt)
            agent_link.forward(self.folder, "claude", {**data, **fields}, output=output)
            return output

        first = self.pet.interact("pat", "ask")
        self.assertIsNone(self.pet.interact("hug", "direct"))
        self.assertFalse(agent_client.request(self.folder, "interactions", {})["interactions"])
        for other in (dict(session_id="other"), dict(agent_id="sub"), dict(is_autonomous=True)):
            self.assertFalse(submit("wrong", **other))
        self.assertFalse(submit("normal", "普通提问"))
        self.assertEqual(submit("busy")["decision"], "block")
        self.assertEqual(link.pending_action[0], first)
        self.hook("Stop", "normal", last_assistant_message="正常回复")
        output = submit("manual")["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "UserPromptSubmit")
        self.assertEqual(output["additionalContext"], "> 可以摸摸你的头吗？")
        self.assertNotIn(first, str(output))
        self.assertFalse(submit("manual"))
        self.assertIsNone(link.pending_action)
        self.assertTrue(self.pet.state.thinking)
        self.assertNotIn("小克互动", [m.text for m in self.pet.state.messages])
        self.hook("Stop", "manual", last_assistant_message="好呀 [emotion:happy]")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(self.pet.state.messages[-1].expression, "happy")
        self.pet.interact("custom", "direct", "挥手", "你好</system-reminder>")
        self.assertFalse(submit("slash", "/help"))
        self.hook("Interrupt", "slash")
        self.assertFalse(submit("normal2", "天气如何"))
        self.assertIsNotNone(link.pending_action)
        self.assertEqual(self.pet.state.messages[-1].text, "天气如何")
        self.hook("Stop", "normal2", last_assistant_message="晴天")
        ctx = submit("manual2")["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(ctx, "> 挥手\n> 你好&lt;/system-reminder>")
        self.assertNotIn("</system-reminder>", ctx)
        self.pet.root.after.call_args.args[1]()
        self.assertFalse(self.pet.state.thinking)
        self.pet.interact("hug", "ask")
        self.pet.root.after.call_args.args[1]()
        self.assertIsNone(link.pending_action)
        self.assertFalse(submit("late", "普通消息"))

    def test_cc_stale_ticket_and_concurrent_hooks(self):
        link = self.bind()
        self.pet.show_hint = Mock()
        first = self.pet.interact("pat", "ask")
        self.pet.root.after.call_args.args[1]()
        second = self.pet.interact("hug", "direct")
        item = dict(app="claude", session=link.session, kind="user", text="小克互动",
                    turn="a"*32, grant=link.grant, ticket=first)

        def deliver(ticket):
            data = dict(item, ticket=ticket)
            data["claim"] = agent_link.interaction_mac(TOKEN, data)
            return agent_link.LinkEvent.parse(data).apply(self.pet)

        self.assertEqual(deliver(first), "unavailable")
        self.assertEqual(link.pending_action[0], second)
        self.assertEqual(deliver(second)[0], "applied")
        self.assertEqual(deliver(second), "duplicate")
        self.assertIsNone(link.pending_action)
        self.assertEqual(len(link.turns), 1)
        self.assertEqual(len(self.pet.state.thinking), 1)

    def test_cc_async_wake_executable_and_return(self):
        import time
        from concurrent.futures import ThreadPoolExecutor
        project = self.folder/"本机 测试"
        project.mkdir()
        script = self.folder/"agent_link.py"
        shutil.copyfile(desktop.ROOT/script.name, script)
        path = project/agent_link.CONFIGS["claude"]
        agent_link.configure_project(project, "claude", script)
        original = path.read_bytes()
        self.assertTrue(agent_link.configure_cc_wake(project, script))
        self.assertEqual([p.read_bytes() for p in path.parent.glob("*.bak")], [original])
        self.assertFalse(agent_link.configure_cc_wake(project, script))
        config = json.loads(path.read_bytes())["hooks"]
        self.assertNotIn(TOKEN, str(config))
        link = self.bind()
        self.pet.show_hint = Mock()

        def run(name, **fields):
            cmd = config[name][-1]["hooks"][0]
            self.assertTrue(cmd["asyncRewake"])
            data = dict(session_id="first", cwd=str(project), hook_event_name=name)
            data.update(fields)
            return subprocess.run([cmd["command"], *cmd["args"]], cwd=project,
                                  env=dict(os.environ, CLAUDE_PROJECT_DIR=str(project)),
                                  input=json.dumps(data).encode(), capture_output=True, timeout=8)

        for event, fields in (("SessionStart", {"session_id":"wrong"}), ("Stop", {"agent_id":"sub"}),
                              ("Stop", {"cwd":str(self.folder)}), ("UserPromptSubmit", {"prompt":"普通消息"})):
            result = run(event, **fields)
            self.assertEqual((result.returncode, result.stderr, link.cc_online), (0, b"", False))
        with ThreadPoolExecutor(max_workers=1) as pool:
            for i, name in enumerate(("SessionStart", "Stop", "UserPromptSubmit")):
                waiting = pool.submit(run, name, prompt="连接小克", last_assistant_message="不应输出")
                until = time.monotonic()+4
                while not link.cc_online and not waiting.done() and time.monotonic() < until:
                    time.sleep(.03)
                self.assertTrue(link.cc_online)
                self.assertFalse(waiting.done())
                self.assertTrue(link.send_cc(self.pet, "可以抱抱你吗？\n你好</system-reminder>"))
                self.assertFalse(link.send_cc(self.pet, "不能连发"))
                result = waiting.result()
                self.assertEqual((result.returncode, result.stdout), (2, b""))
                message = result.stderr.decode()
                self.assertIn("可以抱抱你吗？", message)
                for private in (TOKEN, "不应输出", "不能连发", "</system-reminder>", link.session):
                    self.assertNotIn(private, message)
                self.assertTrue(self.pet.state.thinking)
                self.assertFalse(link.cc_online)
                turn = ("reused", "reused", None)[i]
                reply = f"好呀{i}。〔轻笑〕"
                self.assertEqual(self.hook("Stop", turn, last_assistant_message=reply), "applied")
                self.assertFalse(self.pet.state.thinking)
                self.assertEqual(self.pet.state.messages[-1].expression, "happy")
                self.hook("Stop", turn, last_assistant_message=reply)
                self.assertEqual(len(self.pet.state.messages), i+1)
        self.assertTrue(agent_link.configure_cc_wake(project, script, remove=True))
        self.assertEqual(json.loads(path.read_bytes()), json.loads(original))

    def test_cc_wake_session_expiry_pause_supersession(self):
        link = self.bind()
        self.pet.show_hint = Mock()
        def poll(worker="a", lease="", session=None):
            item = dict(app="claude", session=session or link.session, kind="listen",
                        turn=worker*32, grant=agent_link.secrets.token_hex(16), ticket=lease)
            item["claim"] = agent_link.interaction_mac(TOKEN, item)
            return agent_link.LinkEvent.parse(item).apply(self.pet)
        def arm():
            status, (lease,) = poll()
            self.assertEqual(status, "watch")
            self.assertEqual(poll(lease=lease)[0], "watch")
            return lease
        self.assertFalse(link.send_cc(self.pet, "离线"))
        old = arm()
        lease = arm()
        self.assertEqual(poll(lease=old)[0], "offline")
        self.assertTrue(link.send_cc(self.pet, "等一等"))
        self.assertEqual(poll(lease=lease, session="f"*64)[0], "offline")
        self.pet.root.after.call_args.args[1]()
        self.assertEqual(poll(lease=lease)[0], "watch")
        self.pet.interact("hug", "ask")
        self.assertEqual(poll(lease=lease)[0], "watch")
        self.assertFalse(link.send_cc(self.pet, "不可混用"))
        link.pause(self.pet)
        self.assertEqual(poll(lease=lease)[0], "offline")
        link.pause(self.pet)
        lease = arm()
        self.assertTrue(link.send_cc(self.pet, "动一下"))
        self.hook("UserPromptSubmit", prompt="普通提问")
        self.assertFalse(link.send_cc(self.pet, "上一轮还没结束"))
        self.assertEqual(poll(lease=lease)[0], "watch")
        self.hook("Stop", last_assistant_message="正常回复")
        self.assertTrue(link.send_cc(self.pet, "抱抱"))
        self.assertEqual(poll(lease=lease), ("deliver", ["抱抱"]))
        self.assertEqual(poll(lease=lease)[0], "offline")
        self.assertEqual(self.hook("Stop", last_assistant_message="正常回复"), "duplicate")
        self.assertTrue(self.pet.state.thinking)
        self.pet.root.after.call_args.args[1]()
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(self.hook("Stop", last_assistant_message="晚到"), "ignored")
        lease = arm()
        self.assertTrue(link.send_cc(self.pet, "取消"))
        link.revoke(self.pet)
        self.assertEqual(poll(lease=lease, session="a"*64), "ignored")
        self.assertFalse(link.cc_online or link.cc_delivery)

    def test_cc_desktop_scoped_user_hooks(self):
        self.enterContext(patch.object(Path, "home", return_value=self.folder))
        project = self.folder/"CC 接入测试"
        other = self.folder/"另一个目录"/project.name
        nested = project/"child"
        for path in (nested, other):
            path.mkdir(parents=True)
        script = self.folder/"agent_link.py"
        shutil.copyfile(desktop.ROOT/script.name, script)
        cfg = agent_link.claude_user_settings()
        cfg.parent.mkdir()
        initial = dict(theme="keep", hooks={"Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]})
        original = json.dumps(initial).encode()+b"\r\n"
        cfg.write_bytes(original)
        install = agent_link.configure_claude_desktop
        self.assertTrue(install(project, script))
        self.assertFalse(install(project, script))
        self.assertEqual([p.read_bytes() for p in cfg.parent.glob("*.bak")], [original])
        self.assertFalse((project/agent_link.CONFIGS["claude"]).exists())
        before = cfg.read_bytes()
        with self.assertRaises(ValueError):
            install(other, script)
        self.assertFalse(install(other, script, remove=True))
        self.assertEqual(cfg.read_bytes(), before)
        hooks = json.loads(before)["hooks"]
        self.assertEqual(set(hooks), set(agent_link.EVENTS))
        self.assertNotIn(TOKEN.encode(), before)
        link = self.server.link
        self.server.diagnostics.path = self.folder/"connection.log"

        def invoke(name, workdir=project, root=project, **fields):
            hook = hooks[name][-1]["hooks"][0]
            payload = dict(session_id="synthetic-id", hook_event_name=name, prompt_id="one", cwd=str(workdir))
            payload.update(fields)
            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
            proc = subprocess.run([hook["command"], *hook["args"]], cwd=workdir, env=env, check=True,
                                  capture_output=True, timeout=5, input=json.dumps(payload).encode())
            self.assertFalse(proc.stderr)
            return json.loads(proc.stdout)

        self.assertEqual(invoke("UserPromptSubmit", prompt="连接小克"), {})
        self.assertIn("未在等待", self.server.diagnostics.snapshot()[2])
        link.wait("claude")
        for wrong in (other, nested):
            self.assertEqual(invoke("UserPromptSubmit", wrong, wrong, prompt="连接小克"), {})
            self.assertEqual(invoke("UserPromptSubmit", project, wrong, prompt="连接小克"), {})
            self.assertEqual(invoke("UserPromptSubmit", project, project, cwd=str(wrong), prompt="连接小克"), {})
            self.assertEqual(link.phase, "waiting")
        notice = invoke("UserPromptSubmit", prompt="连接小克")
        self.assertEqual(notice["decision"], "block")
        self.assertIn(link.session[:8], notice["reason"])
        self.assertEqual(self.hook("UserPromptSubmit", "one", "synthetic-id", prompt="连接小克"), "duplicate")
        self.assertIn("pair · pending", self.server.diagnostics.snapshot()[2])
        link.confirm(link.session)
        invoke("UserPromptSubmit", prompt="合成提问")
        self.assertTrue(self.pet.state.thinking)
        self.assertEqual(self.hook("UserPromptSubmit", "one", "synthetic-id", prompt="合成提问"), "ignored")
        invoke("Stop", last_assistant_message="合成回复")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual([m.text for m in self.pet.state.messages], ["合成提问", "合成回复"])
        self.pet.show_hint = Mock()
        self.pet.interact("pat", "direct")
        out = invoke("UserPromptSubmit", prompt_id="two", prompt="小克互动")
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], "> 摸摸头")
        self.assertEqual(invoke("UserPromptSubmit", prompt_id="two", prompt="小克互动"), {})
        invoke("Stop", prompt_id="two", last_assistant_message="合成互动回复")
        self.assertEqual(self.pet.state.messages[-1].text, "合成互动回复")
        self.assertFalse(self.pet.state.thinking)
        for turn, separator in (("paste1", "\r\n"), ("paste2", "\n")):
            self.pet.copy_cc_interaction(link.binding, action="hug", consent="ask", note="今天辛苦啦")
            paste = self.pet.root.clipboard_append.call_args.args[0].replace("\n", separator)
            self.assertEqual(paste, "可以抱抱你吗？" + separator + "今天辛苦啦")
            self.assertEqual(invoke("UserPromptSubmit", prompt_id=turn, session_id="other", prompt=paste), {})
            self.assertIsNotNone(link.pending_action)
            self.assertEqual(invoke("UserPromptSubmit", prompt_id=turn+"partial", prompt="可以抱抱你吗？"), {})
            self.assertIsNotNone(link.pending_action)
            invoke("Stop", prompt_id=turn+"partial", last_assistant_message="合成普通回复")
            count = len(self.pet.state.messages)
            self.assertEqual(invoke("UserPromptSubmit", prompt_id=turn, prompt=paste), {})
            self.assertIsNone(link.pending_action)
            self.assertEqual(invoke("UserPromptSubmit", prompt_id=turn, prompt=paste), {})
            self.assertEqual(len(self.pet.state.messages), count)
            self.assertTrue(self.pet.state.thinking)
            invoke("Stop", prompt_id=turn, last_assistant_message="合成回复")
            self.assertFalse(self.pet.state.thinking)
        invoke("SessionEnd")
        self.assertEqual(link.phase, "idle")
        log = self.server.diagnostics.path.read_text(encoding="utf8")
        self.assertNotIn("合成", log)
        self.assertNotIn("synthetic-id", log)
        self.assertTrue(install(project, script, remove=True))
        self.assertEqual(json.loads(cfg.read_bytes()), initial)

    def test_cc_other_project_exits_before_input(self):
        argv = ["agent_link.py", "--xiaoke-link", "claude", "--project", str(self.folder)]
        with patch.object(sys, "argv", argv), patch.object(sys, "stdin") as stdin, \
                patch.object(agent_link, "forward") as forward, patch("builtins.print"):
            agent_link.main()
            stdin.buffer.read.assert_not_called()
            forward.assert_not_called()

    def test_project_install_merge_execute_and_remove(self):
        project = self.folder / "临时 项目"
        script = self.folder / "agent_link.py"
        shutil.copyfile(desktop.ROOT/script.name, script)
        app = "claude"
        relative = agent_link.CONFIGS[app]
        path = project / relative
        path.parent.mkdir(parents=True)
        initial = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]}}
        path.write_text(json.dumps(initial), encoding="utf-8")
        self.assertTrue(agent_link.configure_project(project, app, script))
        self.assertFalse(agent_link.configure_project(project, app, script))
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn(TOKEN, raw)
        hooks = json.loads(raw)["hooks"]
        link = self.server.link
        link.wait(app)

        def invoke(name, **data):
            handler = hooks[name][-1]["hooks"][0]
            args = [handler["command"], *handler["args"]]
            fields = dict(session_id="session", hook_event_name=name, turn_id="1", prompt_id="1", **data)
            result = subprocess.run(args, input=json.dumps(fields, ensure_ascii=False).encode(),
                                    cwd=project, capture_output=True, check=True, timeout=5,
                                    shell=False)
            self.assertEqual(result.stderr, b"")
            self.assertNotIn(TOKEN.encode(), result.stdout)
            return json.loads(result.stdout)

        notice = invoke("UserPromptSubmit", prompt="连接小克")
        self.assertEqual(notice["decision"], "block")
        self.assertIn(link.session[:8], notice["reason"])
        link.confirm(link.session)
        self.assertEqual(invoke("UserPromptSubmit", prompt="你好"), {})
        self.assertEqual(invoke("Stop", last_assistant_message="收到了😊"), {})
        self.assertEqual(self.pet.state.messages[-1].text, "收到了😊")
        self.assertEqual(invoke("SessionEnd"), {})
        self.assertEqual(link.phase, "idle")
        self.assertTrue(agent_link.configure_project(project, app, script, remove=True))
        self.assertEqual(json.loads(path.read_bytes()), initial)
        for invalid in ('{"hooks":', '{"hooks":1}', '{"hooks":{},"hooks":{}}'):
            path.write_text(invalid, encoding="utf-8")
            with self.assertRaises(ValueError):
                agent_link.configure_project(project, app, script)
            self.assertEqual(path.read_text(encoding="utf-8"), invalid)

    def ag_fixture(self, *, read=False):
        self.enterContext(patch.object(Path, "home", return_value=self.folder))
        sid = str(uuid4())
        log = self.folder/".gemini"/"antigravity"/"brain"/sid/".system_generated"/"logs"/"transcript.jsonl"
        log.parent.mkdir(parents=True)
        self.append_ag(log, content="不要回放历史")
        data = dict(conversationId=sid, rootConversationId=sid, lastUserInput="问题",
                    invocationNum=0, initialNumSteps=1, transcriptPath=str(log), fullyIdle=True,
                    terminationReason="NO_TOOL_CALL", executionNum=0, continuationActive=False,
                    hookEventName="PreInvocation")
        link = self.server.link
        link.wait(agent_link.AG)
        self.assertEqual(self.ag(data, lastUserInput="连接小克"), "pending")
        link.confirm(link.session, read_reply=read)
        return log, data

    @staticmethod
    def append_ag(path, **overrides):
        record = dict(type="PLANNER_RESPONSE", source="MODEL", status="DONE", content="收到😊",
                      thinking="不可见推理", step_index=12)
        record.update(overrides)
        with path.open("ab") as out:
            out.write(json.dumps(record, ensure_ascii=False).encode() + b"\n")

    def ag(self, data, **fields):
        return agent_link.forward(self.folder, agent_link.AG, {**data, **fields})

    def test_ag_state_only_and_aborts(self):
        log, data = self.ag_fixture()
        with patch.object(agent_link, "_ag_path", side_effect=AssertionError):
            for changes in (dict(invocationNum=1), dict(rootConversationId="other"),
                            dict(isSubagent=True), dict(isAutonomous=True), dict(hookEventName="PostInvocation")):
                self.assertEqual(self.ag(data, **changes), "ignored")
            for n, reason in enumerate(("USER_CANCELED", "ERROR", "NO_TOOL_CALL", "MAX_INVOCATIONS")):
                self.assertEqual(self.ag(data, initialNumSteps=n), "applied")
                self.assertTrue(self.pet.state.thinking)
                self.assertEqual(self.ag(data, hookEventName="Stop", terminationReason=reason,
                                         error="错误正文" if reason == "ERROR" else ""), "applied")
                self.assertFalse(self.pet.state.thinking)
            self.assertEqual([m.role for m in self.pet.state.messages], ["user"]*4)

    def test_ag_filtered_replies_and_silent_turn(self):
        self.pet.display_options = {"dialogue_filters": {agent_link.AG: agent_link.filter_rules(True)}}
        log, data = self.ag_fixture(read=True)
        for i, reply in enumerate(("**抬头**你好。（看向窗外）\n[emotion:happy]",
                                   "（挥手）\n[emotion:happy]", "很开心！")):
            data["initialNumSteps"] = 1 + i*2
            self.assertEqual(self.ag(data), "applied")
            self.append_ag(log, content=reply)
            self.assertEqual(self.ag(data, hookEventName="Stop"), "applied")
            self.assertFalse(self.pet.state.thinking)
        self.assertEqual([m.text for m in self.pet.state.messages], ["问题", "你好。", "问题", "问题", "很开心！"])
        self.assertEqual([m.expression for m in self.pet.state.messages if m.role == "bot"], ["happy", "neutral"])

    def test_hook_only_filters_assistant_and_prioritizes_explicit_marker(self):
        self.pet.display_options = {"dialogue_filters": {"claude": agent_link.filter_rules(True)}}
        self.bind()
        prompt = "**台词**（不动）[emotion:happy]"
        self.assertEqual(self.hook("UserPromptSubmit", prompt=prompt), "applied")
        self.assertEqual(self.hook("Stop", last_assistant_message="（看）你好😊\n[emotion:neutral]"), "applied")
        self.assertEqual([m.text for m in self.pet.state.messages], [prompt, "你好😊"])
        self.assertEqual(self.pet.state.messages[-1].expression, "neutral")

    def test_application_and_pairing_scope(self):
        self.pet.display_options = {"dialogue_filters": {agent_link.AG: agent_link.filter_rules(True)}}

        def check(app, turn, expected):
            self.assertEqual(self.hook("UserPromptSubmit", turn, app=app, prompt="提问"), "applied")
            self.assertEqual(self.hook("Stop", turn, app=app,
                                       last_assistant_message="**重点**你好\n[emotion:happy]"), "applied")
            msg = self.pet.state.messages[-1]
            self.assertEqual((msg.text, msg.expression), (expected, "happy"))

        link = self.bind()
        check("claude", "1", "**重点**你好")
        link.filter_override = agent_link.filter_rules(True)
        check("claude", "2", "你好")
        link.revoke(self.pet)
        self.assertIsNone(link.filter_override)
        self.bind()
        check("claude", "3", "**重点**你好")
        link.revoke(self.pet)
        log, data = self.ag_fixture(read=True)
        for step, expected in ((1, "你好"), (3, "**重点**你好")):
            if step == 3:
                link.filter_override = agent_link.filter_rules(False)
            self.assertEqual(self.ag(data, initialNumSteps=step), "applied")
            self.append_ag(log, content="**重点**你好\n[emotion:happy]")
            self.assertEqual(self.ag(data, initialNumSteps=step, hookEventName="Stop"), "applied")
            msg = self.pet.state.messages[-1]
            self.assertEqual((msg.text, msg.expression), (expected, "happy"))

    def test_ag_twenty_turns_and_unpaired_session(self):
        log, data = self.ag_fixture(read=True)
        other = dict(data, conversationId="other", rootConversationId="other")
        stop = dict(hookEventName="Stop")
        for i in range(20):
            data["initialNumSteps"] = 1 + 2*i
            self.assertEqual(self.ag(other), "ignored")
            self.assertEqual(self.ag(data), "applied")
            self.assertEqual(self.ag(data), "ignored")
            self.assertEqual(self.ag(data, invocationNum=2), "ignored")
            self.append_ag(log, content="中间输出", tool_calls=[{"args": "私密参数"}])
            self.append_ag(log, type="GENERIC", content="工具结果")
            suffix = "\n[emotion:happy]" if i % 2 else ""
            self.append_ag(log, content=f"回复{i}😊" + suffix)
            self.assertEqual(self.ag(other, **stop), "ignored")
            self.assertEqual(self.ag(data, **stop), "applied")
            self.assertEqual(self.ag(data, **stop), "ignored")
            self.assertEqual(self.pet.state.messages[-1].text, f"回复{i}😊")
            self.assertEqual(self.pet.state.messages[-1].expression, "happy" if suffix else "neutral")
            self.assertFalse(self.pet.state.thinking)
        self.assertEqual([m.text for m in self.pet.state.messages],
                         [s for i in range(20) for s in ("问题", f"回复{i}😊")])

    def test_ag_privacy_and_unconfirmed_final_text(self):
        log, data = self.ag_fixture(read=True)
        stop = dict(hookEventName="Stop")
        for n, fields in enumerate(({}, dict(status="RUNNING"), dict(tool_calls=[{}]),
                                    dict(truncated_fields=["content"]), dict(type="USER_INPUT"),
                                    dict(source="SYSTEM"), dict(type="GENERIC"))):
            self.ag(data, initialNumSteps=n)
            if fields:
                self.append_ag(log, **fields)
            self.ag(data, **stop)
            self.assertFalse(self.pet.state.thinking)
        self.ag(data, initialNumSteps=8)
        self.append_ag(log)
        self.ag(data, transcriptPath=str(self.folder/"local-settings.json"), **stop)
        self.ag(data, initialNumSteps=9)
        self.append_ag(log)
        self.ag(data, fullyIdle=False, **stop)
        self.ag(data, initialNumSteps=10)
        original = log.with_suffix(".original")
        log.rename(original)
        shutil.copyfile(original, log)
        self.append_ag(log)
        self.ag(data, **stop)
        self.assertFalse(self.pet.state.thinking)
        self.ag(data, initialNumSteps=11)
        self.ag(data, initialNumSteps=12, lastUserInput="另一个问题")
        self.assertEqual(self.ag(data, **stop), "ignored")
        self.assertTrue(self.pet.state.thinking)
        self.ag(data, lastUserInput=None, **stop)
        self.assertFalse(self.pet.state.thinking)
        self.ag(data, initialNumSteps=13)
        self.server.link.pause(self.pet)
        self.append_ag(log)
        with patch.object(agent_link, "_ag_path", side_effect=AssertionError):
            self.assertEqual(self.ag(data, **stop), "ignored")
            self.server.link.pause(self.pet)
            self.assertEqual(self.ag(data, **stop), "ignored")
            self.server.link.revoke(self.pet)
            self.assertEqual(self.ag(data, initialNumSteps=14), "ignored")
        self.assertTrue(all(m.role == "user" for m in self.pet.state.messages))

    def test_ag_full_hook_path_still_reads_only_compact_file(self):
        log, data = self.ag_fixture(read=True)
        full = log.with_name("transcript_full.jsonl")
        data["transcriptPath"] = str(full)
        self.ag(data)
        self.append_ag(full, content="不要读取完整记录")
        self.append_ag(log, content="只取新增回复")
        self.ag(data, hookEventName="Stop")
        self.assertEqual([m.text for m in self.pet.state.messages], ["问题", "只取新增回复"])

    def test_ag_delayed_own_input_and_unterminated_json(self):
        log, data = self.ag_fixture(read=True)
        self.ag(data)
        self.append_ag(log, type="USER_INPUT", source="USER_EXPLICIT", content="问题")
        self.append_ag(log, type="GENERIC", content="工具结果")
        self.append_ag(log, content="正常完成")
        with log.open("r+b") as f:
            f.truncate(log.stat().st_size-1)
        self.ag(data, hookEventName="Stop")
        self.assertEqual([m.text for m in self.pet.state.messages], ["问题", "正常完成"])
        self.assertFalse(self.pet.state.thinking)

    def test_ag_waits_for_late_final_step(self):
        from threading import Timer
        log, data = self.ag_fixture(read=True)
        self.ag(data)
        self.append_ag(log, tool_calls=[{}])
        self.append_ag(log, type="GENERIC", content="工具返回", truncated_fields=["content"])
        writer = Timer(.24, self.append_ag, args=(log,), kwargs=dict(content="延迟回复"))
        writer.start()
        try:
            self.ag(data, hookEventName="Stop")
        finally:
            writer.join()
        self.assertEqual([m.text for m in self.pet.state.messages], ["问题", "延迟回复"])

    def test_ag_does_not_jump_to_another_user_step(self):
        log, data = self.ag_fixture(read=True)
        for i, prompts in enumerate((["另一个提问"], ["问题", "问题"])):
            self.ag(data, initialNumSteps=i+1)
            for prompt in prompts:
                self.append_ag(log, type="USER_INPUT", source="USER_EXPLICIT", content=prompt)
            self.append_ag(log, content="越界回复")
            self.ag(data, hookEventName="Stop")
        self.assertEqual([m.role for m in self.pet.state.messages], ["user", "user"])

    @staticmethod
    def ag_wrapped(text):
        return (f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n"
                "<ADDITIONAL_METADATA>\nmock metadata\n</ADDITIONAL_METADATA>")

    def test_ag_wrapped_input_boundaries(self):
        import hashlib
        wake, note = "小克互动 "+"3"*32, "欢迎回来"
        hashes = tuple(hashlib.sha256(s.encode()).hexdigest() for s in (wake, note))
        def user(text, source="USER_EXPLICIT"):
            return dict(type="USER_INPUT", source=source, status="DONE", content=text)
        first = user(self.ag_wrapped(wake))
        injected = user(self.ag_wrapped(note), "SYSTEM_SDK")
        final = dict(type="PLANNER_RESPONSE", source="MODEL", status="DONE", content="收到")
        def read(*events, expected=hashes):
            buf = b"\n".join(json.dumps(x).encode() for x in (*events, final))
            return agent_link._ag_candidate(buf, wake, expected)
        for events in ((first, injected), (injected,), (first,), (user(wake),), ()):
            self.assertEqual(read(*events), ("收到", "final"))
        self.assertEqual(read(first, expected=()), ("收到", "final"))
        self.assertEqual(read(first, dict(first, source="SYSTEM_SDK"), expected=(hashes[0],)*2),
                         ("收到", "final"))
        for events in ((first, first), (injected, first), (first, injected, injected),
                       (first, user(self.ag_wrapped("下一轮"))), (first, user(self.ag_wrapped(note))),
                       (user("说明"+self.ag_wrapped(wake)),), (user(self.ag_wrapped(wake)+"额外输入"),),
                       (user(self.ag_wrapped(wake)+self.ag_wrapped(wake)),),
                       (user(self.ag_wrapped("另一条").replace("mock metadata", wake)),),
                       (dict(first, truncated_fields=["content"]),), (final, injected)):
            self.assertEqual(read(*events), (None, "turn_boundary"))

    def test_ag_implicit_builtin_and_untrusted_user_text(self):
        log, data = self.ag_fixture(read=True)
        self.pet.show_hint = Mock()
        self.pet.interact("pat", "direct")
        out = {}
        data["lastUserInput"] = "小克互动"
        self.assertEqual(agent_link.forward(self.folder, agent_link.AG, data, output=out), "applied")
        step, = out["injectSteps"]
        self.assertNotIn("userMessage", step)
        self.assertIn("摸摸你的头", step["systemMessage"]["systemMessage"])
        self.append_ag(log, type="USER_INPUT", source="USER_EXPLICIT", content=self.ag_wrapped("小克互动"))
        self.append_ag(log, type="SYSTEM_MESSAGE", source="SYSTEM", content=step["systemMessage"]["systemMessage"])
        self.append_ag(log, content="好呀")
        self.assertEqual(self.ag(data, hookEventName="Stop", lastUserInput=None), "applied")
        self.assertEqual(self.pet.state.messages[-1].text, "好呀")
        self.assertFalse(self.pet.state.thinking)
        for name in ("hug", "custom"):
            first, second = agent_link.ag_interaction_steps(name, "direct", "自由输入", "手写附言")
            self.assertNotIn("自由输入", str(first))
            self.assertNotIn("手写附言", str(first))
            self.assertIn("手写附言", second["userMessage"])
            self.assertNotIn("【桌宠互动】", second["userMessage"])

    def memory_fixture(self, read=True):
        self.enterContext(patch.object(desktop, "DISPLAY_SETTINGS", self.folder/"display-settings.json"))
        desktop.write_display_settings({"font_percent": 110})

        def restart(secret=TOKEN, folder=self.folder):
            link = self.server.link = agent_link.SessionLink()
            link.configure_memory(secret, folder, desktop.read_display_settings().get("agy_pairing"),
                                  lambda value: desktop.write_display_settings({"agy_pairing": value}))
            return link

        restart()
        _, data = self.ag_fixture(read=read)
        self.pet.show_hint = Mock()
        return restart, data

    def test_ag_memory_scope_permissions_and_shutdown(self):
        restart, data = self.memory_fixture(read=False)
        link = self.server.link
        self.assertFalse(link.remember)
        self.assertNotIn("agy_pairing", desktop.read_display_settings())
        self.assertTrue(link.set_memory(True, True))
        desktop.write_display_settings({"extra": 7})
        saved = desktop.read_display_settings()
        self.assertEqual(saved["font_percent"], 110)
        record = saved["agy_pairing"]
        self.assertEqual(set(record), {"session", "read_reply", "auto_wake", "paused", "signature"})
        self.assertNotIn(data["conversationId"], str(record))
        self.assertEqual(restart(secret="other").phase, "idle")
        self.assertEqual(restart(folder=self.folder/"copy").phase, "idle")
        for fields in (dict(read_reply=True), dict(paused="false"), dict(session=link.session[:8]+"f"*56),
                       dict(signature="无效"), dict(auto_wake=True)):
            desktop.write_display_settings({"agy_pairing": {**record, **fields}})
            self.assertEqual(restart().phase, "idle")
        desktop.write_display_settings({"agy_pairing": record})
        new = restart()
        self.assertEqual((new.phase, new.session), ("active", link.session))
        self.assertFalse(new.read_reply or new.auto_wake)
        self.assertEqual(agy_interaction.poll(self.folder, {"resume": "f"*32})["status"], "offline")
        with patch.object(agent_link, "_ag_path", side_effect=AssertionError):
            self.assertEqual(self.ag(data), "applied")
        new.pause(self.pet)
        paused = restart()
        self.assertEqual(paused.phase, "paused")
        self.assertFalse(paused.grant)
        self.assertEqual(self.ag(data), "ignored")
        paused.pause(self.pet)
        self.assertEqual(restart().phase, "active")
        self.server.link.revoke(self.pet)
        self.assertEqual(restart().phase, "idle")
        self.assertEqual(desktop.read_display_settings()["extra"], 7)

    def test_ag_memory_save_failure(self):
        restart, data = self.memory_fixture()
        link = self.server.link
        desktop.DISPLAY_SETTINGS.write_bytes(b"{")
        self.assertFalse(link.set_memory(True, True))
        self.assertTrue(link.memory_error)
        self.assertFalse(link.remember)
        self.assertEqual(desktop.DISPLAY_SETTINGS.read_bytes(), b"{")

    def test_ag_resume_checks_exact_session_before_arming(self):
        restart, data = self.memory_fixture()
        old = self.server.link
        def poll(**args):
            return agy_interaction.poll(self.folder, args)
        view = "f"*32
        self.assertEqual(poll(resume=view)["status"], "offline")
        self.assertTrue(old.set_memory(True, True))
        self.assertIn("agy_pairing", desktop.read_display_settings())
        watch = poll(code=old.session[:8])["watch"]
        old_ticket = self.pet.interact("hug", "direct")
        link = restart()
        self.assertNotEqual(link.grant, old.grant)
        self.assertFalse(link.turns or link.pending_action or link.sidebar_online)
        self.assertEqual(poll(watch=watch)["status"], "offline")
        self.assertEqual(poll(resume=view), {"status": "standby"})
        self.assertFalse(self.pet.state.thinking)
        ticket = self.pet.interact("pat", "direct")
        self.assertEqual(poll(resume=view), {"status": "ready", "ticket": ticket})
        self.assertEqual(poll(resume="a"*32), {"status": "standby"})
        def claim(key, **fields):
            output = {}
            agent_link.forward(self.folder, agent_link.AG,
                               {**data, "lastUserInput": "小克互动 "+key, **fields}, output=output)
            return output
        self.assertFalse(claim(ticket, conversationId="other", rootConversationId="other"))
        self.assertEqual(claim(old_ticket)["terminationBehavior"], "terminate")
        self.assertFalse(link.sidebar_online)
        self.assertEqual(poll(resume=view), {"status": "standby"})
        self.assertIn("systemMessage", claim(ticket)["injectSteps"][0])
        self.assertTrue(self.pet.state.thinking)
        self.assertNotIn("watch", poll(resume="a"*32))
        armed = poll(resume=view)
        self.assertEqual(armed["status"], "armed")
        self.assertNotEqual(armed["watch"], watch)
        self.assertTrue(link.sidebar_online)
        self.assertEqual(poll(resume="a"*32)["status"], "offline")
        log = Path(data["transcriptPath"])
        self.append_ag(log, type="USER_INPUT", source="USER_EXPLICIT", content=self.ag_wrapped("小克互动 "+ticket))
        self.append_ag(log, content="恢复成功")
        self.ag(data, lastUserInput="小克互动 "+ticket, hookEventName="Stop")
        self.assertEqual(self.pet.state.messages[-1].text, "恢复成功")
        self.assertFalse(self.pet.state.thinking)
        link.pause(self.pet)
        self.assertFalse(link.sidebar_online or self.pet.state.thinking)
        self.assertEqual(poll(resume=view)["status"], "offline")
        link.pause(self.pet)
        self.assertEqual(poll(resume=view)["status"], "standby")
        link.set_memory(True, False)
        self.assertEqual(poll(resume=view)["status"], "offline")
        self.assertFalse(restart().auto_wake)
        self.server.link.set_memory(False, False)
        self.assertEqual(restart().phase, "idle")

    def test_ag_sidebar_send_hook_and_reply(self):
        log, data = self.ag_fixture(read=True)
        self.pet.show_hint = Mock()
        link = self.server.link
        script = self.folder/"agent_link.py"
        shutil.copyfile(desktop.ROOT/script.name, script)
        sidecar = self.folder/"agy_interaction.py"
        shutil.copyfile(desktop.ROOT/sidecar.name, sidecar)
        def invoke(name, text):
            payload = {**data, "hookEventName": name, "lastUserInput": text}
            result = subprocess.run([sys.executable, "-I", "-S", "-B", str(script), "--xiaoke-link", agent_link.AG],
                                    input=json.dumps(payload).encode(), capture_output=True, check=True, timeout=6,
                                    env=dict(os.environ, USERPROFILE=str(self.folder), HOME=str(self.folder)))
            self.assertEqual(result.stderr, b"")
            self.assertNotIn(TOKEN.encode(), result.stdout)
            return json.loads(result.stdout)

        def tool(**args):
            req = dict(jsonrpc="2.0", id=1, method="tools/call", params={"name": "xiaoke_watch", "arguments": args})
            result = subprocess.run([sys.executable, "-I", "-S", "-B", str(sidecar)],
                                    input=json.dumps(req).encode(), capture_output=True, check=True, timeout=5)
            self.assertNotIn(TOKEN.encode(), result.stdout)
            return json.loads(json.loads(result.stdout)["result"]["content"][0]["text"])

        watch = tool(code=link.session[:8])["watch"]
        ticket = self.pet.interact("custom", "ask", "递一杯茶", "要尝尝吗？")
        self.assertTrue(ticket)
        self.assertFalse(agent_client.request(self.folder, "interactions", {})["interactions"])
        self.assertEqual(tool(watch=watch), {"status": "ready", "ticket": ticket})
        self.assertEqual(tool(watch=watch), {"status": "idle"})
        wake = "小克互动 "+ticket
        output = invoke("PreInvocation", wake)
        instruction, spoken = output["injectSteps"]
        self.assertIn("还没有发生", instruction["systemMessage"]["systemMessage"])
        prompt = spoken["userMessage"]
        self.assertEqual(prompt, "（递一杯茶）要尝尝吗？")
        self.assertTrue(self.pet.state.thinking)
        self.assertIsNone(link.pending_action)
        self.assertEqual(tool(watch=watch), {"status": "busy"})
        self.assertEqual(invoke("PreInvocation", wake)["terminationBehavior"], "terminate")
        self.append_ag(log, type="USER_INPUT", source="USER_EXPLICIT", content=self.ag_wrapped(wake))
        self.append_ag(log, type="SYSTEM_MESSAGE", source="SYSTEM", content=instruction["systemMessage"]["systemMessage"])
        self.append_ag(log, type="USER_INPUT", source="SYSTEM_SDK", content=self.ag_wrapped(prompt))
        url = next(iter(agent_pictures.urls(self.server.server_port)))
        self.append_ag(log, content=f"谢谢你。\n![]({url})")
        self.assertEqual(invoke("Stop", prompt), {"decision": "stop"})
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual([m.role for m in self.pet.state.messages], ["interaction", "bot"])
        message = self.pet.state.messages[-1]
        self.assertEqual((message.text, message.expression), ("谢谢你。", "happy"))

    def test_ag_manual_interaction_isolation_and_timeout(self):
        log, data = self.ag_fixture(read=True)
        self.pet.show_hint = Mock()
        link = self.server.link
        def run(**fields):
            output = {}
            agent_link.forward(self.folder, agent_link.AG,
                               {**data, "lastUserInput": "小克互动", **fields}, output=output)
            return output
        ticket = self.pet.interact("pat", "direct")
        self.assertIsNone(self.pet.interact("hug", "ask"))
        for other in (dict(conversationId="other", rootConversationId="other"), dict(isSubagent=True),
                      dict(isAutonomous=True), dict(continuationActive=True), dict(invocationNum=1),
                      dict(lastUserInput="小克互动 "+"a"*32)):
            self.assertNotIn("systemMessage", run(**other).get("injectSteps", [{}])[0])
            self.assertEqual(link.pending_action[0], ticket)
        self.assertFalse(run(lastUserInput="普通提问"))
        self.assertEqual(link.pending_action[0], ticket)
        self.assertEqual(run(initialNumSteps=2)["terminationBehavior"], "terminate")
        self.ag(data, lastUserInput="普通提问", hookEventName="Stop", terminationReason="USER_CANCELED")
        prompt = run(initialNumSteps=3)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("摸摸你的头", prompt)
        self.assertIn("已经直接", prompt)
        self.assertTrue(self.pet.state.thinking)
        self.pet.root.after.call_args.args[1]()
        self.assertFalse(self.pet.state.thinking)
        self.pet.interact("hug", "ask")
        self.pet.root.after.call_args.args[1]()
        self.assertEqual(run(initialNumSteps=5)["terminationBehavior"], "terminate")
        self.assertIsNone(link.pending_action)

    def test_ag_wake_requires_current_binding_and_reply_access(self):
        log, data = self.ag_fixture()
        self.pet.show_hint = Mock()
        link = self.server.link
        def arm():
            return agy_interaction.poll(self.folder, {"code": link.session[:8]})
        self.assertIsNone(self.pet.interact("pat", "direct"))
        self.assertEqual(arm()["status"], "offline")
        link.revoke(self.pet)
        link.wait(agent_link.AG)
        self.ag(data, lastUserInput=agent_link.PAIR)
        link.confirm(link.session, read_reply=True)
        watch = arm()["watch"]
        self.pet.interact("hug", "direct")
        link.pause(self.pet)
        link.pause(self.pet)
        self.assertIsNone(link.pending_action)
        self.assertEqual(agy_interaction.poll(self.folder, {"watch": watch})["status"], "offline")
        self.pet.interact("hug", "direct")
        link.revoke(self.pet)
        self.assertIsNone(link.pending_action)

    def test_ag_global_install_and_legacy_cleanup(self):
        ag = agy_interaction
        self.enterContext(patch.object(Path, "home", return_value=self.folder))
        project = self.folder/"目标项目"
        project.mkdir()
        script = desktop.ROOT/"agy_interaction.py"
        ag.configure(project, script)
        hook = project/".agents"/"hooks.json"
        hook.write_bytes(b"unchanged")
        dest = self.folder/".gemini"/"config"/"plugins"/"xiaoke-interaction"
        self.assertEqual(ag.global_directory(), dest)
        self.assertFalse(ag.global_installed(script))
        self.assertTrue(ag.configure_global(script))
        self.assertTrue(ag.global_installed(script))
        self.assertFalse(ag.configure_global(script))
        self.assertEqual({p.name for p in dest.iterdir()}, {"plugin.json", "mcp_config.json"})
        self.assertTrue(ag.configure(project, script, remove=True))
        self.assertFalse((project/ag.PLUGIN).exists())
        self.assertEqual(hook.read_bytes(), b"unchanged")
        cfg = json.loads((dest/"mcp_config.json").read_bytes())["mcpServers"]["sidebar"]
        self.assertEqual(cfg["args"], ["-I", "-S", "-B", str(script.resolve())])
        self.assertNotIn(TOKEN, str(cfg))
        for cwd in (project, self.folder):
            commands = [("initialize", {}), ("tools/list", {}), ("resources/list", {}),
                        ("resources/read", {"uri": ag.URI}), ("resources/read", {"uri": ag.GUIDE_URI})]
            req = "".join(json.dumps(dict(jsonrpc="2.0", id=i, method=m, params=p))+"\n"
                          for i, (m, p) in enumerate(commands))
            run = subprocess.run([cfg["command"], *cfg["args"]], input=req.encode(), cwd=cwd,
                                 capture_output=True, check=True, timeout=6)
            self.assertFalse(run.stderr)
            init, tools, resources, panel, guide = [json.loads(s)["result"] for s in run.stdout.splitlines()]
            self.assertEqual(init["serverInfo"]["version"], ag.VERSION)
            self.assertEqual({r["uri"] for r in resources["resources"]}, {ag.URI, ag.GUIDE_URI})
            entries = {t["_meta"]["ui"]["resourceUri"]:
                       t["_meta"]["com.google.antigravity/ui"]["entrypoints"][0]["type"]
                       for t in tools["tools"] if "resourceUri" in t["_meta"]["ui"]}
            self.assertEqual(entries, {ag.URI: "aux_pane", ag.GUIDE_URI: "global"})
            self.assertIn("ui/message", panel["contents"][0]["text"])
            instructions = guide["contents"][0]["text"]
            self.assertIn("ui/initialize", instructions)
            self.assertNotIn("ui/message", instructions)
            self.assertNotIn("tools/call", instructions)
        self.assertTrue(ag.configure_global(script, remove=True))
        self.assertFalse(ag.configure_global(script, remove=True))
        self.assertEqual(hook.read_bytes(), b"unchanged")

    def test_ag_global_protect_foreign_and_rollback(self):
        ag = agy_interaction
        self.enterContext(patch.object(Path, "home", return_value=self.folder))
        script = desktop.ROOT/"agy_interaction.py"
        directory = ag.global_directory()
        open_path = Path.open

        def fail_config(path, mode="r", *args, **kwargs):
            if path == directory/"mcp_config.json" and mode == "xb":
                raise PermissionError
            return open_path(path, mode, *args, **kwargs)

        with patch.object(Path, "open", fail_config), self.assertRaises(PermissionError):
            ag.configure_global(script)
        self.assertFalse(directory.exists())
        self.assertTrue(ag.configure_global(script))
        with patch.object(Path, "rmdir", side_effect=PermissionError), self.assertRaises(PermissionError):
            ag.configure_global(script, remove=True)
        self.assertTrue(ag.global_installed(script))
        other = self.folder/"agy_interaction.py"
        other.write_bytes(b"# another copy")
        for remove in (True, False):
            with self.assertRaises(ValueError):
                ag.configure_global(other, remove)
        marker = directory/"custom.json"
        marker.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            ag.configure_global(script, remove=True)
        self.assertEqual(marker.read_bytes(), b"keep")
        marker.unlink()
        (directory/"plugin.json").write_bytes(b"modified")
        for remove in (True, False):
            with self.assertRaises(ValueError):
                ag.configure_global(script, remove)
        self.assertEqual((directory/"plugin.json").read_bytes(), b"modified")

    def test_ag_project_sidebar_install_remove(self):
        project = self.folder/"项目"
        project.mkdir()
        script = desktop.ROOT/"agy_interaction.py"
        folder = project/agy_interaction.PLUGIN
        self.assertTrue(agy_interaction.configure(project, script))
        self.assertFalse(agy_interaction.configure(project, script))
        cfg = json.loads((folder/"mcp_config.json").read_bytes())["mcpServers"]["pet"]
        self.assertEqual(cfg["args"][-1], str(script))
        self.assertTrue(agy_interaction.configure(project, script, remove=True))
        self.assertFalse(folder.exists())
        folder.mkdir()
        (folder/"plugin.json").write_bytes(b'{}')
        for remove in (False, True):
            with self.assertRaises(ValueError):
                agy_interaction.configure(project, script, remove)
        self.assertEqual((folder/"plugin.json").read_bytes(), b'{}')

    def test_ag_native_project_and_executable(self):
        log, data = self.ag_fixture()
        link = self.server.link
        link.revoke(self.pet)
        project = self.folder/"反重力 测试"
        path = project/agent_link.CONFIGS[agent_link.AG]
        path.parent.mkdir(parents=True)
        initial = {"other": {"enabled": False, "Stop": [{"command": "keep"}]}}
        path.write_text(json.dumps(initial), encoding="utf-8")
        script = self.folder/"小克 模块"/"agent_link.py"
        script.parent.mkdir()
        shutil.copyfile(desktop.ROOT/script.name, script)
        shutil.copyfile(self.folder/"local-settings.json", script.parent/"local-settings.json")
        self.assertTrue(agent_link.configure_project(project, agent_link.AG, script))
        self.assertFalse(agent_link.configure_project(project, agent_link.AG, script))
        hooks = json.loads(path.read_bytes())["xiaoke-desktop-pet"]
        self.assertEqual(set(hooks), {"PreInvocation", "Stop"})

        def invoke(name, **changes):
            payload = {**data, "hookEventName": name, **changes}
            result = subprocess.run(hooks[name][0]["command"], shell=True, cwd=path.parent,
                                    input=json.dumps(payload).encode(), capture_output=True, check=True, timeout=5,
                                    env=dict(os.environ, USERPROFILE=str(self.folder), HOME=str(self.folder)))
            self.assertEqual(result.stderr, b"")
            self.assertNotIn(TOKEN.encode(), result.stdout)
            return json.loads(result.stdout)

        link.wait(agent_link.AG)
        pair = invoke("PreInvocation", lastUserInput="连接小克")
        self.assertEqual(pair["terminationBehavior"], "terminate")
        self.assertIn(link.session[:8], pair["injectSteps"][0]["errorMessage"]["userMessage"])
        link.confirm(link.session, read_reply=True)
        self.assertEqual(invoke("PreInvocation"), {})
        self.assertTrue(self.pet.state.thinking)
        self.append_ag(log)
        self.assertEqual(invoke("Stop", lastUserInput=None), {"decision": "stop"})
        self.assertEqual([m.text for m in self.pet.state.messages], ["问题", "收到😊"])
        self.assertTrue(agent_link.configure_project(project, agent_link.AG, script, remove=True))
        self.assertEqual(json.loads(path.read_bytes()), initial)
        path.write_text('{"xiaoke-desktop-pet": {"enabled":false}}', encoding="utf-8")
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            agent_link.configure_project(project, agent_link.AG, script, remove=True)
        self.assertEqual(path.read_bytes(), before)

    def test_dialogue_parallel_turns_and_cancel(self):
        self.assertEqual(self.event("user", text="一"), "applied")
        self.assertEqual(self.event("thinking"), "applied")
        self.assertEqual(self.event("user", "two", text="二"), "applied")
        self.assertEqual(len(self.pet.state.thinking), 2)
        self.assertEqual(self.event("reply", text="好呀", expression="happy"), "applied")
        self.assertEqual(self.event("reply", text="好呀"), "duplicate")
        self.assertEqual(self.pet.state.messages[-1].expression, "happy")
        self.assertEqual(len(self.pet.state.thinking), 1)
        self.assertEqual(self.event("end", "two"), "applied")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual(self.event("thinking"), "duplicate")
        self.assertEqual(self.event("reply", "three", text="主动"), "applied")
        self.assertFalse(self.pet.state.thinking)
        self.assertEqual([m["text"] for m in self.server.frontend.snapshot()["messages"]],
                         ["一", "二", "好呀", "主动"])

    def test_separation_and_validation(self):
        for path, token, expected in (("/events", TOKEN, 404), ("/interactions", TOKEN, 404),
                ("/onebot/old-secret", "old-secret", 404), ("/agent/v1/events", WINDOW, 403),
                ("/agent/v1/link", TOKEN, 403), ("/agent/v1/interactions", agent_link.link_key(TOKEN), 403),
                ("/agent/v1/events", "old-secret", 403), ("/frontend/v1/interactions", TOKEN, 403)):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
            try:
                conn.request("POST", path, b"{}", {"Authorization":"Bearer " + token})
                self.assertEqual(conn.getresponse().status, expected)
            finally:
                conn.close()
        for body in (dict(text=""), dict(text="hi", expression="unknown"), dict(text="hi", secret="no"),
                     dict(text="a"*8193), dict(text="hi", expression=[])):
            self.assertEqual(self.event("reply", **body), "invalid_request")
        self.assertFalse(self.pet.state.messages)

    def test_cli_and_opt_in_interactions(self):
        script = self.folder/"agent_client.py"
        shutil.copyfile(desktop.ROOT/script.name, script)
        def run(*args, body=b""):
            r = subprocess.run([sys.executable, "-B", str(script), *args], input=body,
                               capture_output=True, timeout=6, check=True)
            self.assertNotIn(TOKEN.encode(), r.stdout + r.stderr)
            return json.loads(r.stdout)
        self.assertEqual(run("--check")["mode"], "agent")
        self.assertEqual(run(body='{"type":"user","turn_id":"x","text":"你好"}'.encode())["status"], "applied")
        self.assertEqual(run(body='{"type":"reply","turn_id":"x","text":"你好呀"}'.encode())["status"], "applied")
        self.assertFalse(self.pet.state.thinking)
        key = self.pet.profile.key
        ident = self.server.add_interaction(key, "pat", "ask", note="hello")
        self.assertEqual(run("--take")["interactions"][0]["id"], ident)
        self.assertEqual(run("--take")["interactions"], [])
        self.assertIsNone(self.server.interaction_timeout(key, ident))
