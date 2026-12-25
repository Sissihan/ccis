# -*- coding: utf-8 -*-
"""Webhook、计费、证据核验、质检的端到端测试。"""
from __future__ import annotations

import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


class _Receiver(BaseHTTPRequestHandler):
    events: list[dict] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {}
        type(self).events.append({
            "event": self.headers.get("X-CCIS-Event"),
            "signature": self.headers.get("X-CCIS-Signature"),
            "body": payload,
        })
        self.send_response(204)
        self.end_headers()

    def log_message(self, fmt, *args):
        pass


def _receiver():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Receiver)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_webhook_billing_evidence_qa(monkeypatch):
    monkeypatch.setenv("CCIS_ADMIN_PASSWORD", "test-admin-pass")
    monkeypatch.setenv("CCIS_CS_PASSWORD", "test-cs-pass")
    monkeypatch.setenv("CCIS_COMPLAINT_RATE_LIMIT", "20")
    _Receiver.events = []
    server = _receiver()
    try:
        with tempfile.TemporaryDirectory() as d:
            app = create_app(Path(d) / "extensions.db")
            client = TestClient(app)
            r = client.post("/api/admin/login", json={"username": "admin", "password": "test-admin-pass"})
            assert r.status_code == 200, r.text
            h = {"Authorization": "Bearer " + r.json()["token"]}

            # 注册 Webhook 接收端
            r = client.post("/api/admin/webhooks", headers=h, json={
                "label": "测试接收端",
                "url": f"http://127.0.0.1:{server.server_address[1]}/ccis",
                "events": ["complaint.created", "ticket.created", "evidence.verified", "qa.flagged"],
            })
            assert r.status_code == 200, r.text
            endpoint = r.json()["item"]
            assert endpoint["secret"].startswith("whsec_")

            # 创建投诉 -> 自动证据核验 + 出站事件
            r = client.post("/api/complaints", json={
                "number": "2006", "category": "fraud",
                "description": "连续接到冒充客服的退款电话，对方要求提供短信验证码并加微信。",
                "evidence_text": "2026-12-03 10:20 来电，通话 3 分钟，已录音并保留短信。",
                "contact": "13800003333", "consent": True,
            })
            assert r.status_code == 200, r.text
            complaint = r.json()
            ticket_no = complaint["ticket_no"]
            assert complaint["evidence_check"]["score"] >= 60

            detail = client.get(f"/api/admin/tickets/{ticket_no}", headers=h).json()["item"]
            assert detail["evidence_check"]["engine"] == "rule-v1"
            assert detail["evidence_check"]["status"] in ("PASS", "WARN")

            r = client.post("/api/admin/webhooks/dispatch", headers=h)
            assert r.status_code == 200, r.text
            dispatch = r.json()
            assert dispatch["success"] >= 2
            got = [e for e in _Receiver.events if e["body"].get("event") in ("complaint.created", "ticket.created")]
            assert got, _Receiver.events
            assert all(e["signature"].startswith("sha256=") for e in got)

            # 计费：投诉计量、套餐、账单
            summary = client.get("/api/admin/billing/summary", headers=h).json()["summary"]
            assert summary["usage"].get("complaint", 0) >= 1
            r = client.put("/api/admin/billing/plan", headers=h, json={
                "name": "测试套餐", "monthly_fee": 10, "included_units": 0, "overage_price": 1,
            })
            assert r.status_code == 200, r.text
            summary = client.get("/api/admin/billing/summary", headers=h).json()["summary"]
            assert summary["estimated_amount"] > 10
            r = client.post("/api/admin/billing/invoices/generate", headers=h)
            assert r.status_code == 200, r.text
            invoice = r.json()["invoice"]
            assert invoice["status"] == "ISSUED"
            assert client.post(f"/api/admin/billing/invoices/{invoice['invoice_id']}/pay", headers=h).status_code == 200

            # 处理工单 -> 自动质检
            r = client.post(f"/api/admin/tickets/{ticket_no}/resolve", headers=h, json={
                "decision": "maintain", "note": "已核验录音与短信，维持拦截并记录处置依据",
            })
            assert r.status_code == 200, r.text
            assert r.json()["item"]["qa_review"]["reviewer"] == "rule-v1"
            qa = client.get("/api/admin/qa", headers=h).json()["items"]
            assert any(x["ticket_no"] == ticket_no for x in qa)

            # 重跑核验与质检
            assert client.post(f"/api/admin/tickets/{ticket_no}/verify", headers=h).status_code == 200
            assert client.post(f"/api/admin/qa/{ticket_no}/run", headers=h).status_code == 200

            # 开放 API 计费视图
            key_text = (Path(d) / "openapi-key.txt").read_text(encoding="utf-8")
            import re
            api_key = re.search(r"X-API-Key: (\S+)", key_text).group(1)
            r = client.get("/openapi/v1/billing/usage", headers={"X-API-Key": api_key})
            assert r.status_code == 200, r.text
            assert "summary" in r.json()
    finally:
        server.shutdown()
        server.server_close()
