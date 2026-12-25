# -*- coding: utf-8 -*-
"""CCIS 原型端到端冒烟测试。"""
from __future__ import annotations

import hashlib
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_demo_flow():
    with tempfile.TemporaryDirectory() as d:
        app = create_app(Path(d) / "test.db")
        client = TestClient(app)
        assert client.get("/api/health").json()["ok"]
        assert client.get("/").status_code == 200

        session = "sess_test_001"
        now = int(time.time())
        tokens = [{"token_digest": _digest(f"t{i}"), "issued_at": now} for i in range(20)]
        r = client.post("/api/tokens/register", json={"session_id": session, "tokens": tokens})
        assert r.status_code == 200, r.text
        assert r.json()["registered"] == 20

        regions = ["枣庄", "济南", "青岛", "烟台", "潍坊", "临沂"]
        for i in range(6):
            r = client.post("/api/report", json={
                "number": "2001", "mark_type": "fraud", "time_window": f"T{i + 1}",
                "token_digest": tokens[i]["token_digest"], "origin_region": regions[i],
                "origin_carrier": "移动",
            })
            assert r.status_code == 200, r.text

        state = client.get("/api/query/2001").json()
        assert state["state"] == "BLOCKED", state
        assert state["independent_count"] == 6, state
        assert state["version"] == 1

        r = client.post("/api/call", json={"caller": "2001", "callee": "1000"})
        assert r.json()["decision"] == "BLOCK", r.text
        assert r.json()["sip_code"] == 603
        assert "P-Spam-Indicator" in r.json()["sip_header"]
        assert client.get("/api/node/cache").json()["cache"]

        r = client.post("/api/appeal", json={"number": "2001", "reason": "测试申诉"})
        assert r.status_code == 200, r.text
        assert r.json()["version"] == 2
        assert r.json()["state"] == "COOLDOWN"
        assert r.json()["node"]["action"] == "REMOVED"

        r = client.post("/api/call", json={"caller": "2001", "callee": "1000"})
        assert r.json()["decision"] == "ALLOW", r.text

        r = client.post("/api/report", json={
            "number": "2001", "mark_type": "fraud", "time_window": "T1",
            "token_digest": tokens[0]["token_digest"], "origin_region": "枣庄",
            "origin_carrier": "移动",
        })
        assert r.json()["counted"] is False, r.text
        state = client.get("/api/query/2001").json()
        assert state["independent_count"] == 0, state

        r = client.post("/api/node/audit")
        assert r.status_code == 200
        assert r.json()["removed"] == []

        dashboard = client.get("/api/dashboard").json()
        assert dashboard["state_counts"]["COOLDOWN"] == 1
        assert dashboard["tokens"]["pool_total"] == 20

        exp = client.get("/api/experiments").json()
        assert len(exp["rows"]) == 4


def test_duplicate_and_whitelist():
    with tempfile.TemporaryDirectory() as d:
        app = create_app(Path(d) / "test2.db")
        client = TestClient(app)
        session = "sess_test_002"
        token = {"token_digest": _digest("dup"), "issued_at": int(time.time())}
        client.post("/api/tokens/register", json={"session_id": session, "tokens": [token]})
        body = {"number": "2002", "mark_type": "sales", "time_window": "T1",
                "token_digest": token["token_digest"], "origin_region": "枣庄", "origin_carrier": "移动"}
        assert client.post("/api/report", json=body).json()["counted"] is True
        assert client.post("/api/report", json=body).json()["counted"] is False
        assert client.get("/api/query/2002").json()["independent_count"] == 1

        # 2000 在白名单内，即使云端状态不是 NORMAL 也应放行
        r = client.post("/api/call", json={"caller": "2000", "callee": "1000"})
        assert r.json()["decision"] == "ALLOW"
        assert "白名单" in r.json()["reason"]


def test_reputation_decay_degrades_blocked_number():
    with tempfile.TemporaryDirectory() as d:
        db_path = Path(d) / "decay.db"
        app = create_app(db_path)
        client = TestClient(app)
        session = "sess_test_decay"
        now = int(time.time())
        tokens = [{"token_digest": _digest(f"decay-{i}"), "issued_at": now} for i in range(20)]
        assert client.post("/api/tokens/register", json={"session_id": session, "tokens": tokens}).status_code == 200
        regions = ["枣庄", "济南", "青岛", "烟台", "潍坊", "临沂"]
        for i in range(6):
            r = client.post("/api/report", json={
                "number": "2001", "mark_type": "fraud", "time_window": f"T{i + 1}",
                "token_digest": tokens[i]["token_digest"], "origin_region": regions[i],
                "origin_carrier": "移动",
            })
            assert r.status_code == 200, r.text
        blocked = client.get("/api/query/2001").json()
        assert blocked["state"] == "BLOCKED"
        assert blocked["reputation"] <= 40
        assert client.post("/api/call", json={"caller": "2001", "callee": "1000"}).json()["sip_code"] == 603

        import sqlite3
        conn = sqlite3.connect(db_path)
        # 6 次诈骗把信誉分打到约 -80；回拨 70 小时后按每小时 2 分回升，应高于拦截阈值 40。
        conn.execute(
            "UPDATE number_state SET last_update=? WHERE number='2001'",
            (now - 70 * 3600,),
        )
        conn.commit()
        conn.close()

        decayed = client.get("/api/query/2001").json()
        assert decayed["state"] == "SUSPECT", decayed
        assert decayed["version"] == 1
        assert decayed["reputation"] > 40
        assert decayed["independent_count"] == 6
        assert "score=" in decayed["sip_header"]
        assert float(decayed["sip_header"].split("score=")[1].split(";")[0]) > 40

        dashboard = client.get("/api/dashboard").json()
        row = next(item for item in dashboard["numbers"] if item["number"] == "2001")
        assert row["state"] == "SUSPECT"
        assert row["reputation"] > 40

        call = client.post("/api/call", json={"caller": "2001", "callee": "1000"}).json()
        assert call["decision"] == "WARN", call
        assert call["sip_code"] == 180
        assert call["node"]["action"] == "STATE_CLEARED"
        assert client.get("/api/node/cache").json()["cache"] == []

        detail = client.get("/api/numbers/2001").json()
        assert detail["marks"]
        assert all("token_digest" not in mark for mark in detail["marks"])
        assert all(mark.get("token_tail") for mark in detail["marks"])
