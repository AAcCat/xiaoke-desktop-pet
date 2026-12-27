# 01 · 小克对话与提示词

[总览](../README.md) · [02 连接诊断](connection-diagnostics.md) · [03 NapCat 掉线监控](napcat-monitor.md)

**要改什么，先找哪里。** 桌宠呈现实发消息和本轮动画。AstrBot 负责调用模型与发送 QQ 消息，桥接插件在绑定私聊中追加情绪指令、登记轮次、转交桌宠互动。

| 目标 | 源码入口 | 关键行为 |
|---|---|---|
| 私聊绑定、角色判断 | [profiles.read_profiles](../profiles.py)、[state.onebot_route / onebot_event](../state.py) | 以 `(bot, peer)` 隔离状态，区分对方消息和自身上报 |
| 系统提示、情绪工具 | [ClaudePetBridge.require_reply_emotion / emotion_prompt / express_emotion](../astrbot_plugin_claude_pet/main.py) | 在每次匹配的模型请求上补充本轮指令 |
| 标签提取和流式清洗 | [emotion_label.py](../astrbot_plugin_claude_pet/emotion_label.py) | `read_prefix / clean_chain / clean_stream` 处理回复开头 |
| 主动互动文案 | [interactions.interaction_fields / interaction_prompt](../astrbot_plugin_claude_pet/interactions.py) | 将动作、同意方式、附言组合为同一条用户输入 |
| 接收、排队与确认 | [receiver.Handler / Receiver](../receiver.py)、[desktop.PetWindow.apply_event](../desktop.py) | HTTP 线程校验并入队，窗口线程返回处理结果 |
| 连发、思考、表情和分段 | [PetState.apply / bot_reply / settle_reply](../state.py) | 关联发送前登记和真实回传，决定何时结束思考 |
| 图片与动画能力 | [ImageLoader](../media.py)、[behaviors.json](../behaviors.json)、[PetWindow](../desktop.py) | 加载图片，按可用动画向桥接公布情绪 |

## 一轮普通对话经过哪里

```text
用户 QQ → NapCat ┬── OneBot 私聊上报 ─────────→ 桌宠记录输入，进入等待
                 └── AstrBot → 桥接发布 activity.start
                                ↓ on_llm_request 追加情绪指令
                              模型 → 工具或标签 → 本轮情绪
                                ↓ 实际发送各段前发布 reply.prepare
小克 QQ ← NapCat ← AstrBot 发送正文
             └── 自身消息上报 ────────────────→ 桌宠匹配正文、显示回复、收束等待
```

两路 HTTP 到达顺序可能不同。`activity.end` 表示 Agent 结束生成，不保证消息已送达。桌宠只用 NapCat 上报形成真实聊天记录。桥接提交 `chat.message` 会被过滤。

### 连接与鉴权

- 正式启动读取 `local-settings.json`。单会话用 `bot / peer / name`，多会话用 `profiles[]`，另有共用的 `port / secret` 和可选 `napcat_image_api`。两个 QQ 号必须是不同的 ASCII 数字字符串，账号对不可重复。每对有独立 `PetState`，窗口初始选第一对。
- 插件 [v0.11.2](../astrbot_plugin_claude_pet/metadata.yaml) 的 [配置](../astrbot_plugin_claude_pet/_conf_schema.json) 使用 `bot_qq / peer_qq / port / secret / platform_id / emotion_mode`。端口和口令应对应桌宠。`platform_id` 用于选择互动的 OneBot 适配器。以下均为示意值，不包含实机信息。
- 桌宠仅监听 `127.0.0.1`，默认端口 `18765`。POST 请求提交 JSON 对象，支持固定长度或分块传输，可用 gzip。[请求体](../http_body.py)及解压后的数据均受 1 MiB 上限约束。

| 调用方向 | HTTP 路径 | 鉴权和结果 |
|---|---|---|
| NapCat HTTP 客户端 → 桌宠 | `POST /onebot/<secret>` | 口令在路径中。成功 `200 applied`，过滤、重复等仍会返回 200，需看 `status` |
| AstrBot 桥接 → 桌宠 | `POST /events` | `Authorization: Bearer <secret>`。提交状态事件，通常返回 `{"status":"applied"}` |
| AstrBot 桥接 → 桌宠 | `POST /interactions` | 同上。插件主动轮询，返回可用情绪和已取出的互动列表 |
| 本地诊断 → 桌宠 | `GET /health` | 无需口令，`200 listening`。另见[诊断探针](connection-diagnostics.md) |
| 桌宠 → NapCat HTTP 服务器 | `POST /get_image` | 可选，使用图片服务的 OneBot Token，详见文末 |

