# -*- coding: utf-8 -*-
"""把演示数据推进到“2001 已被确认拦截、节点已缓存”的状态，便于截图或现场开讲。"""
from __future__ import annotations

import hashlib
import os
import time

import httpx

BASE = os.getenv("CCIS_BASE", "http://127.0.0.1:8000")
c = httpx.Client(base_url=BASE, timeout=30)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def post(path, body=None):
    r = c.post(path, json=body)
    r.raise_for_status()
    return r.json()


print(post("/api/demo/reset"))
now = int(time.time())
session = f"sess_showcase_{now}"
tokens = [{"token_digest": digest(f"showcase-{now}-{i}"), "issued_at": now} for i in range(20)]
print(post("/api/tokens/register", {"session_id": session, "tokens": tokens}))
regions = ["枣庄", "济南", "青岛", "烟台", "潍坊", "临沂"]
for i in range(6):
    post("/api/report", {
        "number": "2001", "mark_type": "fraud", "time_window": f"T{i + 1}",
        "token_digest": tokens[i]["token_digest"], "origin_region": regions[i],
        "origin_carrier": "移动",
    })
call = post("/api/call", {"caller": "2001", "callee": "1000"})
print("state:", c.get("/api/query/2001").json()["state"], "call:", call["decision"], call["sip_code"])
print("cache:", c.get("/api/node/cache").json()["cache"])
