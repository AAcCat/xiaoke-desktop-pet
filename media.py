"""Load OneBot image segments off the GUI thread."""
import base64
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
import io
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

vendor_dir = Path(__file__).resolve().with_name("image_deps")
if vendor_dir.is_dir():
    sys.path.append(str(vendor_dir))

try:
    from PIL import Image
except ImportError:
    Image = None

MAX_DOWNLOAD = 12 * 1024 * 1024
QQ_SUFFIXES = ("qpic.cn", "qlogo.cn")
QQ_HOSTS = {"multimedia.nt.qq.com.cn", "multimedia.nt.qq.com", "gxh.vip.qq.com"}
FILE_ID = re.compile(r"[A-Za-z0-9_.=+/-]{1,512}")
DECODE_ERRORS = (OSError, ValueError, HTTPException, RecursionError) + (
    (Image.DecompressionBombError,) if Image else ())


@dataclass(frozen=True)
class ImageRef:
    url: str = field(default="", repr=False)
    file: str = field(default="", repr=False)
    file_id: str = field(default="", repr=False)

    @classmethod
    def from_data(cls, data):
        return cls(*(data[key] if isinstance(data.get(key), str) else ""
                     for key in ("url", "file", "file_id")))


@dataclass(frozen=True)
class ImageResult:
    bubble: bytes = field(default=b"", repr=False)
    history: bytes = field(default=b"", repr=False)
    note: str = ""
    native_format: str = ""


class MediaError(ValueError):
    pass


def qq_image_url(value):
    parts = urlsplit(value)
    host = parts.hostname or ""
    on_qq = host in QQ_HOSTS or any(host == s or host.endswith("." + s) for s in QQ_SUFFIXES)
    if not on_qq or parts.scheme not in ("http", "https") or parts.username or parts.password:
        raise MediaError("地址不在 QQ 图片服务范围内")
    if parts.port not in (None, 80 if parts.scheme == "http" else 443):
        raise MediaError("图片地址端口不受支持")
    return parts._replace(scheme="https", netloc=host, fragment="").geturl()


class QQRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, qq_image_url(newurl))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def image_from_cache(value, cache_dir):
    if not cache_dir or not value:
        raise MediaError("NapCat 只返回了本地路径")
    text = value
    if value.startswith("file:"):
        uri = urlsplit(value)
        if uri.netloc or not uri.path:
            raise MediaError("本地图片路径无效")
        text = unquote(uri.path)
        if re.match(r"^/[A-Za-z]:/", text):
            text = text[1:]
    if text.startswith(("//", "\\\\")):
        raise MediaError("仅支持本机图片缓存")
    root = Path(cache_dir).resolve()
    path = Path(text)
    if not path.is_absolute():
        raise MediaError("本地图片路径无效")
    path = path.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise MediaError("图片不在配置的缓存目录内")
    with path.open("rb") as source:
        return bounded_read(source)


def bounded_read(source):
    data = source.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise MediaError("图片超过 12 MB")
    return data


def decode_image(data):
    if Image is None:
        if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
            width, height = (int.from_bytes(data[i:i+4], "big") for i in (16, 20))
            kind = "png"
        elif data.startswith((b"GIF87a", b"GIF89a")):
            width, height = (int.from_bytes(data[i:i+2], "little") for i in (6, 8))
            kind = "gif"
        else:
            raise MediaError("缺少 JPEG／WebP 图片组件")
        if not 0 < width * height <= 18_000_000 or max(width, height) > 8192:
            raise MediaError("图片尺寸过大")
        return ImageResult(data, data, native_format=kind)
    with Image.open(io.BytesIO(data)) as original:
        if original.width * original.height > 18_000_000:
            raise MediaError("图片尺寸过大")
        image = original.convert("RGBA")
    buffers = []
    for limits in ((250, 126), (360, 240)):
        thumb = image.copy()
        thumb.thumbnail(limits, Image.Resampling.LANCZOS)
        output = io.BytesIO()
        thumb.save(output, "PNG")
        buffers.append(output.getvalue())
    return ImageResult(*buffers)


