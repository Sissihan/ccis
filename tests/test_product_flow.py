# -*- coding: utf-8 -*-
"""产品化 MVP 端到端测试：登录、投诉、申诉、回滚、客服 API 与角色边界。"""
from __future__ import annotations

import hashlib
import re
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _make_blocked(client: TestClient, number: str) -> list[dict]:
    now = int(time.time())
    tokens = [{"token_digest": _digest(f"prod-{number}-{i}"), "issued_at": now} for i in range(20)]
    r = client.post("/api/tokens/register", json={"session_id": f"sess_{number}_001", "tokens": tokens})
    assert r.status_code == 200, r.text
    regions = ["枣庄", "济南", "青岛", "烟台", "潍坊", "临沂"]
    for i in range(6):
        r = client.post("/api/report", json={
            "number": number, "mark_type": "fraud", "time_window": f"T{i + 1}",
            "token_digest": tokens[i]["token_digest"], "origin_region": regions[i],
            "origin_carrier": "移动",
        })
        assert r.status_code == 200, r.text
    return tokens


def test_product_flow(monkeypatch):
    monkeypatch.setenv("CCIS_ADMIN_PASSWORD", "test-admin-pass")
    monkeypatch.setenv("CCIS_CS_PASSWORD", "test-cs-pass")
    with tempfile.TemporaryDirectory() as d:
        data = Path(d)
        app = create_app(data / "product.db")
        client = TestClient(app)

        # 管理员登录与初始工单
        r = client.post("/api/admin/login", json={"username": "admin", "password": "test-admin-pass"})
        assert r.status_code == 200, r.text
        token = r.json()["token"]
        h = {"Authorization": "Bearer " + token}
        assert client.get("/api/admin/me", headers=h).json()["user"]["role"] == "admin"
        assert len(client.get("/api/admin/tickets", headers=h).json()["items"]) >= 2

        # 手机端投诉 -> 工单
        r = client.post("/api/complaints", json={
            "number": "2003", "category": "harassment", "description": "连续三次在深夜拨打骚扰电话",
            "evidence_text": "2026-12-02 23:10 起连续来电", "contact": "13800001111", "consent": True,
        })
        assert r.status_code == 200, r.text
        complaint = r.json()
        ticket_no = complaint["ticket_no"]
        status = client.get(f"/api/complaints/{ticket_no}")
        assert status.status_code == 200
        assert status.json()["status"] == "NEW"
        assert status.json()["number_masked"] != "2003"

        # 管理员受理并维持
        r = client.post(f"/api/admin/tickets/{ticket_no}/update", headers=h, json={
            "status": "TRIAGED", "note": "已联系投诉人补充材料",
        })
        assert r.status_code == 200, r.text
        r = client.post(f"/api/admin/tickets/{ticket_no}/resolve", headers=h, json={
            "decision": "maintain", "note": "证据不足，先维持观察",
        })
        assert r.status_code == 200, r.text
        assert r.json()["item"]["status"] == "RESOLVED"

        # 生成拦截号码并提交申诉
        _make_blocked(client, "2004")
        state = client.get("/api/query/2004").json()
        assert state["state"] == "BLOCKED"
        r = client.post("/api/call", json={"caller": "2004", "callee": "1000"})
        assert r.json()["decision"] == "BLOCK"
        assert client.get("/api/node/cache").json()["cache"]
        r = client.post("/api/appeals", json={
            "number": "2004", "reason": "号码被他人冒用，已向运营商报案",
            "evidence_text": "报案回执编号待补", "contact": "13900002222", "consent": True,
        })
        assert r.status_code == 200, r.text
        appeal = r.json()

        # 客服角色不能审批申诉
        r = client.post("/api/admin/login", json={"username": "cs", "password": "test-cs-pass"})
        cs_h = {"Authorization": "Bearer " + r.json()["token"]}
        r = client.post(f"/api/admin/appeals/{appeal['appeal_id']}/approve", headers=cs_h, json={"note": "同意"})
        assert r.status_code == 403

        # 管理员通过申诉 -> 版本 +1、COOLDOWN、节点失效
        r = client.post(f"/api/admin/appeals/{appeal['appeal_id']}/approve", headers=h, json={
            "note": "核验通过，回滚", "expected_version": state["version"],
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["version"] == state["version"] + 1
        assert body["state"] == "COOLDOWN"
        assert body["node"]["action"] == "REMOVED"
        assert client.get("/api/query/2004").json()["state"] == "COOLDOWN"

        # 开放 API：客服 Key 可读工单，但不能回滚
        key_text = (data / "openapi-key.txt").read_text(encoding="utf-8")
        api_key = re.search(r"X-API-Key: (\S+)", key_text).group(1)
        kh = {"X-API-Key": api_key}
        assert client.get("/openapi/v1/tickets", headers=kh).status_code == 200
        assert client.get("/openapi/v1/tickets/summary", headers=kh).status_code == 200
        r = client.post(f"/openapi/v1/tickets/{ticket_no}/resolve", headers=kh, json={
            "decision": "rollback", "note": "尝试回滚", "expected_version": 1,
        })
        assert r.status_code == 403

        # 管理员策略更新与审计
        r = client.put("/api/admin/settings", headers=h, json={
            "global_mode": "block_all_suspect", "whitelist": ["1000"], "segment_allow": ["400"],
            "sla_minutes": 240, "complaint_rate_limit": 8, "auto_assign": True,
            "evidence_required": True, "retention_days": 180,
        })
        assert r.status_code == 200, r.text
        assert client.get("/api/admin/settings", headers=h).json()["settings"]["global_mode"] == "block_all_suspect"
        assert client.get("/api/admin/audit", headers=h).json()["items"]
        assert client.get("/api/admin/api-keys", headers=cs_h).status_code == 403


def test_public_rate_limit(monkeypatch):
    monkeypatch.setenv("CCIS_ADMIN_PASSWORD", "test-admin-pass")
    with tempfile.TemporaryDirectory() as d:
        app = create_app(Path(d) / "rate.db")
        client = TestClient(app)
        body = {"number": "2005", "category": "sales", "description": "重复推销电话", "consent": True}
        for _ in range(5):
            assert client.post("/api/complaints", json=body).status_code == 200
        r = client.post("/api/complaints", json=body)
        assert r.status_code == 429, r.text
        assert r.json()["detail"]["code"] == "RATE_LIMITED"
