"""Read the two HTTP/1.1 request body formats supported by the local listener."""
from dataclasses import dataclass
from io import BytesIO
import gzip
import json
import re
import zlib

MAX_BODY = 1_048_576


class BodyError(ValueError):
    pass


@dataclass
class BodyFormat:
    length: str
    transfer: str
    encoding: str
    content_type: str

    @classmethod
    def inspect(cls, headers):
        lengths = headers.get_all("Content-Length", [])
        raw_length = lengths[0].strip() if len(lengths) == 1 else ""
        if lengths:
            length = raw_length if re.fullmatch(r"[0-9]{1,10}", raw_length) else "无效"
        else:
            length = "无"
        transfer = ",".join(headers.get_all("Transfer-Encoding", [])).lower().strip()
        encoding = ",".join(headers.get_all("Content-Encoding", [])).lower().strip()
        media = headers.get_content_type() if "Content-Type" in headers else "无"
        if media not in {"application/json", "text/plain", "application/x-www-form-urlencoded", "无"}:
            media = "其他"
        return cls(length, transfer if transfer in {"", "chunked"} else "其他",
                   encoding if encoding in {"", "identity", "gzip"} else "其他", media)

    def describe(self):
        return (f"Content-Length={self.length} · Transfer-Encoding={self.transfer or '无'}"
                f" · Content-Encoding={self.encoding or '无'} · Content-Type={self.content_type}")

    def read_json(self, stream):
        body = self.read(stream)
        if self.encoding == "gzip":
            try:
                with gzip.GzipFile(fileobj=BytesIO(body)) as compressed:
                    body = compressed.read(MAX_BODY + 1)
            except (OSError, EOFError, zlib.error) as exc:
                raise BodyError("gzip 请求体解压失败") from exc
            if len(body) > MAX_BODY:
                raise BodyError("解压后请求体超过 1 MiB")
        elif self.encoding not in ("", "identity"):
            raise BodyError("不支持的 Content-Encoding")
        if not body:
            raise BodyError("请求体为空")
        try:
            event = json.loads(body)
        except json.JSONDecodeError as exc:
            raise BodyError(f"请求体不是 JSON（字符位置 {exc.pos}，读取 {len(body)} 字节）") from exc
        except (UnicodeError, RecursionError, ValueError) as exc:
            raise BodyError("请求体的 JSON 编码或结构不受支持") from exc
        if not isinstance(event, dict):
            raise BodyError("JSON 顶层不是对象")
        return event

    def read(self, stream):
        if self.transfer == "chunked":
            if self.length != "无":
                raise BodyError("同时收到 Content-Length 和 Transfer-Encoding")
            return self.read_chunks(stream)
        if self.transfer != "":
            raise BodyError("不支持的 Transfer-Encoding")
        if self.length == "无":
            raise BodyError("缺少 Content-Length 或 Transfer-Encoding")
        if self.length == "无效":
            raise BodyError("Content-Length 无效")
        length = int(self.length)
        if length > MAX_BODY:
            raise BodyError("请求体超过 1 MiB")
        body = stream.read(length)
        if len(body) != length:
            raise BodyError("请求体比 Content-Length 短")
        return body

    @staticmethod
    def read_chunks(stream):
        body = bytearray()
        for _ in range(4096):
            line = stream.readline(1025)
            size, _, _ = line[:-2].partition(b";")
            if len(line) > 1024 or not line.endswith(b"\r\n") or not re.fullmatch(rb"[0-9A-Fa-f]{1,10}", size):
                raise BodyError("分块长度行无效")
            length = int(size, 16)
            if length == 0:
                for _ in range(32):
                    trailer = stream.readline(2049)
                    if trailer == b"\r\n":
                        return bytes(body)
                    if len(trailer) > 2048 or not trailer.endswith(b"\r\n"):
                        break
                raise BodyError("分块结尾未正确结束")
            if len(body) + length > MAX_BODY:
                raise BodyError("分块请求体超过 1 MiB")
            data = stream.read(length)
            if len(data) != length or stream.read(2) != b"\r\n":
                raise BodyError("分块数据不完整")
            body.extend(data)
        raise BodyError("分块数量超过限制")
