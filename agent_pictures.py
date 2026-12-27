"""Local Agent expression pictures. Only the bundled PNG names are addressable."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
STYLES = {"bubble": "气泡表情", "sticker": "小克贴纸"}
MOODS = {"happy": "开心", "embarrassed": "害羞", "annoyed": "嫌弃", "angry": "生气",
         "scared": "害怕", "sad": "难过", "surprised": "惊讶", "confused": "疑惑"}
PREFIX = "/xiaoke-emotes/"
ROUTES = {f"{PREFIX}{name}.png": name for name in MOODS}


def picture_path(style, name):
    if style not in STYLES or name not in MOODS:
        raise ValueError("未知表情图片")
    folder = "art/agent_bubbles" if style == "bubble" else "astrbot_plugin_claude_pet/emotion_icons"
    return ROOT / folder / (name + ".png")


@lru_cache(maxsize=16)
def png_bytes(style, name):
    path = picture_path(style, name)
    if path.resolve() != path or path.stat().st_size > 512 * 1024:
        raise ValueError("表情文件无效")
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("表情图片格式无效")
    if style == "sticker":
        return data

    # 仅缩放 Agent 的气泡响应，设置预览仍通过 picture_path 读取原图。
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return data  # 与桌宠无 Pillow 时的 PNG 回退保持一致。
    with Image.open(BytesIO(data)) as source:
        bubble = ImageOps.pad(source.convert("RGBA"), (40, 40),
                              method=Image.Resampling.LANCZOS, color=(0, 0, 0, 0))
    output = BytesIO()
    bubble.save(output, format="PNG")
    return output.getvalue()


def serve(handler):
    """An unauthenticated read of a fixed local image, never a file or URL lookup."""
    if handler.headers.get_all("Host") != [f"127.0.0.1:{handler.server.server_port}"]:
        return handler.reply(404, "unknown_endpoint")
    name = ROUTES.get(handler.path)
    if name is None:
        return handler.reply(404, "unknown_endpoint")
    try:
        data = png_bytes(handler.server.picture_style, name)
    except (OSError, ValueError):
        return handler.reply(404, "missing_picture")
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "image/png")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
    except OSError:
        pass


def urls(port):
    return {f"http://127.0.0.1:{port}{path}": name for path, name in ROUTES.items()}


_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_IMAGE = re.compile(r" {0,3}!\[[^\[\]\r\n]*\]\(([^()\s]+)\)(?![\[(])")


def _picture_mood(match, allowed):
    if not match:
        return None
    address = match[1]
    if address.startswith("<") and address.endswith(">"):
        address = address[1:-1]
    return allowed.get(address)


def extract_picture(text, allowed):
    """提取开头的白名单图片，兼容旧版末尾独行图。失败时原样返回。"""
    unchanged = (text, None)
    if not text or len(text) > 8192 or not allowed:
        return unchanged

    # 跳过前导空行，保留首个非空行的缩进以排除缩进代码块。
    first = re.match(r"(?:[ \t]*[\r\n])*", text).end()
    head = _IMAGE.match(text, first)
    emotion = _picture_mood(head, allowed)
    if emotion:
        body = text[head.end():].lstrip(" \t").lstrip("\r\n")
        return (body if body.strip() else ""), emotion

    content = text.rstrip(" \t\r\n")
    start = max(content.rfind("\n"), content.rfind("\r")) + 1
    emotion = _picture_mood(_IMAGE.fullmatch(content, start), allowed)
    if not emotion:
        return unchanged

    # 从头追踪围栏，避免未闭合代码块中的尾图触发。
    fence = None
    for line in re.split(r"\r\n?|\n", content[:start]):
        marker = _FENCE.fullmatch(line)
        if not marker:
            continue
        run, rest = marker.groups()
        if fence is None:
            if run[0] == "`" and "`" in rest:
                continue
            fence = run
        elif (run[0] == fence[0] and len(run) >= len(fence)
              and not rest.strip(" \t")):
            fence = None
    if fence is not None:
        return unchanged

    return content[:start].rstrip(" \t\r\n"), emotion
