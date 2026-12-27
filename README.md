# 小克桌宠 · r21.1

<img src="art/seated_idle/gemini/idle_0000.webp" alt="小克坐在桌上看书" width="160" align="right">

小克平时坐在桌上看书，偶尔翻页、点脚、打个盹。你发来消息，她会抬头听，等回复时会思考，再带着表情把话说完。可以接 QQ 私聊或本机 Agent，也可以离线看动画。

小克角色美术仅供非商业使用。详见[美术署名与使用许可](#美术署名与使用许可)。

## 先选下载包

| 你想做什么 | 在 Releases 下载 |
| --- | --- |
| 在 Windows x64 上用小克 | **`Xiaoke-r21.1-Windows-x64.zip`**，内含插件 ZIP，无需安装 Python |
| 只安装或升级 AstrBot 桥接插件 | `astrbot_plugin_claude_pet-v0.11.2.zip`，上传给 AstrBot |
| 阅读、修改代码或自己构建 | `Xiaoke-r21.1-Source.zip`，见[源码启动与构建](docs/windows-exe.md#从源码启动) |

## 第一次运行

1. 把 Windows 压缩包**完整解压**到自己能写入的固定目录。打开 `Xiaoke` 文件夹，双击 **`Xiaoke.exe`**。可以给它建一个桌面快捷方式，请保留旁边的 `XiaokeAgent.exe`、运行库、插件目录和素材。
2. 在向导中选择下方一种接入方式。以后想换，在小克身上右键 →「显示设置 → 接入」，完成向导，点「保存设置」并重开桌宠。
3. 按住小克可拖动。右键可查看「最近消息」、调整显示或退出。找不到小克时，单击任务栏通知区域的小克图标。

**只想看动画？** 不用配置账号。关闭已打开的小克，在含 `Xiaoke.exe` 的文件夹中打开 PowerShell，任选一条运行。两个预览均不开启消息接收。

```powershell
.\Xiaoke.exe --preview          # 模拟对话和表情
.\Xiaoke.exe --reading-preview  # 只看入场、阅读和待机
```

### 模式 1 · QQ 私聊

先确认 NapCat 和 AstrBot 已经能在本机通过 OneBot v11 收发私聊。桌宠包附带桥接插件，NapCat 和 AstrBot 需自行安装。

1. 选「AstrBot + NapCat 接入模式」，依次填机器人 QQ 和自己的 QQ。
2. 将向导第 2 步的**完整地址**粘贴到 NapCat 新建的 HTTP 客户端，选择数组格式并开启「上报自身消息」。
3. 在 AstrBot 安装随包的插件 ZIP，按第 3 步填写账号、端口和**口令**。保存并重载插件。详见[小克桌宠桥接的安装、六项配置和排查](astrbot_plugin_claude_pet/README.md)。
4. 完成向导。右键「连接诊断」测试本机接收，确认「互动桥接」显示「桥接插件轮询正常」。用自己的 QQ 私聊机器人，检查下方的提问和上方的回复。

### 模式 2 · 本机 Agent

- **Claude Code 或反重力（AGY）** 选「Agent 应用自由接入模式」，点「继续」。选择应用和可信项目，按提示安装并允许钩子。在目标对话单独发「连接小克」，回到桌宠核对八位编号后确认。反重力若要显示回复，还需授权同步回复。
- **Codex 等其他应用** 在向导复制「其他应用」的接入词，按[手动接入说明](docs/agent-v1.md#其他应用或手动接入)操作。
- 要让回复带表情，可从「连接诊断」复制对应的表情提示词。全局规则可能影响其他对话，添加前请阅读[Agent 配对、权限与撤销](docs/agent-v1.md)。

## 隐私与升级

只转发原始发行包。使用过的文件夹中可能有 `local-settings.json`、`display-settings.json`、`napcat-monitor.json` 和日志，包含账号、口令、配对信息或本机路径。上报地址也含口令。不要公开配置、完整日志或未打码的截图。

升级请先备份个人设置，解压到新目录。已安装 Agent 钩子或侧栏的用户先看[迁移步骤](docs/windows-exe.md)。退出会清空桌宠的本次最近消息，外部应用各自保存的记录由相应应用管理。

## 按需查阅

| 使用小克 | 开发与接入 |
| --- | --- |
| [显示、拖动、气泡和互动](docs/usage.md) | [消息、表情和互动接口](docs/conversation.md) |
| [QQ 接收排查](docs/usage.md#qq-接收排查) · [连接诊断](docs/connection-diagnostics.md) | [副窗口接入](docs/frontend-v1.md) · [OpenAPI](docs/frontend-v1.openapi.json) |
| [图片补取](docs/usage.md#图片) · [NapCat 掉线监控](docs/napcat-monitor.md) | [动画和资源配置](docs/animation.md) · [Windows 构建](docs/windows-exe.md) |

## 美术署名与使用许可

角色设计参考 [ZipZipPipe《大AI和小AI们》](https://www.bilibili.com/video/BV1tE9XBbErS/) 中的 Claude 拟人形象。[小克桌宠项目](https://github.com/AAcCat/xiaoke-desktop-pet)由 AAcCat 发布，改编内容包括坐姿拆层、动作、表情和贴纸。

本包内小克角色的立绘、动画帧、气泡及贴纸等美术改编内容采用[知识共享署名—非商业性使用—相同方式共享 4.0 国际许可协议（CC BY-NC-SA 4.0）](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans)。可以为非商业目的使用、分享和改编这些美术内容。分享时请保留适用的署名、来源和许可链接，说明修改，并按相同方式共享条款分发改编作品。详见[完整许可条款](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode.en)。

此许可限于项目有权授权的美术改编部分，不改变桌宠及插件代码、依赖库的许可。原角色设计和第三方标识的权利归各自权利人。本项目为独立同人创作，未获 Anthropic 官方背书。