### NapCat 消息示例

```json
{"post_type":"message","message_type":"private","self_id":10001,"user_id":10002,"message_id":41,"message":[{"type":"text","data":{"text":"在吗？"}}]}
```

```json
{"post_type":"message_sent","message_type":"private","self_id":10001,"user_id":10001,"target_id":10002,"message_id":42,"message":[{"type":"reply","data":{"id":"41"}},{"type":"text","data":{"text":"在呀。"}}]}
```

- 使用数组格式并打开「上报自身消息」。仅处理私聊 `message / message_sent`。普通 `message` 若明确由机器人发送且有 `target_id`，也识别为发出。入站对方取 `user_id` 或 `sender.user_id`，出站优先取非机器人的 `target_id`，再退回 `user_id`。
- `message_id` 接受整数或非空字符串。数组提取文字、图片、引用目标和其他消息占位符，非数组尝试 `raw_message` 或字符串 `message`。内部事件为 `chat.message(role, message_id, text, parts, plain_text, reply_to)`。每个会话按 `(role, str(message_id))` 在最近 512 个键内去重，最近消息最多 100 条，保存在内存中。

## 提示词注入与回收

### 系统提示只追加情绪规则

`matches` 同时检查私聊、`get_self_id()==bot_qq` 和 `get_sender_id()==peer_qq`，按字符串比较。未绑定、群聊和其他会话跳过此注入。`on_llm_request → require_reply_emotion` 在本轮首次匹配时缓存模式和情绪集合。保留 `req.system_prompt` 原文，已有提示与新增段之间用两个换行分隔，已有相同段落时跳过。此处不读取个人设定文件，也不负责存储人格或长期记忆。

| 模式 | 模型约定 | 插件处理 |
|---|---|---|
| `tool`，默认 | 正式回答前调用一次 `express_emotion(emotion)` | 校验会话、模式和可选值，首次有效选择写入本轮并发 `expression.set`。重复选择沿用第一次，桌宠未确认也允许继续回复 |
| `label` | 第一行如 `[[pet_emotion=happy]]`，第二行起为回复 | 从本次请求的工具副本移除 `express_emotion`，保留其他工具。`on_llm_response` 和 `on_decorating_result` 的高优先级钩子清除开头标签，流式用 `clean_stream` 跨块处理。首个识别值生效，未知或不可用值回到 `neutral` |

`/interactions` 返回的 `expressions` 由 `neutral` 加桌宠已加载且有阅读回退序列的坐姿表情组成。插件与自身识别集取交集，始终保留 `neutral`。完整识别集另含 `happy / embarrassed / annoyed / angry / scared / sad / surprised / confused`。未取得列表时回退到 `neutral / happy / embarrassed / annoyed / angry`。

### 桌宠主动互动是用户消息

这一路通过 `interaction_prompt` 生成带「【桌宠互动】」前缀的私聊输入。`ask` 表示只征求同意，动作尚未发生。`direct` 表示动作已经发生。附言作为用户原话与动作一起传入，不改变执行方式。它与上述系统情绪指令可在同一轮生效。

## 插件事件与轮次关联

`POST /events` 每次传一个对象。插件自动附加 `bot_qq / peer_qq`。接收器只有在单会话且两字段均缺省时才兼容省略，建议始终显式传入。下面的两行分别与前面的输入 41、输出 42 对应。

```jsonl
{"bot_qq":"10001","peer_qq":"10002","type":"activity.start","action":"thinking","id":"turn-a","source_id":"41"}
{"bot_qq":"10001","peer_qq":"10002","type":"reply.prepare","id":"turn-a","source_id":"41","text":"在呀。","stream_part":true,"expression":"happy"}
```

