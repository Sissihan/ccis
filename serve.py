# -*- coding: utf-8 -*-
"""自包含本地运行入口：用标准库 WSGI 服务器桥接 FastAPI ASGI 应用。

当前 Windows 环境的 uvicorn 0.54.0 会在启动时触发原生崩溃
（STATUS_ACCESS_VIOLATION），因此演示默认使用本文件启动，不依赖 uvicorn。
普通环境仍可用 `uvicorn app.main:app` 启动。
"""
from __future__ import annotations

import mimetypes
import os
import sqlite3
import threading
import time
from contextlib import closing
from http import HTTPStatus
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from fastapi.testclient import TestClient

from app.core import confidence, integrations
from app.db import connect
from app.main import app

STATIC_DIR = Path(__file__).resolve().parent / "static"
_client = TestClient(app)
_client_lock = threading.Lock()


def _warm_node_cache() -> None:
    """启动时先复核信誉分衰减，再把仍为确认拦截的号码预置到被叫侧缓存。"""
    with closing(connect(app.state.db_path)) as conn:
        confidence.refresh_all(conn)
        rows = conn.execute(
            "SELECT number, version FROM number_state WHERE state='BLOCKED'"
        ).fetchall()
        warmed = [(str(row["number"]), int(row["version"])) for row in rows]
    for number, version in warmed:
        app.state.node.consult(number, version, "BLOCKED")


def _static_response(path: str) -> tuple[int, list[tuple[str, str]], bytes] | None:
    """直接由 WSGI 层返回静态文件，避免部分 Windows 环境下 FileResponse 卡住。"""
    if path in ("/", "/index.html"):
        target = STATIC_DIR / "index.html"
    elif path in ("/admin.html", "/complaint.html", "/cs.html"):
        target = STATIC_DIR / path.lstrip("/")
    elif path == "/favicon.svg":
        target = STATIC_DIR / "favicon.svg"
    elif path.startswith("/static/"):
        target = STATIC_DIR / path[len("/static/"):]
    else:
        return None
    try:
        target = target.resolve()
        target.relative_to(STATIC_DIR.resolve())
    except (ValueError, OSError):
        return 404, [("Content-Type", "text/plain; charset=utf-8")], b"Not Found"
    if not target.is_file():
        return 404, [("Content-Type", "text/plain; charset=utf-8")], b"Not Found"
    mime, _ = mimetypes.guess_type(str(target))
    body = target.read_bytes()
    return 200, [("Content-Type", mime or "application/octet-stream"), ("Cache-Control", "no-store")], body


def _call_app(environ: dict) -> tuple[int, list[tuple[str, str]], bytes]:
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/") or "/"
    query = environ.get("QUERY_STRING", "")
    body = b""
    if method in ("POST", "PUT", "PATCH"):
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
            if length:
                body = environ["wsgi.input"].read(length)
        except Exception:
            body = b""

    headers = {}
    for key, value in environ.items():
        if key.startswith("HTTP_"):
            headers[key[5:].replace("_", "-")] = str(value)
    if environ.get("CONTENT_TYPE"):
        headers["content-type"] = str(environ["CONTENT_TYPE"])
    if environ.get("CONTENT_LENGTH"):
        headers["content-length"] = str(environ["CONTENT_LENGTH"])

    url = path + (("?" + query) if query else "")
    try:
        with _client_lock:
            response = _client.request(method, url, content=body, headers=headers)
        return response.status_code, list(response.headers.items()), response.content
    except Exception as exc:
        return 500, [("Content-Type", "text/plain; charset=utf-8")], f"CCIS server error: {exc}".encode("utf-8")


def wsgi_app(environ, start_response):
    path = environ.get("PATH_INFO", "/") or "/"
    static = _static_response(path)
    if static is not None:
        status, headers, body = static
    else:
        status, headers, body = _call_app(environ)
    headers = [(k, v) for k, v in headers if k.lower() not in ("content-length", "transfer-encoding")]
    headers.append(("Content-Length", str(len(body))))
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = "OK"
    start_response(f"{status} {phrase}", headers)
    if environ.get("REQUEST_METHOD", "GET").upper() == "HEAD":
        return [b""]
    return [body]


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[CCIS] {self.address_string()} - {fmt % args}", flush=True)


def _webhook_worker() -> None:
    """轻量出站投递线程：每 10 秒扫一次待投递队列，失败按退避重试。"""
    while True:
        try:
            with closing(sqlite3.connect(app.state.db_path)) as conn:
                conn.row_factory = sqlite3.Row
                integrations.dispatch_pending(conn, limit=20, timeout=6)
        except Exception as exc:  # noqa: BLE001 - 后台线程不能拖垮主服务
            print(f"[CCIS] webhook worker: {exc}", flush=True)
        time.sleep(10)


def main() -> None:
    port = int(os.environ.get("CCIS_PORT", "8000"))
    host = os.environ.get("CCIS_HOST", "127.0.0.1")
    _warm_node_cache()
    threading.Thread(target=_webhook_worker, name="ccis-webhook-worker", daemon=True).start()
    with make_server(host, port, wsgi_app, server_class=ThreadingWSGIServer, handler_class=QuietHandler) as httpd:
        print(f"置信铃盾 CCIS 原型已启动：http://{host}:{port}", flush=True)
        print("提示：这是本地演示环境，不是运营商实测。", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
