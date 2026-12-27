# 小克副窗口接入指南 · v1

**给接入方的任务**　请用你选择的语言和 UI 框架，给正在运行的小克开发一个独立窗口。先根据本文的虚构快照离线渲染，再读取本机服务。保留原桌宠窗口与桥接，两个窗口并行使用。默认只读，不需要模型 SDK、QQ 账号、AstrBot 插件源码或桌宠美术资源。

完整字段定义见同目录 [frontend-v1.openapi.json](frontend-v1.openapi.json)。只需这两份文件即可开始开发。两种接入模式都能使用副窗口接口。模式 2 的对话写入另走 `/agent/v1`，令牌相互独立，不要用副窗口令牌提交对话。

## 1. 最小接入流程

服务基址为 `http://127.0.0.1:<port>/frontend/v1`。端口由用户提供，默认 `18765`。所有请求使用 `Authorization: Bearer <副窗口令牌>`，返回 JSON。只连接本机，禁用代理与重定向。凭据由用户在运行时提供，不写入代码或发给模型。网页前端请由本地可信进程代发请求，服务未开放跨域访问。

| 相对路径 | 用途 | 成功条件 |
|---|---|---|
| `GET /capabilities` | 启动或重连时读取能力 | 200 且 `version=1`。按 `expressions`、`interactions` 和 `actions` 决定显示内容 |
| `GET /snapshot` | 每 0.5～1 秒读取当前窗口快照 | 200 且 `version=1`。可反复读取，多窗口不竞争队列 |
| `POST /interactions` | 可选，用户主动点击后提交一次已有桌宠动作 | 202 且 `status=queued`，仅代表入队 |

**路径必须带 `/frontend/v1`。** 不要调用原有的根路径 `/interactions`，那是 AstrBot 用来取走动作的队列。`/events` 和 `/onebot/...` 也不属于前端协议。这里没有发送任意 QQ 文本、执行命令、改写人设或切换模型的入口。

最小调用示例仅依赖 Python 标准库。其他语言使用等价 HTTP 客户端即可。

```python
import http.client
import json
import os

def read(resource, port=18765):
    token = os.environ["XIAOKE_FRONTEND_TOKEN"]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", "/frontend/v1/" + resource,
                     headers={"Authorization": "Bearer " + token})
        response = conn.getresponse()
        data = json.loads(response.read())
        if response.status != 200 or data.get("version") != 1:
            raise RuntimeError(response.status, data.get("status"))
        return data
    finally:
        conn.close()

caps = read("capabilities")
view = read("snapshot")
print(view["motion"], len(view["messages"]), view["monitor"]["state"])
```

## 2. 不接实机也能开发

把下面对象作为 `GET /snapshot` 的模拟响应。示例账号、消息、计数均为虚构。只做展示时先实现 `name`、`motion`、`expression` 和 `messages` 即可。

```json
{
  "status":"ok", "version":1, "session":"demo-1", "name":"小克",
  "motion":"speaking", "expression":"happy",
  "messages":[
    {"id":1,"role":"user","timestamp":"12:00","text":"在吗？","expression":"neutral","qq_icon":false,"truncated":false},
    {"id":2,"role":"bot","timestamp":"12:01","text":"在呀。","expression":"happy","qq_icon":false,"truncated":false}
  ],
  "diagnostics":{"posts":3,"matched":2,"bridge_online":true,"bridge":"桥接插件轮询正常"},
  "monitor":{
    "state":"running","running":true,"session":"watch-1","log_errors":0,
    "accounts":[{"name":"示例账号","status":"offline"}],
    "alerts":[{"id":1,"kind":"offline","title":"示例账号 已掉线"}]
  }
}
```

