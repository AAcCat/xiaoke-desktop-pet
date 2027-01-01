# Windows x64 便携版 · r21.2

完整解压到有写权限的固定目录，双击 **Xiaoke.exe**。可在桌面创建快捷方式。请保留整个 Xiaoke 目录，内含图像、运行库和命令行助手。桌宠本身无需另装 Python。QQ 模式仍需单独配置 AstrBot、桥接插件和 NapCat。

## 接入和更新

从 r21.1 升级时，请先退出小克，备份旧目录，再完整解压 `Xiaoke-r21.2-Windows-x64.zip`。按下方说明迁移个人配置。原有掉线监控账号可以沿用。升级后，右键打开「掉线监控 → 添加账号」，点击账号名称、端口、HTTP Token 或机器人 QQ 输入框即可填写。已安装的 v0.11.2 桥接插件无需重装。

- 启动前可在便携版目录打开 PowerShell，执行 `.\XiaokeAgent.exe --self-test`。它在临时目录检查界面、图片解析和接入命令，不会向真实会话发消息。出现 OK 后再双击 `Xiaoke.exe`。
- 想先看效果，可在解压目录运行 `.\Xiaoke.exe --preview`，不会启动真实接收器。
- 首次正式启动时选择模式。Claude Code 和反重力使用项目配对。Codex 等其他应用请复制通用接入词。便携版的命令由 `XiaokeAgent.exe` 处理。它只调度随包的三个内建模块，修改同名脚本后需重新构建。
- 旧钩子保存了原程序的绝对路径。切换到便携版前，请用原版移除相关项目钩子、桌面兼容入口、唤醒或侧栏，再退出旧版。在新目录启动后按需重新安装。试用时可以先用独立项目，避免覆盖已有连接。
- 新版本解压到新目录。需要迁移配置时先退出两版并备份，只在自己电脑上复制需要的 `local-settings.json`、`display-settings.json`、`napcat-monitor.json`。这些文件可能含有授权信息，不要随包分发。
- Claude Code 的表情规则须在「连接诊断 → Claude Code → 复制表情提示词」取得，替换全局规则中的旧小克段落。原有规则不会自动更新。

## 从源码启动

下表只适用于 `Xiaoke-r21.2-Source.zip` 解压后含 `desktop.py` 的目录。便携版用户请用[首页的 EXE 命令](../README.md)。源码版需安装带 Tk 的 Python，推荐使用下方已验证的 3.11 环境。可用 `py -3.11 -m tkinter` 检查 Tk 是否正常。

| 要做的事 | 双击源码中的脚本 | 已装 Pillow 的 Python 3.11 也可直接运行 |
| --- | --- | --- |
| 首次配置或正常使用 | `Start-Live.vbs` | `py -3.11 desktop.py --live` |
| 预览模拟对话 | `Preview.cmd` | `py -3.11 desktop.py` |
| 预览动画配置 | `Preview-Animation.cmd` | `py -3.11 desktop.py --animation-preview` |
| 单独看入场和阅读 | `Preview-Reading.cmd` | `py -3.11 desktop.py --reading-preview` |

脚本优先使用 `py -3`，找不到启动器时使用 `python`。未检测到 Pillow 时会尝试通过 pip 安装到 `image_deps`。如果离线或电脑装有多版 Python，建议直接使用装好依赖的解释器。可用 `Install-Image-Support.cmd` 重试安装图像支持。通过 `Start-Live.vbs` 启动失败时查看本地 `startup.log`，提交问题前请先脱敏。

## 只构建 AstrBot 插件

在上述源码目录中打开 PowerShell。此步骤只使用 Python 标准库，无需启动桌宠或安装 PyInstaller。每次指定新的输出目录。

```powershell
$out = Join-Path $env:TEMP ("Xiaoke-plugin-" + [guid]::NewGuid())
py -3.11 -B .\packaging_windows\build.py --plugin-only "$out"
```

脚本打印 `astrbot_plugin_claude_pet-v0.11.2.zip` 的路径。此 ZIP 可直接用于[从文件安装](../astrbot_plugin_claude_pet/README.md#安装插件)。更新插件时请同步核对 `metadata.yaml`、向导版本、资源清单、测试和说明。

## 从源码构建

在 Windows x64 上打开 PowerShell，进入含 `desktop.py` 的源码目录。以下命令使用独立环境和新的输出路径。已验证 CPython 3.11、Pillow 13.0.0 和 PyInstaller 6.22.3。首次安装依赖需要联网。

```powershell
$work = Join-Path $env:TEMP ("Xiaoke-" + [guid]::NewGuid())
py -3.11 -m venv "$work\venv"
$python = "$work\venv\Scripts\python.exe"
& $python -m pip install Pillow==13.0.0 PyInstaller==6.22.3
& $python .\packaging_windows\build.py "$work\dist"
```

构建脚本会在 `dist\Xiaoke` 生成 `Xiaoke.exe`、`XiaokeAgent.exe` 和独立插件 ZIP，复制运行资源，并验证图片、Tk、临时项目的钩子配置和命令行助手。保留便携版中的插件文件夹，桌宠运行时也需要其中的模块。美术文件按 `packaging_windows/asset-paths.txt` 逐项复制。新增或改名时请同步更新清单，使用相对路径和正斜杠。构建前确认源码和清单内容适于公开。只打包新构建的完整 `Xiaoke` 文件夹。

如需从源码运行测试，在安装上方依赖后执行 `& $python -B -m unittest discover -v`。界面测试需要 Windows 图形会话，连接测试需要允许本机回环通信。可选的主动私聊集成测试还需要 AstrBot 和 Proactive Chat，缺少时会跳过。

使用 [PyInstaller 目录模式](https://pyinstaller.org/en/stable/operating-mode.html) 可以直接读取大量动画文件，避免单文件模式启动时解压素材。程序按 [PyInstaller 运行路径](https://pyinstaller.org/en/stable/runtime-information.html) 查找同目录下的资源和助手。构建不包含代码签名、安装向导或自动更新。
