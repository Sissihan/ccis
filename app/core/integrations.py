# -*- coding: utf-8 -*-
"""Webhook、按量计费、证据核验与工单质检。

边界：证据核验和质检是规则引擎（rule-v1），不是 OCR / 大模型判断；
计费是 usage meter + 账单状态，不接真实支付通道。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.request
from typing import Any

WEBHOOK_EVENTS = [
    "complaint.created", "ticket.created", "ticket.resolved", "appeal.created",
    "appeal.approved", "appeal.rejected", "number.version_changed",
    "node.broadcast_failed", "evidence.verified", "qa.flagged", "billing.invoice.issued",
]
METRIC_LABELS = {
    "api_call": "开放 API 调用", "complaint": "投诉工单", "appeal": "申诉工单",
    "rollback": "号码回滚", "webhook_delivery": "Webhook 投递", "admin_action": "后台操作",
}


def now_ts() -> int:
    return int(time.time())


def _json(value: str | None, default):
    try:
        return json.loads(value or "")
    except (json.JSONDecodeError, TypeError):
        return default


def _month_bounds(now: int | None = None) -> tuple[int, int, str]:
    current = dt.datetime.fromtimestamp(now or now_ts())
    start = dt.datetime(current.year, current.month, 1)
    end = dt.datetime(current.year + (1 if current.month == 12 else 0), 1 if current.month == 12 else current.month + 1, 1)
    return int(start.timestamp()), int(end.timestamp()), start.strftime("%Y%m")


def mask_url(url: str) -> str:
    return url if len(url) <= 72 else url[:64] + "…"


def create_endpoint(
    conn: sqlite3.Connection, label: str, url: str, events: list[str],
    secret: str = "", active: bool = True,
) -> dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        raise ValueError("Webhook URL 必须是 http/https")
    unknown = [e for e in events if e not in WEBHOOK_EVENTS and e != "*"]
    if unknown:
        raise ValueError("不支持的事件：" + "、".join(unknown))
    endpoint_secret = secret.strip() or f"whsec_{secrets.token_urlsafe(24)}"
    now = now_ts()
    conn.execute(
        "INSERT INTO webhook_endpoints(tenant_id, label, url, secret, events_json, active, created_at, updated_at) "
        "VALUES('default', ?, ?, ?, ?, ?, ?, ?)",
        (label[:60], url[:500], endpoint_secret[:128], json.dumps(events or ["*"]), 1 if active else 0, now, now),
    )
    endpoint_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    return {"endpoint_id": endpoint_id, "label": label, "url": url, "events": events or ["*"],
            "active": active, "secret": endpoint_secret}


def list_endpoints(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = []
    for r in conn.execute("SELECT * FROM webhook_endpoints ORDER BY endpoint_id DESC").fetchall():
        d = dict(r)
        d["events"] = _json(d.pop("events_json"), [])
        d["secret_masked"] = d["secret"][:8] + "…" if d.get("secret") else ""
        d.pop("secret", None)
        rows.append(d)
    return rows


def delete_endpoint(conn: sqlite3.Connection, endpoint_id: int) -> None:
    conn.execute("DELETE FROM webhook_endpoints WHERE endpoint_id=?", (endpoint_id,))


def emit_event(conn: sqlite3.Connection, event: str, payload: dict[str, Any]) -> int:
    """把事件写入出站队列；只登记，不阻塞业务请求。"""
    inserted = 0
    now = now_ts()
    for row in conn.execute("SELECT * FROM webhook_endpoints WHERE active=1").fetchall():
        events = _json(row["events_json"], [])
        if "*" not in events and event not in events:
            continue
        conn.execute(
            "INSERT INTO webhook_deliveries(endpoint_id, event, payload_json, status, attempts, "
            "response_code, response_body, next_retry_at, created_at, updated_at) "
            "VALUES(?, ?, ?, 'PENDING', 0, 0, '', ?, ?, ?)",
            (row["endpoint_id"], event, json.dumps(payload, ensure_ascii=False, default=str), now, now, now),
        )
        inserted += 1
    return inserted


def _post(url: str, secret: str, event: str, body: bytes, timeout: int = 8) -> tuple[int, str]:
    signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "CCIS-Webhook/1.0",
            "X-CCIS-Event": event,
            "X-CCIS-Signature": "sha256=" + signature,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read(2000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(1000).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001 - 记录网络错误，不能影响主流程
        return 0, str(exc)[:1000]


def dispatch_pending(conn: sqlite3.Connection, limit: int = 20, timeout: int = 8) -> dict[str, Any]:
    now = now_ts()
    rows = conn.execute(
        "SELECT d.*, e.url, e.secret, e.label FROM webhook_deliveries d "
        "JOIN webhook_endpoints e ON e.endpoint_id=d.endpoint_id "
        "WHERE e.active=1 AND d.status IN ('PENDING','FAILED') AND d.next_retry_at<=? "
        "ORDER BY d.delivery_id ASC LIMIT ?",
        (now, limit),
    ).fetchall()
    result = {"tried": 0, "success": 0, "failed": 0, "items": []}
    for row in rows:
        payload = _json(row["payload_json"], {})
        envelope = {
            "id": f"evt_{row['delivery_id']}", "event": row["event"],
            "created_at": row["created_at"], "data": payload,
        }
        body = json.dumps(envelope, ensure_ascii=False, default=str).encode("utf-8")
        code, response = _post(row["url"], row["secret"], row["event"], body, timeout)
        attempts = int(row["attempts"]) + 1
        ok = 200 <= code < 300
        status = "SUCCESS" if ok else ("DEAD" if attempts >= 5 else "FAILED")
        next_retry = 0 if ok or status == "DEAD" else now + min(300, 10 * (2 ** attempts))
        conn.execute(
            "UPDATE webhook_deliveries SET status=?, attempts=?, response_code=?, response_body=?, "
            "next_retry_at=?, updated_at=? WHERE delivery_id=?",
            (status, attempts, code, response[:1000], next_retry, now_ts(), row["delivery_id"]),
        )
        result["tried"] += 1
        result["success" if ok else "failed"] += 1
        result["items"].append({"delivery_id": row["delivery_id"], "endpoint": row["label"],
                                "event": row["event"], "status": status, "code": code})
    conn.commit()
    return result


def test_endpoint(conn: sqlite3.Connection, endpoint_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM webhook_endpoints WHERE endpoint_id=?", (endpoint_id,)).fetchone()
    if not row:
        raise ValueError("Webhook 端点不存在")
    now = now_ts()
    conn.execute(
        "INSERT INTO webhook_deliveries(endpoint_id, event, payload_json, status, attempts, "
        "response_code, response_body, next_retry_at, created_at, updated_at) "
        "VALUES(?, 'webhook.test', ?, 'PENDING', 0, 0, '', 0, ?, ?)",
        (endpoint_id, json.dumps({"message": "CCIS webhook test", "label": row["label"]}), now, now),
    )
    conn.commit()
    return dispatch_pending(conn, limit=10)


def retry_delivery(conn: sqlite3.Connection, delivery_id: int) -> None:
    conn.execute(
        "UPDATE webhook_deliveries SET status='PENDING', next_retry_at=0, updated_at=? WHERE delivery_id=?",
        (now_ts(), delivery_id),
    )


def list_deliveries(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    rows = []
    for r in conn.execute(
        "SELECT d.*, e.label, e.url FROM webhook_deliveries d LEFT JOIN webhook_endpoints e "
        "ON e.endpoint_id=d.endpoint_id ORDER BY d.delivery_id DESC LIMIT ?", (max(1, min(limit, 200)),)
    ).fetchall():
        d = dict(r)
        d["payload"] = _json(d.pop("payload_json"), {})
        rows.append(d)
    return rows


# ---------------------------------------------------------------------------
# 计费
# ---------------------------------------------------------------------------

def meter_event(conn: sqlite3.Connection, metric: str, quantity: int = 1, ref: str = "") -> None:
    conn.execute(
        "INSERT INTO usage_meter(tenant_id, metric, quantity, ref, occurred_at) VALUES('default', ?, ?, ?, ?)",
        (metric, max(1, quantity), ref[:120], now_ts()),
    )


def active_plan(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM billing_plans WHERE active=1 ORDER BY plan_id DESC LIMIT 1").fetchone()
    if row:
        return dict(row)
    now = now_ts()
    conn.execute(
        "INSERT INTO billing_plans(name, monthly_fee, included_units, overage_price, active, created_at) "
        "VALUES('基础版', 0, 1000, 0.02, 1, ?)", (now,)
    )
    return dict(conn.execute("SELECT * FROM billing_plans WHERE active=1 ORDER BY plan_id DESC LIMIT 1").fetchone())


def billing_summary(conn: sqlite3.Connection, now: int | None = None) -> dict[str, Any]:
    start, end, period = _month_bounds(now)
    plan = active_plan(conn)
    usage = {}
    for row in conn.execute(
        "SELECT metric, SUM(quantity) AS q FROM usage_meter WHERE occurred_at>=? AND occurred_at<? GROUP BY metric",
        (start, end),
    ).fetchall():
        usage[row["metric"]] = int(row["q"] or 0)
    total = sum(usage.values())
    included = int(plan["included_units"])
    overage = max(0, total - included)
    amount = round(float(plan["monthly_fee"]) + overage * float(plan["overage_price"]), 2)
    invoices = [dict(r) for r in conn.execute(
        "SELECT * FROM invoices WHERE period_start=? ORDER BY invoice_id DESC", (start,)
    ).fetchall()]
    for inv in invoices:
        inv["line_items"] = _json(inv.pop("line_items_json"), [])
    return {
        "period": period, "period_start": start, "period_end": end,
        "plan": plan, "usage": usage, "usage_labels": {k: METRIC_LABELS.get(k, k) for k in usage},
        "total_units": total, "included_units": included, "overage_units": overage,
        "estimated_amount": amount, "currency": "CNY", "invoices": invoices,
    }


def update_plan(conn: sqlite3.Connection, name: str, monthly_fee: float, included_units: int, overage_price: float) -> dict[str, Any]:
    conn.execute("UPDATE billing_plans SET active=0 WHERE active=1")
    conn.execute(
        "INSERT INTO billing_plans(name, monthly_fee, included_units, overage_price, active, created_at) "
        "VALUES(?, ?, ?, ?, 1, ?)",
        (name[:60], round(monthly_fee, 2), int(included_units), round(overage_price, 4), now_ts()),
    )
    return active_plan(conn)


def generate_invoice(conn: sqlite3.Connection, now: int | None = None) -> dict[str, Any]:
    summary = billing_summary(conn, now)
    start, end, period = summary["period_start"], summary["period_end"], summary["period"]
    existing = conn.execute(
        "SELECT * FROM invoices WHERE period_start=? AND status!='VOID' ORDER BY invoice_id DESC LIMIT 1",
        (start,),
    ).fetchone()
    if existing:
        inv = dict(existing)
        inv["line_items"] = _json(inv.pop("line_items_json"), [])
        return {"created": False, "invoice": inv}
    invoice_no = f"INV-{period}-{secrets.token_hex(2).upper()}"
    line_items = [
        {"item": "平台月费", "quantity": 1, "unit_price": summary["plan"]["monthly_fee"],
         "amount": summary["plan"]["monthly_fee"]},
        {"item": "超出套餐用量", "quantity": summary["overage_units"],
         "unit_price": summary["plan"]["overage_price"],
         "amount": round(summary["overage_units"] * summary["plan"]["overage_price"], 2)},
    ]
    conn.execute(
        "INSERT INTO invoices(invoice_no, tenant_id, period_start, period_end, amount, status, "
        "line_items_json, created_at, issued_at, paid_at) VALUES(?, 'default', ?, ?, ?, 'ISSUED', ?, ?, ?, 0)",
        (invoice_no, start, end, summary["estimated_amount"], json.dumps(line_items, ensure_ascii=False),
         now_ts(), now_ts()),
    )
    invoice_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    emit_event(conn, "billing.invoice.issued", {
        "invoice_no": invoice_no, "amount": summary["estimated_amount"], "period": period,
        "total_units": summary["total_units"],
    })
    inv = dict(conn.execute("SELECT * FROM invoices WHERE invoice_id=?", (invoice_id,)).fetchone())
    inv["line_items"] = _json(inv.pop("line_items_json"), [])
    return {"created": True, "invoice": inv}


def pay_invoice(conn: sqlite3.Connection, invoice_id: int) -> dict[str, Any]:
    conn.execute("UPDATE invoices SET status='PAID', paid_at=? WHERE invoice_id=?", (now_ts(), invoice_id))
    return dict(conn.execute("SELECT * FROM invoices WHERE invoice_id=?", (invoice_id,)).fetchone())


# ---------------------------------------------------------------------------
# 证据核验（规则版）
# ---------------------------------------------------------------------------

def _find_target(conn: sqlite3.Connection, ticket_no: str):
    ticket = conn.execute("SELECT * FROM tickets WHERE ticket_no=?", (ticket_no,)).fetchone()
    if not ticket:
        return None, None, None
    complaint = conn.execute("SELECT * FROM complaints WHERE complaint_id=?", (ticket["complaint_id"],)).fetchone() if ticket["complaint_id"] else None
    appeal = conn.execute("SELECT * FROM appeals WHERE appeal_id=?", (ticket["appeal_id"],)).fetchone() if ticket["appeal_id"] else None
    return ticket, complaint, appeal


def verify_evidence(conn: sqlite3.Connection, ticket_no: str) -> dict[str, Any]:
    ticket, complaint, appeal = _find_target(conn, ticket_no)
    if ticket is None:
        raise ValueError("工单不存在")
    target_type = "complaint" if complaint else "appeal"
    target_id = int(complaint["complaint_id"] if complaint else appeal["appeal_id"])
    text = ((complaint["description"] + " " + complaint["evidence_text"]) if complaint else
            (appeal["reason"] + " " + appeal["evidence_text"])) or ""
    contact = (complaint["contact"] if complaint else appeal["contact"]) or ""
    number = (complaint["number"] if complaint else appeal["number"]) or ""
    findings = []
    score = 0

    length = len(text.strip())
    if length >= 40:
        score += 25; findings.append({"code": "TEXT_RICH", "level": "PASS", "detail": "描述充分（≥40 字）", "weight": 25})
    elif length >= 15:
        score += 15; findings.append({"code": "TEXT_BASIC", "level": "WARN", "detail": "描述偏短（15–39 字）", "weight": 15})
    else:
        findings.append({"code": "TEXT_THIN", "level": "FAIL", "detail": "描述过短（<15 字）", "weight": 0})

    keywords = ["通话", "来电", "录音", "短信", "验证码", "冒充", "客服", "推销", "报案", "回执", "合同", "冒用", "误拦"]
    hits = [k for k in keywords if k in text]
    if len(hits) >= 3:
        score += 20; findings.append({"code": "SCENE_DETAIL", "level": "PASS", "detail": "场景要素较完整：" + "、".join(hits[:5]), "weight": 20})
    elif hits:
        score += 10; findings.append({"code": "SCENE_BASIC", "level": "WARN", "detail": "场景要素有限：" + "、".join(hits[:3]), "weight": 10})
    else:
        findings.append({"code": "SCENE_NONE", "level": "FAIL", "detail": "未识别到可核验的场景要素", "weight": 0})

    time_hits = re.findall(r"\b\d{1,2}[:：]\d{2}\b|202[0-9]-\d{2}-\d{2}|近[一二三四五六七\d]+[天日]|连续[一二三四五六七八九十\d]+次", text)
    if time_hits:
        score += 15; findings.append({"code": "TIME_MENTION", "level": "PASS", "detail": "包含时间线索：" + "、".join(time_hits[:3]), "weight": 15})
    else:
        findings.append({"code": "TIME_MISSING", "level": "WARN", "detail": "未包含具体时间或频次", "weight": 0})

    if contact and ("@" in contact or re.fullmatch(r"[0-9+\-]{7,20}", contact)):
        score += 10; findings.append({"code": "CONTACT_OK", "level": "PASS", "detail": "联系方式格式可用", "weight": 10})
    else:
        findings.append({"code": "CONTACT_MISSING", "level": "WARN", "detail": "未提供有效联系方式", "weight": 0})

    duplicate_count = conn.execute(
        "SELECT COUNT(*) AS c FROM complaints WHERE number=? AND ticket_no!=?", (number, ticket_no)
    ).fetchone()["c"]
    if duplicate_count >= 2:
        score += 15; findings.append({"code": "CORROBORATED", "level": "PASS", "detail": f"同号码另有 {duplicate_count} 条投诉，可交叉印证", "weight": 15})
    elif duplicate_count == 1:
        score += 8; findings.append({"code": "CORROBORATED_ONE", "level": "WARN", "detail": "同号码另有 1 条投诉", "weight": 8})
    else:
        findings.append({"code": "SINGLE_SOURCE", "level": "WARN", "detail": "当前仅 1 条来源，需人工核验", "weight": 0})

    score = min(100, score)
    status = "PASS" if score >= 70 else ("WARN" if score >= 40 else "FAIL")
    now = now_ts()
    existing = conn.execute("SELECT * FROM evidence_checks WHERE ticket_no=?", (ticket_no,)).fetchone()
    if existing:
        conn.execute(
            "UPDATE evidence_checks SET target_type=?, target_id=?, status=?, score=?, findings_json=?, "
            "engine='rule-v1', updated_at=? WHERE ticket_no=?",
            (target_type, target_id, status, score, json.dumps(findings, ensure_ascii=False), now, ticket_no),
        )
        check_id = existing["check_id"]
    else:
        conn.execute(
            "INSERT INTO evidence_checks(ticket_no, target_type, target_id, status, score, findings_json, "
            "engine, created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, 'rule-v1', ?, ?)",
            (ticket_no, target_type, target_id, status, score, json.dumps(findings, ensure_ascii=False), now, now),
        )
        check_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    result = {"check_id": check_id, "ticket_no": ticket_no, "target_type": target_type,
              "status": status, "score": score, "findings": findings, "engine": "rule-v1"}
    if status == "FAIL":
        emit_event(conn, "evidence.verified", {"ticket_no": ticket_no, "status": status, "score": score})
    return result


def get_evidence_check(conn: sqlite3.Connection, ticket_no: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM evidence_checks WHERE ticket_no=?", (ticket_no,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["findings"] = _json(d.pop("findings_json"), [])
    return d


# ---------------------------------------------------------------------------
# 智能质检（规则版）
# ---------------------------------------------------------------------------

def run_qa(conn: sqlite3.Connection, ticket_no: str) -> dict[str, Any]:
    ticket, complaint, appeal = _find_target(conn, ticket_no)
    if ticket is None:
        raise ValueError("工单不存在")
    dimensions = []
    flags = []
    audit_count = conn.execute(
        "SELECT COUNT(*) AS c FROM audit_log WHERE target=?", (ticket_no,)
    ).fetchone()["c"]

    if int(ticket["closed_at"] or 0) and int(ticket["sla_due_at"] or 0):
        sla_ok = int(ticket["closed_at"]) <= int(ticket["sla_due_at"])
        dimensions.append({"code": "SLA", "label": "SLA 达成", "score": 100 if sla_ok else 40, "weight": 25})
        if not sla_ok:
            flags.append("超时处理")
    else:
        dimensions.append({"code": "SLA", "label": "SLA 达成", "score": 50, "weight": 25})

    evidence = get_evidence_check(conn, ticket_no)
    ev_score = {"PASS": 100, "WARN": 60, "FAIL": 20}.get((evidence or {}).get("status"), 40)
    dimensions.append({"code": "EVIDENCE", "label": "证据核验", "score": ev_score, "weight": 25})
    if ev_score < 60:
        flags.append("证据核验不足")

    note = (ticket["resolution_note"] or "").strip()
    note_score = 100 if len(note) >= 12 else (70 if len(note) >= 5 else 30)
    dimensions.append({"code": "RESOLUTION_NOTE", "label": "处理备注完整度", "score": note_score, "weight": 20})
    if note_score < 70:
        flags.append("处理备注过短")

    dim_audit = 100 if audit_count >= 2 else (60 if audit_count == 1 else 20)
    dimensions.append({"code": "AUDIT", "label": "审计可追溯", "score": dim_audit, "weight": 15})
    if dim_audit < 60:
        flags.append("审计记录不足")

    if complaint:
        status_ok = complaint["status"] in ("RESOLVED", "REJECTED")
    else:
        status_ok = appeal["status"] in ("APPROVED", "REJECTED")
    dimensions.append({"code": "STATE", "label": "状态一致性", "score": 100 if status_ok else 40, "weight": 15})
    if not status_ok:
        flags.append("投诉/申诉状态未闭环")

    score = round(sum(d["score"] * d["weight"] for d in dimensions) / sum(d["weight"] for d in dimensions), 2)
    status = "PASS" if score >= 85 else ("WARN" if score >= 65 else "FAIL")
    now = now_ts()
    existing = conn.execute("SELECT * FROM qa_reviews WHERE ticket_no=?", (ticket_no,)).fetchone()
    if existing:
        conn.execute(
            "UPDATE qa_reviews SET score=?, dimensions_json=?, flags_json=?, status=?, reviewer='rule-v1', "
            "updated_at=? WHERE ticket_no=?",
            (score, json.dumps(dimensions, ensure_ascii=False), json.dumps(flags, ensure_ascii=False),
             status, now, ticket_no),
        )
        review_id = existing["review_id"]
    else:
        conn.execute(
            "INSERT INTO qa_reviews(ticket_no, score, dimensions_json, flags_json, status, reviewer, "
            "created_at, updated_at) VALUES(?, ?, ?, ?, ?, 'rule-v1', ?, ?)",
            (ticket_no, score, json.dumps(dimensions, ensure_ascii=False), json.dumps(flags, ensure_ascii=False),
             status, now, now),
        )
        review_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    if status != "PASS":
        emit_event(conn, "qa.flagged", {"ticket_no": ticket_no, "score": score, "status": status, "flags": flags})
    return {"review_id": review_id, "ticket_no": ticket_no, "score": score, "status": status,
            "dimensions": dimensions, "flags": flags}


def list_qa(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    rows = []
    for r in conn.execute("SELECT * FROM qa_reviews ORDER BY updated_at DESC LIMIT ?", (max(1, min(limit, 200)),)).fetchall():
        d = dict(r)
        d["dimensions"] = _json(d.pop("dimensions_json"), [])
        d["flags"] = _json(d.pop("flags_json"), [])
        rows.append(d)
    return rows


def backfill(conn: sqlite3.Connection) -> None:
    for row in conn.execute("SELECT ticket_no FROM tickets ORDER BY ticket_id").fetchall():
        ticket_no = row["ticket_no"]
        if not conn.execute("SELECT 1 FROM evidence_checks WHERE ticket_no=?", (ticket_no,)).fetchone():
            try:
                verify_evidence(conn, ticket_no)
            except Exception:  # noqa: BLE001 - 启动补齐不能阻断服务
                pass
        ticket = conn.execute("SELECT status FROM tickets WHERE ticket_no=?", (ticket_no,)).fetchone()
        if ticket and ticket["status"] in ("RESOLVED", "REJECTED", "CLOSED") and not conn.execute(
            "SELECT 1 FROM qa_reviews WHERE ticket_no=?", (ticket_no,)
        ).fetchone():
            try:
                run_qa(conn, ticket_no)
            except Exception:  # noqa: BLE001
                pass
    conn.commit()
