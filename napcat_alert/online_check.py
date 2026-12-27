"""Local OneBot account health polling, independent of log monitoring."""
from dataclasses import dataclass, field
import json
from http.client import HTTPException
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

POLL_SECONDS = 20
REMIND_SECONDS = 120


@dataclass(frozen=True)
class Source:
    name: str
    port: int
    token: str = field(default="", repr=False)
    qq: str = ""

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("主动检测账号名称或端口无效")
        if not isinstance(self.token, str) or any(
            ord(char) < 32 or 127 <= ord(char) < 160 or ord(char) > 255 for char in self.token
        ):
            raise ValueError("Token 含 HTTP 请求头不支持的字符")
        if not isinstance(self.qq, str) or (self.qq and not (self.qq.isascii() and self.qq.isdigit())):
            raise ValueError("绑定的机器人 QQ 号须为数字")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CheckError(Exception):
    def __init__(self, state, detail):
        self.state, self.detail = state, detail
        super().__init__(detail)


def request_data(source, action, params=None, *, max_bytes=16_384, timeout=3):
    req = Request(f"http://127.0.0.1:{source.port}/{action}", data=json.dumps(params if params is not None else {}).encode("utf-8"),
                  headers={"Content-Type": "application/json", "Accept": "application/json"})
    if source.token:
        req.add_header("Authorization", "Bearer " + source.token)
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=timeout) as response:
            raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise CheckError("unknown", "OneBot 响应超过本次查询的大小限制")
        reply = json.loads(raw)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise CheckError("settings", "HTTP Token 鉴权失败") from exc
        if exc.code >= 500:
            raise CheckError("unreachable", f"NapCat 返回 HTTP {exc.code}") from exc
        raise CheckError("settings", f"返回 HTTP {exc.code}，请核对 OneBot 端口") from exc
    except (OSError, HTTPException) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, ConnectionRefusedError):
            detail = "连接被拒绝，端口未接受 HTTP 请求"
        elif isinstance(reason, TimeoutError):
            detail = "连接或 HTTP 响应超时"
        else:
            detail = "OneBot HTTP 接口无响应"
        raise CheckError("unreachable", detail) from exc
    except (ValueError, RecursionError) as exc:
        raise CheckError("settings", "返回格式不符，请核对 OneBot 端口") from exc
    data = reply.get("data") if isinstance(reply, dict) and reply.get("retcode") == 0 else None
    if not isinstance(data, dict):
        raise CheckError("unknown", "NapCat 未返回可用的状态数据")
    return data


def query_health(source, target):
    try:
        data = request_data(source, "nc_get_user_status", {"user_id": target}, timeout=10)
    except CheckError as exc:
        return "query_failed", "只读 QQ 查询失败：" + exc.detail
    if type(data.get("status")) is not int:
        return "query_failed", "只读 QQ 查询未返回有效状态"
    return "online", "本地接口可用，QQ 查询成功"


def probe(source, verify_identity=False, target=""):
    try:
        status = request_data(source, "get_status")
        online = status.get("online")
        if verify_identity and source.qq and type(online) is bool:
            try:
                account = str(request_data(source, "get_login_info").get("user_id", ""))
            except CheckError:
                if online is True:
                    raise
            else:
                if account and account != source.qq:
                    return "settings", "此端口返回的 QQ 号与绑定账号不一致"
                if not account and online is True:
                    return "unknown", "暂时无法核对该端口的登录账号"
        if online is False:
            return "offline", "NapCat 返回 online=false"
        if online is not True:
            return "unknown", "NapCat 未能确认账号在线状态"
        if status.get("good") is False:
            return "unhealthy", "NapCat 返回 good=false"
        if target:
            return query_health(source, target)
        return "online", "NapCat 接口报告 online=true · 未启用 QQ 查询"
    except CheckError as exc:
        return exc.state, exc.detail


class Confirmation:
    thresholds = {"query_failed": 3, "online": 1, "offline": 2, "unreachable": 3, "unknown": 3, "unhealthy": 3, "settings": 1}

    def __init__(self):
        self.candidate = None
        self.count = 0
        self.confirmed = None
        self.last_alert = None

    def update(self, sample, now):
        if sample != self.candidate:
            self.candidate, self.count = sample, 0
        self.count += 1
        if self.count < self.thresholds[sample]:
            return False, False
        if sample != self.confirmed:
            self.confirmed = sample
            alert = sample not in ("online", "settings")
            self.last_alert = now if alert else None
            return True, alert
        if sample in ("offline", "query_failed") and now - self.last_alert >= REMIND_SECONDS:
            self.last_alert = now
            return False, True
        return False, False


def start_checks(sources, changes, *, target, stop):
    def watch(source):
        previous_identity = float("-inf")
        state = Confirmation()
        while not stop.is_set():
            now = time.monotonic()
            verify = now - previous_identity >= 300 or state.confirmed != "online"
            sample, detail = probe(source, verify_identity=verify, target=target)
            if verify and sample == "online":
                previous_identity = now
            _, alert = state.update(sample, time.monotonic())
            if state.confirmed != sample:
                detail = "正在复核：" + detail
            if not stop.is_set():
                changes.put((source, state.confirmed or "checking", detail, alert))
            stop.wait(POLL_SECONDS)

    for source in sources:
        threading.Thread(target=watch, args=(source,), daemon=True).start()
