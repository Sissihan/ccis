# -*- coding: utf-8 -*-
"""对真实本地服务跑一遍 5 分钟演示流程。"""
from __future__ import annotations

import hashlib
import os
import time

import httpx

BASE = os.getenv("CCIS_BASE", "http://127.0.0.1:8000")
c = httpx.Client(base_url=BASE, timeout=20)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def post(path, body=None):
    r = c.post(path, json=body)
    r.raise_for_status()
    return r.json()


def get(path):
    r = c.get(path)
    r.raise_for_status()
    return r.json()


print("reset:", post("/api/demo/reset"))
now = int(time.time())
session = f"sess_flow_{now}"
tokens = [{"token_digest": digest(f"flow-{now}-{i}"), "issued_at": now} for i in range(20)]
reg = post("/api/tokens/register", {"session_id": session, "tokens": tokens})
print("register:", reg)

regions = ["枣庄", "济南", "青岛", "烟台", "潍坊", "临沂"]
for i in range(6):
    res = post("/api/report", {
        "number": "2001", "mark_type": "fraud", "time_window": f"T{i + 1}",
        "token_digest": tokens[i]["token_digest"], "origin_region": regions[i],
        "origin_carrier": "移动",
    })
    ns = res["number_state"]
    print(f"report {i + 1}: counted={res['counted']} state={ns['state']} ind={ns['independent_count']} rep={ns['reputation']}")

before = get("/api/query/2001")
print("before:", {k: before[k] for k in ("state", "reputation", "independent_count", "version")})
call1 = post("/api/call", {"caller": "2001", "callee": "1000"})
print("call1:", call1["decision"], call1["sip_code"], call1["reason"])
print("cache:", get("/api/node/cache")["cache"])
appeal = post("/api/appeal", {"number": "2001", "reason": "演示申诉成立"})
print("appeal:", appeal["version"], appeal["state"], appeal["node"])
print("call2:", post("/api/call", {"caller": "2001", "callee": "1000"})["decision"])
dup = post("/api/report", {
    "number": "2001", "mark_type": "fraud", "time_window": "T1",
    "token_digest": tokens[0]["token_digest"], "origin_region": "枣庄",
    "origin_carrier": "移动",
})
print("cooldown re-report:", dup["counted"], dup["reason"])
after = get("/api/query/2001")
print("after:", {k: after[k] for k in ("state", "independent_count", "version", "cooldown_remaining", "consumed_digest_count")})
print("audit:", post("/api/node/audit"))
print("dashboard counts:", get("/api/dashboard")["state_counts"])
print("experiments rows:", len(get("/api/experiments")["rows"]))
