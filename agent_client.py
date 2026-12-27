"""Local Agent adapter: --check, --take, or one UTF-8 event on stdin."""
import argparse
import http.client
import json
from pathlib import Path
import sys


def request(folder, operation, body=None):
    settings = json.loads((folder / "local-settings.json").read_text(encoding="utf-8-sig"))
    if not isinstance(settings, dict):
        raise ValueError
    if settings.get("access_mode") != "agent":
        return {"status": "agent_mode_required"}
    token = settings["agent_token"]
    port = settings["port"]
    if (type(port) is not int or not 1 <= port <= 65535 or not isinstance(token, str)
            or len(token) < 32 or not token.isascii() or not token.isprintable() or " " in token
            or token == settings.get("secret")):
        raise ValueError
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET" if body is None else "POST", "/agent/v1/" + operation,
                     body=None if body is None else json.dumps(body).encode("utf-8"),
                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError
        result = json.loads(data)
        if not isinstance(result, dict) or not isinstance(result.get("status"), str):
            raise ValueError
        return result
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="小克桌宠 · 本机 Agent 接入")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--check", action="store_true", help="检查连接，不发送消息")
    options.add_argument("--take", action="store_true", help="取走待处理桌宠互动，仅供一个已授权的适配器使用")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    try:
        if args.check:
            result = request(folder, "capabilities")
        elif args.take:
            result = request(folder, "interactions", {})
        else:
            body = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
            if not isinstance(body, dict):
                raise ValueError
            result = request(folder, "events", body)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, http.client.HTTPException):
        result = {"status": "check_input_or_connection"}
    print(json.dumps(result))
    return 0 if result.get("status") in ("ok", "applied", "duplicate") else 1


if __name__ == "__main__":
    raise SystemExit(main())