| `type` | 关键字段 | 生产者与消费语义 |
|---|---|---|
| `activity.start / activity.end` | `action, id`，思考带 `source_id` | `on_agent_begin / on_agent_done` 发布 `thinking`。开始合并同源 QQ 等待，结束只标记生成完成。其他动作取 `behaviors.activities`。`recording` 接口存在，未接入实际记忆总结任务 |
| `expression.set` | `name, id, source_id` | 工具为本轮登记情绪。找不到指定轮次返回 `turn_not_found`。两个标识都省略时走 6 秒临时表情 |
| `reply.prepare` | `id, source_id, text, expression`，可带 `stream_part, part_id, icon_md5` | 发送前登记。`stream_part=true` 要求非空轮次 ID 和有效表情。无可用情绪的普通回复可走非分段登记 |
| `proactive.start / proactive.end` | `id` | BOT 主动私聊使用独立活动，不消费并发的用户输入。结束时若仍有待回传的有效主动段，最多再等 2 秒 |
| `reply.cancel` | `id, part_id` | 主动发送失败时撤销同轮指定段，不撤销其他段 |
| `interaction.status` | `id, status` | 这里的 ID 是互动队列 ID。已知状态原样作为响应 `status` 返回，未知值返回 `unsupported` |

**关联规则**

1. `message_id` 标识一条 QQ 消息。`source_id` 指向触发本轮的输入，`id` 标识一次生成，`part_id` 标识可撤销的主动段。工具、准备和结束事件沿用同一生成 ID。`turn_key` 先查生成 ID，再按输入 ID 关联。
2. 普通分段与流式发送均可产生 `stream_part=true`。`prepare_reply / filter_stream_delivery` 在实际发送文本前登记，使用归一化空白后的纯文本匹配，引用存在时再限制来源。候选须属于唯一轮次。段及续文有效期 60 秒。首个匹配段收束本轮，同轮只在首段触发表情入场。
3. 非分段按引用、正文完全匹配、受限前缀等路径匹配。只有单个可配对且未登记正文的等待，或全部为未确认输入等情况才走兜底。多轮歧义不强行配对。
4. `mark_reply_boundary` 在首次准备或生成结束时固定已到达的输入范围。`settle_reply` 可一并清理范围内未独立确认的补充消息，保留已单独开轮和边界之后的新输入。思考超时默认 180 秒，受 `thinking_seconds` 影响。可参阅 [FollowUpThinkingTest](../test_proactive.py) 的连发测试。

### BOT 主动私聊

桥接识别 `message_id` 以 `proactive:` 开头且具有 `proactive_sent_chains` 的绑定私聊事件。这一路直接用标签模式，缺失标签时主动发送按 `neutral` 登记。`after_message_sent` 恢复原始 `event.send` 并结束主动活动。若未触发发送后钩子，`start_proactive` 注册的任务结束回调负责兜底。

**发送失败**　Proactive Chat v1.3.0-beta.2 在没有任何成功发送时会跳过发送后钩子。桥接 v0.11.2 识别出单条完整文本失败时，会立即撤销该段、恢复 `event.send` 并发出 `proactive.end`。某一片段失败时只撤销该段，继续处理后续片段。若多段均失败且宿主没有调用发送后钩子，则在生成任务结束时清理。界面还保留思考超时保护。

### 单会话事件示例

下表每项都是独立的 `POST /events` 请求体。多会话请在每项中加入 `bot_qq` 和 `peer_qq`。实际发送时，同一轮的生成 ID 和输入消息 ID 需要前后一致。

| 用途 | 请求 |
|---|---|
| 开始思考 | `{"type":"activity.start","action":"thinking","id":"turn-a","source_id":"41"}` |
| 结束生成，等待 QQ 回传 | `{"type":"activity.end","action":"thinking","id":"turn-a","source_id":"41"}` |
| 开始或结束记录 | `{"type":"activity.start","action":"recording","id":"record-a"}`，结束时改用 `activity.end` 并沿用同一个 ID |
| 为本轮登记表情 | `{"type":"expression.set","name":"angry","id":"本轮思考任务 ID","source_id":"QQ 输入消息 ID"}` |
| 主动生成开始和结束 | `{"type":"proactive.start","id":"本轮唯一标识"}`，结束用 `proactive.end` |
| 主动文本分段 | `{"type":"reply.prepare","id":"本轮唯一标识","source_id":"proactive:事件标识","part_id":"本段唯一标识","stream_part":true,"text":"本段正文","expression":"happy"}` |
| 撤销发送失败的段落 | `{"type":"reply.cancel","id":"本轮唯一标识","part_id":"本段唯一标识"}` |