class ImageLoader:
    def __init__(self, api=None, diagnostics=None):
        self.api = api or {}
        self.diagnostics = diagnostics
        self.jobs = OrderedDict()
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="qq-image")

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)

    def load(self, ref):
        if ref in self.jobs:
            self.jobs.move_to_end(ref)
            return self.jobs[ref]
        if len(self.jobs) >= 48:
            completed = next((key for key, job in self.jobs.items() if job.done()), None)
            if completed is None:
                answer = Future()
                answer.set_result(ImageResult(note="图片队列繁忙"))
                return answer
            self.jobs.pop(completed)
        job = self.pool.submit(self._load, ref)
        self.jobs[ref] = job
        return job

    def _source(self, value):
        if value.startswith(("http://", "https://")):
            url = qq_image_url(value)
            opener = build_opener(QQRedirect())
            with opener.open(Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "image/*"}),
                             timeout=4) as response:
                return bounded_read(response)
        if value.startswith("base64://"):
            raw = value[len("base64://"):]
            if len(raw) > MAX_DOWNLOAD * 4 // 3 + 4:
                raise MediaError("图片超过 12 MB")
            return base64.b64decode(raw, validate=True)
        raise MediaError("缺少可用的图片链接")

    def _refresh(self, ref):
        identity = ref.file_id or ref.file
        base = urlsplit(self.api.get("url", ""))
        if base.scheme != "http" or base.hostname != "127.0.0.1" or base.port is None:
            raise MediaError("NapCat 图片 API 地址无效")
        if base.username or base.password or base.query or base.fragment or base.path not in ("", "/"):
            raise MediaError("NapCat 图片 API 地址无效")
        if not identity or not FILE_ID.fullmatch(identity) or identity.startswith("/") or ".." in identity:
            raise MediaError("图片没有可用的文件标识")
        headers = {"Content-Type": "application/json"}
        token = self.api.get("token")
        if token:
            headers["Authorization"] = "Bearer " + token
        request = Request(base.geturl().rstrip("/") + "/get_image",
                          data=json.dumps({"file": identity}).encode(), headers=headers)
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(request, timeout=4) as response:
            payload = json.loads(response.read(MAX_DOWNLOAD * 4 // 3 + 65_536))
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise MediaError("NapCat 未返回可读取的图片")
        for field_name in ("url", "file"):
            value = data.get(field_name)
            if isinstance(value, str) and value.startswith(("https://", "http://", "base64://")):
                try:
                    return decode_image(self._source(value))
                except DECODE_ERRORS:
                    continue
        if isinstance(data.get("base64"), str) and data["base64"]:
            return decode_image(self._source("base64://" + data["base64"]))
        value = data.get("file")
        if isinstance(value, str):
            return decode_image(image_from_cache(value, self.api.get("cache_dir")))
        raise MediaError("NapCat 未返回可读取的图片")

    def _load(self, ref):
        note = "上报中缺少图片下载地址"
        for value in dict.fromkeys((ref.url, ref.file)):
            if not value.startswith(("https://", "http://", "base64://")):
                continue
            try:
                return decode_image(self._source(value))
            except HTTPError as exc:
                note = f"图片服务器返回 HTTP {exc.code}"
            except MediaError as exc:
                note = str(exc)
            except DECODE_ERRORS:
                note = "下载或解析图片失败"
        if self.api.get("url"):
            try:
                return self._refresh(ref)
            except MediaError as exc:
                note = str(exc)
            except DECODE_ERRORS + (TypeError,):
                note = "NapCat 图片 API 获取失败"
        if self.diagnostics:
            self.diagnostics.record("图片未加载 · " + note)
        return ImageResult(note=note)
