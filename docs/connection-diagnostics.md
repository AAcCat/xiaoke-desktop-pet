# 02 · 桌宠连接诊断

[总览](../README.md) · [01 对话与提示词](conversation.md) · [03 NapCat 掉线监控](napcat-monitor.md)

**用来判断消息卡在哪一段。** 在「连接诊断」里先看本机接收，再看 NapCat 上报和私聊入窗的增量，最后看互动桥接。判断 QQ 是否在线请转到「掉线监控」。

## 独立复用

另一套前端可直接读取[副窗口快照](frontend-v1.md)的 `diagnostics`。只需要确认接收器支持普通和分块 POST 时，单独使用 [connection_probe.py](../connection_probe.py) 即可，无需小克窗口、账号名、AstrBot 或第三方 Python 包。

```python
import os
from connection_probe import probe_receiver

checks = probe_receiver(os.environ["LOCAL_REPORT_URL"])
print(checks["fixed"], checks["chunked"])
```

`LOCAL_REPORT_URL` 由使用者在本机提供，必须是 `http://127.0.0.1:<端口>/<上报路径>`。仅用于明确实现下述探针的接收器。自建服务需在业务路由前识别精确探针对象，返回 HTTP 200 和 `{"status":"probe_ok"}`，不写聊天记录或增加业务计数。探测不会跟随重定向。单项请求错误返回 `False`，不支持的地址抛出 `ValueError`。

探针验证 HTTP 接收能力。若其它系统还要复用计数含义，分别统计进入上报处理的 POST 和 UI 确认应用的私聊。仅有 OneBot 查询服务时请用[掉线监控](napcat-monitor.md)，不要向其动作端口发接收探针。

## 入口与数据流

正式启动时，`desktop.main(--live)` 创建 [Receiver 和 Diagnostics](../receiver.py)。[PetWindow.show_connection](../desktop.py) 每 300 毫秒读取以下快照。诊断面板复用桌宠监听端口，默认地址为 `http://127.0.0.1:18765`，实际端口取 `server.server_port`。

| 调用方 → 接口 | 输入 | 返回及边界 |
|---|---|---|
| 本地调用者 → `GET /health` | 无请求体，无需口令 | HTTP 200，`{"status":"listening"}`。仅证明接收器可达 |
| 「测试本机接收」→ `POST /onebot/<secret>` | 下方精确对象，先普通请求体，再分块传输。每次超时 0.8 秒，绕过代理 | 各自期望 HTTP 200、`status=probe_ok`。不进 UI 队列、不增加计数、不触发聊天 |
| 面板 → `Diagnostics.snapshot()` | 无 | `(posts, matched, latest)`，在锁内读取整个接收器的快照 |
| 面板 → `Receiver.bridge_status(profile)` | `profile=(bot, peer)`，两项为字符串 | 根据最近一次有效 `/interactions` 轮询和能力标志返回说明 |
| 面板 → `PetWindow.sprite_status()` | 无 | 当前渲染模式及可用的位图尺寸、DPI 等。用于区分显示与收发异常 |

本机接收测试的请求体必须与下例相等。额外字段会使它进入普通事件路由。

```json
{"post_type":"deskpet_local_probe"}
```

「复制上报地址」将完整口令带入剪贴板，只粘贴到 NapCat **HTTP 客户端**。展示或反馈时用 `<secret>` 代替口令。

## 如何读计数和状态

| 面板信号 | 代码实际计入什么 | 如何判断 |
|---|---|---|
| NapCat POST | `Diagnostics.record(napcat=True)` 累加。包括被忽略事件、会话不匹配、上报路径的坏请求体，也包括未知 POST 路径的 404 | 数字增加只能说明有请求到达，先看最近一条原因 |
| 私聊入窗 | 仅 NapCat 分支经 UI 返回 `applied` 时累加，包含用户和 BOT 两个方向 | 用一条新的私聊比较增量。重复消息、心跳、插件事件、探针不算。多会话合计可能包含非当前会话 |
| 最新记录 | 启动、接收结果、插件事件、互动出队、图片失败等共用 `latest` | 新记录会覆盖前一条，必要时按时间查 `connection.log` |
| 互动桥接 | 有效轮询距当前严格小于 6 秒才算新鲜。缺少 `interaction_modes` 提示升级到 v0.9.0。队首有附言而能力不足时优先提示 v0.11.0 | 轮询正常仅表示插件能读取此会话，仍需确认 `interaction.status` 和真实 QQ 回传 |

`/interactions` 校验版本和账号后更新 `bridge_checks[profile]`。没有新鲜轮询时，优先显示接收器共享的 `bridge_error`，否则提示未收到连接。插件口令错误、轮询版本过旧、轮询账号不符都可设置此错误。任一成功轮询会清空它。多账号排查应结合各会话的轮询时间。

## 常见分叉

1. **探针失败**。核对正式实例和监听端口。仅分块失败时，检查 [BodyFormat](../http_body.py) 对传输头、块长度及请求体的处理。探针由桌宠向自己发送，不经过 QQ 或 AstrBot。
2. **探针通过，实际私聊没有 POST 增量**。检查 NapCat HTTP 客户端的上报地址。只有用户消息时，检查自身消息上报与 `message_sent`。
3. **有 POST，入窗未增加**。404 核对路径和口令，400 查请求体，`ignored` 查事件类型和私聊路由，`profile_mismatch` 查账号对，`empty_message` 查消息 ID 与正文，`503 unconfirmed` 查 UI 队列和确认延迟。
4. **有气泡，缺表情或互动**。先查插件 `/events` 鉴权和 `/interactions` 的版本、能力及账号，再按 [01 的轮次关联规则](conversation.md) 查准备事件和实发正文。仅图片异常时查 [ImageLoader](../media.py) 的失败记录。

`Diagnostics.record` 以本地 `HH:MM:SS` 开头追加 UTF-8 记录。已有文件大于 256,000 字节时先清空再写，写入失败不影响内存快照。重启清零计数，不回读旧记录。界面掩码只显示数字账号末四位。交接时请勿附本机日志、完整 URL 或真实账号。
