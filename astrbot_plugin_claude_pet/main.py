"""Send AstrBot lifecycle and model-requested expressions to the desktop pet."""
import asyncio
import contextlib
from copy import copy
from functools import lru_cache
from hashlib import md5
from http.client import HTTPException
import json
from pathlib import Path
import time
import urllib.error
import urllib.request
import uuid

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star

from .emotion_label import (
    DEFAULT_EMOTIONS, EMOTION_NAMES, available_emotions, clean_chain, clean_stream, plain_text, read_prefix,
)
from .interactions import interaction_prompt

MODE_KEY = "claude_pet_emotion_mode"
OPTIONS_KEY = "claude_pet_emotion_options"
PROACTIVE_KEY = "claude_pet_proactive"
EMOTION_KEY = "claude_pet_emotion"
CLEAN_TEXT_KEY = "claude_pet_clean_text"
RESULT_SEND_KEY = "claude_pet_result_send"
FIRST_TEXT_KEY = "claude_pet_first_text"
ICON_DIR = Path(__file__).with_name("emotion_icons")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Keep the bridge token and private data on the configured local port."""
    def redirect_request(self, *args):
        return None


@lru_cache(maxsize=len(EMOTION_NAMES) - 1)
def qq_icon_png(emotion):
    png = (ICON_DIR / f"{emotion}.png").read_bytes()
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("invalid emotion PNG")
    return png


def ordered_sends(send):
    # Keep later segments of this reply behind the icon, even on concurrent sends.
    lock = asyncio.Lock()

    async def ordered(*args, **kwargs):
        async with lock:
            return await send(*args, **kwargs)

    return ordered


def emotion_prompt(mode, options):
    choices = "，".join(f"{name} 是{EMOTION_NAMES[name]}" for name in options)
    guidance = (
        "【小克桌宠情绪】所选情绪会反馈到桌宠立绘上，影响本轮回应时的表情和说话动画。"
        f"根据你即将说的回复选择情绪。{choices}。没有明显情绪时选 neutral。"
    )
    if mode == "label":
        return guidance + (
            "每轮只在正式回复的第一行写一次 [[pet_emotion=值]]，把值替换为以上英文情绪之一。"
            "从第二行起按原人格自然回复，整轮沿用这个情绪。标签和正文在同一次回复里输出。"
            "如果需要先用其他工具查资料，在拿到结果、输出正式回复时再添加标签。"
        )
    return guidance + (
        "每轮向用户输出正式回复之前，先调用一次 express_emotion 工具。"
        "已有工具结果后直接继续正常回复。QQ 正文里无需复述情绪参数或工具结果。"
    )


class ClaudePetBridge(Star):
    def __init__(self, context: Context, config: dict):
        super().__init__(context)
        self.config = config
        self.interaction_task = None
        self.known_platform = ""
        self.interaction_messages = {}
        self.emotions = DEFAULT_EMOTIONS

    async def initialize(self):
        self.ensure_polling()

    def ensure_polling(self):
        if self.interaction_task is None or self.interaction_task.done():
            self.interaction_task = asyncio.create_task(self.poll_interactions())

    async def terminate(self):
        if self.interaction_task:
            self.interaction_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.interaction_task

    def matches(self, event):
        bot = str(self.config.get("bot_qq", "")).strip()
        peer = str(self.config.get("peer_qq", "")).strip()
        return bool(bot and peer and event.is_private_chat()
                    and str(event.get_self_id()) == bot
                    and str(event.get_sender_id()) == peer)

    async def publish(self, body):
        secret = self.config.get("secret", "").strip()
        if not secret:
            return {"status": "unconfigured"}
        body = dict(body, bot_qq=str(self.config.get("bot_qq", "")).strip(),
                    peer_qq=str(self.config.get("peer_qq", "")).strip())
        return await asyncio.to_thread(self._request, "events", body, secret)

    def _request(self, endpoint, body, secret):
        try:
            port = int(self.config.get("port", 18765))
            if not 1 <= port <= 65535:
                return {"status": "invalid_port"}
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/{endpoint}",
                data=json.dumps(body).encode("utf-8"),
                headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
            with opener.open(request, timeout=0.9) as response:
                data = response.read(1_048_577)
                if len(data) > 1_048_576:
                    return {"status": "unconfirmed"}
                reply = json.loads(data)
                return reply if isinstance(reply, dict) else {"status": "unconfirmed"}
        except urllib.error.HTTPError as exc:
            exc.close()
            state = {403: "wrong_plugin_token", 404: "profile_mismatch", 409: "update_bridge"}
            return {"status": state.get(exc.code, "unconfirmed")}
        except (OSError, HTTPException, ValueError, TypeError, RecursionError):
            return {"status": "unconfirmed"}

    async def poll_interactions(self):
        secret = self.config.get("secret", "").strip()
        bot = str(self.config.get("bot_qq", "")).strip()
        peer = str(self.config.get("peer_qq", "")).strip()
        if not secret or not all(value.isascii() and value.isdigit() for value in (bot, peer)) or bot == peer:
            logger.warning("[桌宠互动] 请在桥接插件配置中填写两个不同的 QQ 号和桌宠口令")
            return
        body = {"bot_qq": bot, "peer_qq": peer, "version": 2,
                "interaction_modes": True, "interaction_notes": True}
        previous = None
        while True:
            reply = await asyncio.to_thread(self._request, "interactions", body, secret)
            connection = reply.get("status", "unconfirmed")
            self.emotions = available_emotions(reply.get("expressions"))
            if connection != previous:
                if connection == "ok":
                    logger.info("[桌宠互动] 已连接桌宠，开始接收互动")
                else:
                    logger.warning(f"[桌宠互动] 桌宠连接状态：{connection}")
                previous = connection
            items = reply.get("interactions")
            if not isinstance(items, list):
                items = []
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                identifier = item["id"]
                try:
                    status = await self.submit_interaction(item, bot, peer)
                except Exception as exc:
                    logger.warning(f"[桌宠互动] 事件提交失败 ({type(exc).__name__})")
                    status = "failed"
                await self.publish({"type": "interaction.status", "id": identifier, "status": status})
            await asyncio.sleep(0.5 if reply.get("status") == "ok" else 2)

    async def submit_interaction(self, item, bot, peer):
        from aiocqhttp import Event

        try:
            text = interaction_prompt(item)
        except (ValueError, TypeError):
            return "failed"
        platform_id = str(self.config.get("platform_id", "")).strip()
        candidates = self.context.platform_manager.platform_insts
        if platform_id:
            chosen = self.context.get_platform_inst(platform_id)
            candidates = [chosen] if chosen else []
        candidates = [adapter for adapter in candidates if adapter.meta().name == "aiocqhttp"]
        recent = self.known_platform
        if not platform_id and recent:
            trusted = [adapter for adapter in candidates if adapter.meta().id == recent]
            if trusted:
                candidates = trusted

        async def owns_bot(adapter):
            try:
                client = adapter.get_client()
                identity = await asyncio.wait_for(client.call_action("get_login_info", self_id=int(bot)), timeout=2)
                return str(identity.get("user_id")) == bot
            except TimeoutError:
                return None
            except Exception:
                return False

        matches = await asyncio.gather(*(owns_bot(adapter) for adapter in candidates))
        selected = [adapter for adapter, matches_bot in zip(candidates, matches) if matches_bot is True]
        if len(selected) != 1:
            logger.warning("[桌宠互动] 无法唯一匹配指定 QQ 的 OneBot 平台")
            return "adapter_timeout" if None in matches else "no_platform"
        adapter = selected[0]
        event = Event.from_payload({
            "post_type": "message", "message_type": "private", "sub_type": "friend",
            "self_id": int(bot), "user_id": int(peer), "time": int(time.time()),
            "message_id": -int(item["id"][:7], 16)-1, "raw_message": text, "font": 0,
            "sender": {"user_id": int(peer), "nickname": "用户"},
            "message": [{"type": "text", "data": {"text": text}}],
        })
        message = await adapter.convert_message(event)
        if message is None:
            return "failed"
        key = str(message.message_id)
        self.interaction_messages = {key: entry for key, entry in self.interaction_messages.items()
                                     if time.monotonic() - entry[1] < 120}
        self.interaction_messages[key] = item["id"], time.monotonic()
        await adapter.handle_msg(message)
        logger.info("[桌宠互动] 已提交到绑定 QQ 私聊")
        return "submitted"

    @filter.on_agent_begin()
    async def start_thinking(self, event: AstrMessageEvent, run_context):
        if self.matches(event) and not event.get_extra("claude_pet_thinking"):
            self.known_platform = event.get_platform_id()
            self.ensure_polling()
            interaction = self.interaction_messages.pop(str(event.message_obj.message_id), None)
            if interaction:
                await self.publish({"type": "interaction.status", "id": interaction[0], "status": "agent_started"})
            activity_id = uuid.uuid4().hex
            event.set_extra("claude_pet_thinking", activity_id)
            await self.publish({"type": "activity.start", "action": "thinking", "id": activity_id,
                                "source_id": str(event.message_obj.message_id)})

    @filter.on_llm_request()
    async def require_reply_emotion(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.matches(event):
            return
        mode = event.get_extra(MODE_KEY)
        if mode is None:
            # Proactive Chat calls text_chat directly, without an Agent or a tool loop.
            proactive = (str(event.message_obj.message_id).startswith("proactive:")
                         and hasattr(event, "proactive_sent_chains"))
            mode = "label" if proactive or self.config.get("emotion_mode") == "label" else "tool"
            event.set_extra(MODE_KEY, mode)
            event.set_extra(OPTIONS_KEY, self.emotions)
            if proactive:
                await self.start_proactive(event)
            else:
                self.filter_stream_delivery(event)
        if mode == "label":
            tools = getattr(req, "func_tool", None)
            if tools is not None:
                remaining = [tool for tool in tools.tools if tool.name != "express_emotion"]
                if len(remaining) != len(tools.tools):
                    # Preserve other tools and leave the shared registry untouched.
                    filtered = copy(tools)
                    filtered.tools = remaining
                    req.func_tool = filtered if remaining else None
        addition = emotion_prompt(mode, event.get_extra(OPTIONS_KEY) or self.emotions)
        prompt = req.system_prompt or ""
        if addition not in prompt:
            req.system_prompt = f"{prompt}\n\n{addition}" if prompt else addition

    def remember_label(self, event, emotion):
        if emotion is not None and event.get_extra(EMOTION_KEY) is None:
            options = event.get_extra(OPTIONS_KEY) or self.emotions
            event.set_extra(EMOTION_KEY, emotion if emotion in options else "neutral")

    async def start_proactive(self, event):
        identifier = uuid.uuid4().hex
        event.set_extra(PROACTIVE_KEY, identifier)
        # The scheduler can abort before delivery (provider error, user interruption).
        # In that case there is no after_message_sent hook.
        def on_done(task):
            if event.get_extra(PROACTIVE_KEY) == identifier:
                self.unwrap_send(event)
                asyncio.create_task(self.finish_proactive(event))

        asyncio.current_task().add_done_callback(on_done)
        await self.publish({"type": "proactive.start", "id": identifier})

    async def finish_proactive(self, event):
        identifier = event.get_extra(PROACTIVE_KEY)
        if identifier:
            event.set_extra(PROACTIVE_KEY, None)
            await self.publish({"type": "proactive.end", "id": identifier})

    @filter.on_llm_response(priority=100)
    async def clean_model_reply(self, event: AstrMessageEvent, resp: LLMResponse):
        if event.get_extra(MODE_KEY) != "label" or resp.role != "assistant":
            return
        chain = resp.result_chain
        text = plain_text(chain.chain) if chain is not None else resp.completion_text or ""
        if text == event.get_extra(CLEAN_TEXT_KEY):
            return
        if chain is not None:
            parts, emotion = clean_chain(chain.chain)
            if emotion is None:
                return
            chain.chain = parts
            cleaned = plain_text(parts)
        else:
            count, emotion = read_prefix(text, final=True)
            if emotion is None:
                return
            cleaned = text[count:]
            resp.completion_text = cleaned
        event.set_extra(CLEAN_TEXT_KEY, cleaned)
        self.remember_label(event, emotion)

    @filter.on_decorating_result(priority=100)
    async def clean_outgoing_reply(self, event: AstrMessageEvent):
        if event.get_extra(MODE_KEY) != "label":
            return
        result = event.get_result()
        if not result or not result.chain or plain_text(result.chain) == event.get_extra(CLEAN_TEXT_KEY):
            return
        result.chain, emotion = clean_chain(result.chain)
        if emotion is not None:
            event.set_extra(CLEAN_TEXT_KEY, plain_text(result.chain))
            self.remember_label(event, emotion)

    async def prepare_segment(self, event, original_send, text, *, part_id=None):
        # Make the decision on the first outgoing text, never on model/tool output.
        first = not event.get_extra(FIRST_TEXT_KEY)
        event.set_extra(FIRST_TEXT_KEY, True)
        emotion = event.get_extra(EMOTION_KEY)
        icon = None
        if (first and emotion in EMOTION_NAMES and emotion != "neutral"
                and self.matches(event) and event.get_platform_name() == "aiocqhttp"):
            try:
                icon = qq_icon_png(emotion)
            except (OSError, ValueError):
                logger.warning("[桌宠] 情绪图标不可用，继续发送正文")
        # NapCat normally reports the image's MD5 as its filename.
        digest = md5(icon, usedforsecurity=False).hexdigest() if icon else None
        reply = await self.announce_reply(event, text, stream_part=True, part_id=part_id, icon_md5=digest)
        applied = reply.get("status") == "applied"
        if applied and icon is not None and reply.get("qq_icon") is True:
            # Bypass our wrapper. Wait for this separate send before releasing the text.
            failed_before = getattr(event, "proactive_send_failed", None)
            try:
                sent = await original_send(MessageChain([Image.fromBytes(icon)]))
                if sent is False:
                    logger.warning("[桌宠] 情绪图标发送失败，继续发送正文")
            except Exception as exc:
                logger.warning(f"[桌宠] 情绪图标发送失败 ({type(exc).__name__})，继续发送正文")
            finally:
                # Proactive Chat uses this flag to decide if the whole reply failed.
                if failed_before is not None:
                    event.proactive_send_failed = failed_before
        return applied

    def filter_stream_delivery(self, event):
        original_stream = getattr(event, "send_streaming", None)
        if not callable(original_stream):
            return

        async def deliver(stream, *args, **kwargs):
            original_send = event.send
            bridge_available = True
            generating = False

            async def model_chunks():
                nonlocal generating
                iterator = aiter(stream)
                while True:
                    generating = True
                    try:
                        chunk = await anext(iterator)
                    except StopAsyncIteration:
                        return
                    finally:
                        generating = False
                    yield chunk

            @ordered_sends
            async def send(message, *send_args, **send_kwargs):
                nonlocal bridge_available
                if not generating and bridge_available and event.get_extra(EMOTION_KEY) in EMOTION_NAMES:
                    text = plain_text(message.chain)
                    if text.strip():
                        bridge_available = await self.prepare_segment(event, original_send, text)
                return await original_send(message, *send_args, **send_kwargs)

            event.send = send
            try:
                chunks = model_chunks()
                if event.get_extra(MODE_KEY) == "label":
                    chunks = clean_stream(chunks, lambda emotion: self.remember_label(event, emotion))
                return await original_stream(chunks, *args, **kwargs)
            finally:
                event.send = original_send

        # OneBot's streaming adapter can send chunks without running result decorators.
        event.send_streaming = deliver

    @filter.on_agent_done()
    async def finish_generation(self, event: AstrMessageEvent, run_context, resp):
        activity_id = event.get_extra("claude_pet_thinking")
        if activity_id:
            await self.publish({"type": "activity.end", "action": "thinking", "id": activity_id,
                                "source_id": str(event.message_obj.message_id)})

    @filter.on_decorating_result(priority=-100)
    async def prepare_reply(self, event: AstrMessageEvent):
        self.unwrap_send(event)
        result = event.get_result()
        proactive = event.get_extra(PROACTIVE_KEY)
        if not result or not result.chain or not (proactive or event.get_extra("claude_pet_thinking")):
            return
        text = plain_text(result.chain)
        if proactive:
            self.remember_label(event, "neutral")
        elif event.get_extra(EMOTION_KEY) not in EMOTION_NAMES or not text.strip():
            await self.announce_reply(event, text)
            return

        # AstrBot splits and cleans the result after this hook. Its respond stage
        # derives outgoing chains from the resulting components.
        original_send = event.send
        bridge_available = True

        @ordered_sends
        async def send(message, *args, **kwargs):
            nonlocal bridge_available
            part_id = None
            whole_text = False
            if (bridge_available and event.get_extra(RESULT_SEND_KEY) is tracked
                    and event.get_result() is result):
                outgoing_text = plain_text(message.chain)
                # Proactive Chat rebuilds Plain objects after splitting and cleaning.
                # Keep the identity guard for normal AstrBot events.
                if outgoing_text.strip() and (proactive or all(
                    any(part is item for item in result.chain)
                    for part in message.chain if isinstance(part, Plain)
                )):
                    if proactive:
                        part_id = uuid.uuid4().hex
                        # Proactive Chat can omit after_message_sent on total
                        # failure. A failed fragment can still have successors.
                        whole_text = (len(result.chain) == len(message.chain) == 1
                                      and outgoing_text.strip() == text.strip())
                    bridge_available = await self.prepare_segment(
                        event, original_send, outgoing_text, part_id=part_id)
            sent = False
            try:
                sent = await original_send(message, *args, **kwargs)
                return sent
            finally:
                if part_id and sent is False:
                    await self.publish({"type": "reply.cancel", "id": proactive, "part_id": part_id})
                    if whole_text and event.get_extra(RESULT_SEND_KEY) is tracked:
                        self.unwrap_send(event)
                        await self.finish_proactive(event)

        tracked = send, original_send
        event.set_extra(RESULT_SEND_KEY, tracked)
        event.send = send

    @filter.after_message_sent()
    async def restore_result_send(self, event: AstrMessageEvent):
        self.unwrap_send(event)
        await self.finish_proactive(event)

    def unwrap_send(self, event):
        tracked = event.get_extra(RESULT_SEND_KEY)
        if tracked is not None:
            wrapped_send, original_send = tracked
            if event.send is wrapped_send:
                event.send = original_send
            event.set_extra(RESULT_SEND_KEY, None)

    async def announce_reply(self, event, text, *, stream_part=False, part_id=None, icon_md5=None):
        activity_id = event.get_extra(PROACTIVE_KEY) or event.get_extra("claude_pet_thinking")
        if activity_id:
            body = {"type": "reply.prepare", "id": activity_id, "text": text,
                    "source_id": str(event.message_obj.message_id),
                    "expression": event.get_extra(EMOTION_KEY)}
            if stream_part:
                body["stream_part"] = True
            if part_id:
                body["part_id"] = part_id
            if icon_md5 is not None:
                body["icon_md5"] = icon_md5
            return await self.publish(body)
        return {}

    @filter.llm_tool(name="express_emotion")
    async def express_emotion(self, event: AstrMessageEvent, emotion: str):
        """为当前回复登记一种桌宠情绪，回复时播放对应表情。正式回复之前调用一次。

        Args:
            emotion(string): 本轮系统提示中列出的英文情绪名，没有明显情绪时选 neutral
        """
        if not self.matches(event):
            return "当前不在绑定的桌宠私聊，未显示表情。"
        if (event.get_extra(MODE_KEY) or self.config.get("emotion_mode")) == "label":
            return "本轮使用标签执行。请在回复第一行填写情绪标签，然后直接输出正文。"
        emotion = emotion.strip().lower() if isinstance(emotion, str) else ""
        options = event.get_extra(OPTIONS_KEY) or self.emotions
        if emotion not in options:
            return "请选择 " + "、".join(options) + "。"
        previous = event.get_extra(EMOTION_KEY)
        if previous:
            return f"本轮已选择 {previous}。请继续正常回复 QQ。"
        event.set_extra(EMOTION_KEY, emotion)
        activity_id = event.get_extra("claude_pet_thinking")
        reply = await self.publish({"type": "expression.set", "name": emotion, "id": activity_id,
                                    "source_id": str(event.message_obj.message_id)})
        status = reply.get("status", "unconfirmed")
        if status == "applied":
            return f"桌宠已登记本轮表情 {emotion}，将在回复时播放。请继续正常回复 QQ。"
        return f"本轮选择 {emotion}，桌宠尚未确认（{status}）。请继续正常回复 QQ。"