`{"status":"applied"}` 表示窗口已处理事件。动作优先级和超时见[动作与资源配置](animation.md)。

LivingMemory 2.15.0 尚未接入真实总结任务。当前的记录状态在预览里可见，也可由插件接口触发。正式接入时应从实际总结任务开始和结束的位置发布同一个任务 ID，避免将记忆召回、普通回复或检查条件误当作记录。

## 互动轮询接口

`POST /interactions` 需要明确传入账号对。即使只配置了一个会话也不能省略。请求中的 `version: 2` 指互动轮询协议，插件发布版本另见 `metadata.yaml`。

```json
{"version":2,"bot_qq":"10001","peer_qq":"10002","interaction_modes":true,"interaction_notes":true}
```

示例响应只列出部分可用情绪。

```json
{"status":"ok","expressions":["neutral","happy"],"interactions":[{"id":"1234567890abcdef1234567890abcdef","action":"pat","consent":"ask","note":"今天过得怎么样？"}]}
```

- `Receiver.add_interaction` 为每个会话保留最多 16 项，按先入先出取走，30 秒过期。`action` 可选 `pat / pinch / hug / kiss_cheek / kiss_forehead / kiss_lips / custom`，`custom` 需要非空单行 `custom_text`。`consent` 取 `ask / direct`。可选单行 `note` 去除首尾空白后最多 200 字。
- 成功轮询后等待 0.5 秒，失败后等待 2 秒。缺少 `interaction_modes=true` 时只返回能力和空队列。缺少 `interaction_notes=true` 时取到首个带附言的动作前停止，后续动作不能越过它。**轮询会取走动作**，排查连接优先用 `/health` 或诊断面板。已取走却没有回执时不自动重投。
- `submit_interaction` 选择 `aiocqhttp`，优先使用指定平台，否则参考最近命中平台。通过 `get_login_info` 在 2 秒超时下核对 BOT，必须唯一匹配。随后构造负消息 ID 的模拟好友私聊，调用 `convert_message → handle_msg`。不会以用户 QQ 身份实际发送一条输入。
- `submitted` 表示已提交，`agent_started` 表示 Agent 已启动，二者都不保证 BOT 已送达。`adapter_timeout / no_platform / failed` 分别指适配器查询超时、无法唯一匹配、提交失败。真实结果仍看 NapCat 上报。

## 图片、图标与失败处理

| 场景 | 接口约束 |
|---|---|
| 聊天图片 | `ImageLoader` 先取受允许的 QQ 图片地址或 `base64://`，失败且配置了 `napcat_image_api.url` 才尝试 `POST /get_image`，请求 `{"file":"<文件标识>"}`。仅允许 `http://127.0.0.1:<端口>` 作为服务根地址，可配 `token` 和 `cache_dir`。响应取 `data.url / file / base64`。图片下载限制 12 MiB，网络超时 4 秒 |
| QQ 情绪图标 | 桌宠 `qq_emotion_images` 默认关闭。绑定的 aiocqhttp 对话首个文本段、非自然情绪且图标可用时附带 `icon_md5`。仅在桌宠确认 `applied` 且 `qq_icon=true` 时先单发图片再发正文。10 秒内匹配独立图片回传，不重复触发说话。图标失败继续发正文 |
| HTTP 200 | 查看 JSON `status`。可能为 `applied / duplicate / ignored / profile_mismatch / empty_message / turn_not_found / unsupported` 或互动回执等。`applied` 只说明本次事件已处理 |
| HTTP 400 / 403 / 404 / 409 | 分别为 `invalid_request`、`wrong_plugin_token`、`unknown_endpoint` 或轮询的 `profile_mismatch`、`update_bridge`。`/events` 会话不匹配返回 HTTP 200，`/interactions` 同类错误返回 404 |
| HTTP 503 | `unconfirmed`。窗口队列上限 100，提交后最多等 0.65 秒。插件本机请求超时为 0.9 秒。未确认不能当成 QQ 发送失败的依据 |

复核入口见 [test_proactive.py](../test_proactive.py)。集成用例依赖 AstrBot 与 Proactive Chat，请同时记录两者版本并检查跳过数。模型及发送端由测试替身提供。
