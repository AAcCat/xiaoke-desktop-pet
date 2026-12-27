# 03 · NapCat 掉线监控

[总览](../README.md) · [01 对话与提示词](conversation.md) · [02 连接诊断](connection-diagnostics.md)

**回答三个问题**　NapCat 是否能响应、登录账号是否在线、是否出现掉线或新扫码信号。Windows 正式模式下由 [PetWindow](../desktop.py) 构造 [Monitor](../napcat_alert/service.py)。监控不向桌宠 `/events` 发事件，不调用模型，也不发送 QQ 消息。

## 在其它项目中使用

接入已有桌宠的副窗口直接读取 [HTTP 快照](frontend-v1.md) 中的 `monitor`，无需重复启动检测。独立运行时，保留 `napcat_alert/` 包内的 `__init__.py`、`service.py`、`config.py`、`monitor.py`、`online_check.py`，使用 Python 3.10+ 标准库即可。关闭弹窗后不加载 Tk、Windows 弹窗和美术资源。

```python
from pathlib import Path
from time import sleep
from napcat_alert.service import Monitor

watcher = Monitor(Path("napcat-monitor.json"), popup=False)
try:
    while True:
        view = watcher.public_snapshot()
        print(view["state"], [a["status"] for a in view["accounts"]])
        # 界面按 (view.get("session"), alert["id"]) 对 view["alerts"] 去重。
        sleep(1)
finally:
    watcher.close()
```

按下节示例替换来源并在本机设置 `enabled=true`。兼容 OneBot 实例可只提供 `get_status`，此时保持 `qq`、`target`、`folders` 为空。支持 `get_login_info` 才填写 `qq`，支持 NapCat 的 `nc_get_user_status` 才填写 `target`。日志识别仍需兼容下述 NapCat 格式。只需单次采样时，可调用 `probe(Source("示例", 3000))`，两个符号均来自 `napcat_alert.online_check`。单次采样不含连续确认和告警去重。

`public_snapshot()` 使用与副窗口相同的状态码，只提供显示名、状态、告警和问题数量。请给账号和目录设置适合展示的别名，避免在名称中写入个人信息。只有原生本机面板使用内部的 `snapshot()` 读取诊断详情。

## 启停与配置

```text
napcat-monitor.json → Monitor.start → MonitorRun.scan_loop
  每个端口的探测线程 → checks 队列 → status[port] ─────────→ MonitorPanel.refresh
  日志 Watch + 扫码 QrCache → Alerts ─┬→ notify → notices → popup_worker
  探测确认的告警 ──────────────────────┘
```

[Config](../napcat_alert/config.py) 的两种输入可以单独使用。下面是**禁用状态的示例**，端口、目录和名称均为示意。`token` 是该实例的 OneBot HTTP Token，与桌宠桥接口令分开管理。

```json
{
  "enabled": false,
  "sources": [{"name":"示例账号","port":3000,"token":"","qq":""}],
  "target": "",
  "folders": {"C:/Example/NapCat/logs":"示例账号"},
  "profiles": {"示例账号":["示例昵称"]}
}
```

| 配置或方法 | 约定 |
|---|---|
| `sources[]` | [Source](../napcat_alert/online_check.py) 要求非空名称、唯一整数端口 1～65535。可选 `qq` 是预期的机器人 QQ，`token` 为空则不发鉴权头 |
| `target` | 可选的只读 QQ 查询对象，所有源共用。与 `source.qq` 用途不同。两者均为空串或 ASCII 数字字符串 |
| `folders` / `profiles` | 日志目录绝对路径 → 别名。显示名 → 匹配词列表，用于名称与头像归一。这里的 `profiles` 不参与聊天会话路由 |
| `Monitor.start / save / close` | 默认启用，有账号或目录才创建运行实例。保存先写临时文件并替换，再通知原实例停止、按新配置启动。关闭面板不等于暂停，退出桌宠会停止检测 |
| `import_config(directory)` | 读取旧版 `status_sources.json`、`folders.json`、`query_target.txt`、`头像匹配.json`。账号和目录均空时报错。面板导入时合并并启用检测，同端口、目录或显示名取导入值，空查询目标保留原值。旧版文件不会被删除 |

## 主动探测接口

[online_check.request_data](../napcat_alert/online_check.py) 向 **NapCat HTTP 服务器** `http://127.0.0.1:<source.port>` 发 JSON POST。可带 `Authorization: Bearer <token>`，禁用代理和重定向。响应不超过 16,384 字节，要求 `retcode=0` 且 `data` 是对象。每个账号独立运行，一轮结束后等待 20 秒。