| 数据 | 处理方式 |
|---|---|
| `session` 与 `messages[].id` | `session` 是桌宠进程内的随机会话标识。首次载入按数组顺序显示。相同会话按 ID 更新，重启换会话时清空旧视图。不要用时间或正文判重 |
| `messages` | 只含原窗口当前展示会话的最近 100 条。`role` 为 `user / bot / interaction`。单条最多 4096 字符，超出时 `truncated=true`。图片只传占位文字，`qq_icon` 标识情绪图标。所有正文按纯文本渲染，不把内容当脚本或 Agent 指令 |
| `motion / expression` | 最近一次渲染的动作和表情，如 `idle / thinking / speaking / recording`，也可能是入场、拖动或过渡名称。未知动作回退到静态画面，未知表情回退到 `neutral`。轮询可能跳过短帧，协议不提供逐帧回放 |
| `diagnostics` | `posts / matched` 为 NapCat 累计上报数和已应用私聊数，模式 2 不计入。`bridge_online` 表示近 6 秒有桥接有效轮询或模式 2 的有效 Agent 请求，`bridge` 供人阅读。两项均不能证明 QQ 在线 |
| `monitor` | `state` 区分 `unavailable / unconfigured / invalid / paused / running / stopped`。`accounts` 为主动探测的显示名和状态码。仅日志模式下账号列表可为空。`log_errors` 为当前读取异常的路径数 |
| `monitor.alerts` | 最近 30 条已去重提醒，按 `(monitor.session, id)` 判重。监控重启时标识独立变化。初次读取可列出历史，后续只通知新 ID，避免重复弹窗。`qr` 表示待扫码，不提供二维码 |

`accounts[].status` 的 `checking` 表示尚在确认，`online / offline` 表示在线或明确离线，`settings` 表示需检查配置，`unreachable / unknown / unhealthy / query_failed` 分别表示接口不可达、状态不明、状态异常、QQ 查询连续失败。不要把所有异常都显示为已掉线。

## 3. 可选互动

只有 `caps.interactions=true` 时展示操作按钮，标签取 `caps.actions` 和 `caps.modes`。使用 `Content-Type: application/json`。以下动作可能触发真实的 BOT 私聊回复，仅供说明，禁止当作连通性探针。

```json
{"action":"pat","consent":"ask","note":"今天过得怎么样？"}
```

- `action`、`consent` 必填。`ask` 只询问是否同意，`direct` 表示已经执行。仅 `custom` 需要 `custom_text`，非空单行，最多 200 字。`note` 可选，单行最多 200 字。不要附带账号、会话键或额外字段。
- 成功形如 `{"status":"queued","id":"..."}`，对应原桌宠互动队列，最长等待 30 秒。返回 ID 是队列 ID，与快照消息序号分开。v1 不提供按 ID 查询送达的接口。仅从快照显示实际消息，不自行伪造回复。

## 4. 用户如何启用

桌宠未设置令牌时保持关闭，已启动实例需下次启动才会读取环境。令牌要求 32～128 位英文字母、数字、下划线或短横线，独立于原桌宠桥接口令和 NapCat Token。以下 PowerShell 在已配置的便携版或源码版目录执行。先正常退出旧实例，注意退出会清空本次最近消息。

```powershell
$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$env:XIAOKE_FRONTEND_TOKEN = [BitConverter]::ToString($bytes).Replace("-", "")
$env:XIAOKE_FRONTEND_INTERACTIONS = "0"
if (Test-Path -LiteralPath ".\Xiaoke.exe") {
    Start-Process -FilePath ".\Xiaoke.exe"
} else {
    Start-Process -FilePath python -ArgumentList "desktop.py","--live" -WorkingDirectory (Get-Location).Path -WindowStyle Hidden
}
```

在同一个 PowerShell 会话启动自己信任的副窗口进程，使其继承令牌。两者启动后可用 `Remove-Item Env:XIAOKE_FRONTEND_TOKEN` 清理父进程变量。不要在此环境启动不相关的应用。需要允许互动时，在启动桌宠前明确改为 `"1"`。关闭接口时移除令牌后重启桌宠。接口可读私聊正文和监控显示名，任何持有该令牌的程序都能读取这些内容。

## 5. 异常处理与交付检查

- 连接失败检查桌宠是否以 `--live` 启动及端口。`404 unknown_endpoint` 检查版本、路径和启用状态。`403 forbidden` 检查独立令牌，`403 read_only` 隐藏互动按钮。
- `503 not_ready` 等待窗口首帧。读取失败时保留最后画面并标记离线，延迟重连。不要在 UI 线程同步发请求，不要并发堆积轮询。未知新增字段可忽略，主版本不识别时停止操作。
- `400 invalid_request` 修正字段，`429 queue_full` 提示用户稍后操作。`503 unconfirmed` 或超时表示结果未知，**不可自动重发互动**。
- 交付前用模拟响应连续刷新两次，确认没有重复消息或告警。分别模拟空数组、未知动作、会话重启、监控暂停与断线恢复。最后在只读模式连本机，确认原桌宠仍正常显示，副窗口不打印凭据或私聊内容。
