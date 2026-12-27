# 小克桌宠 · 动画工具与 PSD 母版

**r21.1 · 非商业使用**　这里分开提供制作脚本和可编辑的坐姿母版。若只需运行桌宠，请前往[桌宠主分支](https://github.com/AAcCat/xiaoke-desktop-pet/tree/main)。

| 下载 | 包内内容 | 许可 |
| --- | --- | --- |
| [动画制作工具 ZIP](./Xiaoke-r21.1-Animation-Tools-NC.zip) | 31 份制作脚本及依赖、统一渲染入口、参考像素校验值和使用说明 | [PolyForm Noncommercial 1.0.0](./LICENSE-TOOLS.md) |
| [PSD 母版 ZIP](./Xiaoke-r21.1-Art-Master-NC.zip) | 492 × 492 的分层坐姿 PSD，含 95 条图层记录及母版说明 | [CC BY-NC-SA 4.0](./LICENSE-ART.md) |
| [SHA-256 校验文件](./SHA256SUMS.txt) | 两个下载包的完整性校验值 | |

工具包不含 PSD。母版包不含脚本。两个包都附有对应的许可说明。

## 第一次导出

1. 将两个 ZIP 解压到同一个空目录。打开 `Xiaoke-ArtKit-r21.1`，检查 `坐姿拆分-图层顺序版.psd` 与 `render.py` 位于同一层。
2. 使用 Python 3.11 并安装 `requirements.txt` 中的 NumPy 和 Pillow。工具包内的 `工具说明.md` 提供安装步骤。
3. 在 Windows 上双击 `Xiaoke-Render.cmd`，首次运行会在 `output` 下导出并核对 34 张样图。编辑前请备份原始母版。

在工具目录打开 PowerShell，可以分别导出翻页、入场或八种表情的圆章贴纸。

```powershell
.\Xiaoke-Render.cmd export page
.\Xiaoke-Render.cmd export startup
.\Xiaoke-Render.cmd export stickers
```

运行 `.\Xiaoke-Render.cmd verify` 可从原版母版重新渲染并校验 3,679 帧动画、16 张圆章和 8 张气泡图。完整 PNG 用于制作和核验，请勿直接覆盖桌宠运行目录。

## 署名与非商业使用

角色设计参考 [ZipZipPipe《大AI和小AI们》](https://www.bilibili.com/video/BV1tE9XBbErS/) 中的 Claude 拟人形象。小克桌宠项目由 AAcCat 发布，制作了坐姿拆层、动作、表情和贴纸。

工具软件按 [PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0) 提供。项目有权许可的美术改编按 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans) 提供。分享时请保留适用的署名和许可，说明对美术的修改，并依相同方式共享条款分享改编成果。

本分支的授权仅限上述制作工具及项目美术贡献。桌宠主程序和 AstrBot 插件的许可未改变。原始设计、商标及第三方内容的权利归各自权利人。本项目是独立同人创作，与 Anthropic 无官方隶属或背书关系。