| 路径与请求体 | 何时调用 | 判断依据 |
|---|---|---|
| `/get_status`　`{}` | 每轮，超时 3 秒 | `data.online` 必须为布尔值。假为 `offline`，缺失或类型错误为 `unknown`。在线但 `good=false` 为 `unhealthy` |
| `/get_login_info`　`{}` | 配了机器人 QQ 且 `online` 为布尔值时按需核验，超时 3 秒。初次、尚未确认在线或上次成功核验已过 300 秒时触发 | 非空 `data.user_id` 与绑定值不符优先报 `settings`。在线却缺少 ID 为 `unknown`。已明确离线时，身份请求失败不掩盖离线状态 |
| `/nc_get_user_status`　`{"user_id":"10002"}` | 前置检查通过且填了 `target`，超时 10 秒 | `data.status` 为整数即查询成功，不要求查询对象在线。请求失败或字段无效统一转为 `query_failed` |

基础请求的 401/403、其他非 5xx HTTP 错误或 JSON 格式错误归入 `settings`，连接失败、超时和 5xx 归入 `unreachable`，响应过大或数据不可用归入 `unknown`。可选 QQ 查询会将这些错误包装为 `query_failed`。

### 连续确认与弹窗

`Confirmation.update(sample, now)` 返回 `(确认状态是否变化, 是否弹窗)`。候选状态一变，连续次数重新计算。复核期显示上一次确认状态或 `checking`，详情以「正在复核」开头。

| 状态 | 连续样本数 | 弹窗规则 |
|---|---:|---|
| `online` 在线、`settings` 需检查配置 | 1 | 不弹窗，查看面板详情 |
| `offline` 已掉线 | 2 | 新确认时提醒，持续异常每隔至少 120 秒再提醒 |
| `query_failed` QQ 查询连续失败 | 3 | 同上，表示查询链路异常，不能直接判定离线 |
| `unreachable` 接口无响应、`unknown` 状态待确认、`unhealthy` 状态异常 | 3 | 新确认时提醒，持续同一状态不定时重复提醒 |

## 日志和扫码输入

[monitor.py](../napcat_alert/monitor.py) 只解析配置目录下的 `.log`、`.txt`。`Watch` 启动时跳过已有内容，后续读取新增完整行，先尝试 UTF-8，再用 GB18030。主循环每轮结束等待 0.7 秒。

| 生产者 | 输出 | 处理 |
|---|---|---|
| `event(line, fallback)` → `Watch.scan()` | 解析日志头和可选账号名，输出 `(folder, name, kind)` | `False` 表示踢下线、下线通知或离线状态，`True` 表示恢复在线，`"qr"` 表示日志报告二维码已保存。其它行跳过 |
| `QrCache.scan()` | 仅对名为 `logs` 的目录，返回同级 `cache/qrcode.png` 有非空新写入的目录 | 比较修改时间、大小和文件标识，忽略启动前残留文件。等 3 秒让同时到达的登录日志补全账号或取消提醒 |
| `Alerts.handle` | `None` 或通知四元组 | 按目录与显示名去重。在线记录清除此键，连续扫码间隔 120 秒，其它重复间隔 15 秒。服务层对同标题「已掉线」再跨来源去重 45 秒 |

日志告警可先于主动探测触发。日志事件不会直接改写 `status[port]`，因此看到弹窗时，面板可能仍在复核。只有日志目录也可收到提醒。

## 内部消费接口

- `start_checks` 向队列写入 `(source, confirmed_or_checking, detail, alert)`。`MonitorRun.snapshot()` 返回 `(status.copy(), latest, log_errors)`。`status` 以整数端口为键，值为 `(中文状态, 详情)`。`latest` 是最近提醒或中断说明，`log_errors` 是当前问题路径数。
- [MonitorPanel.refresh](../napcat_alert/panel.py) 每 550 毫秒取快照。运行实例不存在时区分「已暂停」和「未运行」。扫描线程异常中断时，查看面板提示并暂停后重新启用。
- [popup_worker](../napcat_alert/popup.py) 消费 `(详情, 标题, 头像键, 是否测试)`。正式通知队列容量 30，满时移除最旧条目。「测试弹窗」走独立队列，只检查显示效果，不证明账号健康。
