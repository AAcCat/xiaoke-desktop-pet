"""Standalone fixed-length and chunked probes for compatible loopback receivers."""
import json
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def probe_receiver(url, *, timeout=0.8):
    """Only use with endpoints implementing deskpet_local_probe. Never follow redirects."""
    base = urlsplit(url)
    if (base.scheme != "http" or base.hostname != "127.0.0.1" or not base.port
            or base.username or base.password or base.query or base.fragment):
        raise ValueError("请使用本机接收器的完整上报地址")
    payload = b'{"post_type":"deskpet_local_probe"}'
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    results = {}
    for kind, body in (("fixed", payload), ("chunked", (payload[:12], payload[12:]))):
        request = Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with opener.open(request, timeout=timeout) as response:
                data = json.loads(response.read(16384))
            results[kind] = isinstance(data, dict) and data.get("status") == "probe_ok"
        except (OSError, HTTPException, ValueError, RecursionError):
            results[kind] = False
    return results
