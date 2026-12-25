# -*- coding: utf-8 -*-
"""投诉、申诉、工单、审计等产品化业务逻辑。"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
import time
from typing import Any

from fastapi import HTTPException

from app.core import confidence, integrations
from app.db import get_setting

CATEGORY_LABELS = {
    "fraud": "诈骗", "sales": "推销", "one_ring": "响一声",
    "harassment": "骚扰", "other": "其他",
}
STATUS_LABELS = {
    "NEW": "待受理", "TRIAGED": "已受理", "INVESTIGATING": "调查中",
    "RESOLVED": "已处理", "REJECTED": "已驳回", "CLOSED": "已关闭",
}
TICKET_STATUS_LABELS = {
    "OPEN": "待受理", "TRIAGED": "已受理", "INVESTIGATING": "调查中",
    "RESOLVED": "已处理", "REJECTED": "已驳回", "CLOSED": "已关闭",
}
APPEAL_STATUS_LABELS = {
    "SUBMITTED": "待复核", "REVIEWING": "复核中",
    "APPROVED": "已通过", "REJECTED": "已驳回",
}
NUMBER_RE = re.compile(r"^[0-9+\-]{3,32}$")


def now_ts() -> int:
    return int(time.time())


def _bad(code: str, message: str, status_code: int = 400) -> None:
    raise HTTPException(status_code=status_code, detail={"code": code, "message": message})


def audit(
    conn: sqlite3.Connection, actor: str, actor_role: str, action: str, target: str = "",
    detail: dict | None = None, ip: str = "",
) -> None:
    conn.execute(
        "INSERT INTO audit_log(tenant_id, actor, actor_role, action, target, detail_json, ip, created_at) "
        "VALUES('default', ?, ?, ?, ?, ?, ?, ?)",
        (actor, actor_role, action, target, json.dumps(detail or {}, ensure_ascii=False), ip, now_ts()),
    )


def check_rate_limit(
    conn: sqlite3.Connection, bucket: str, ip_hash_value: str, action: str, limit: int, window: int = 3600
) -> None:
    since = now_ts() - window
    conn.execute("DELETE FROM request_log WHERE created_at < ?", (now_ts() - 86400,))
    count = conn.execute(
        "SELECT COUNT(*) AS c FROM request_log WHERE bucket=? AND ip_hash=? AND action=? AND created_at>=?",
        (bucket, ip_hash_value, action, since),
    ).fetchone()["c"]
    if count >= limit:
        _bad("RATE_LIMITED", "提交过于频繁，请稍后再试", 429)
    conn.execute(
        "INSERT INTO request_log(bucket, ip_hash, action, created_at) VALUES(?, ?, ?, ?)",
        (bucket, ip_hash_value, action, now_ts()),
    )


def _new_no(prefix: str) -> str:
    return f"{prefix}{time.strftime('%Y%m%d')}{secrets.token_hex(3).upper()}"


def mask_contact(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if "@" in value:
        name, domain = value.split("@", 1)
        return (name[:2] + "***@" + domain) if len(name) > 2 else ("***@" + domain)
    if len(value) >= 7:
        return value[:3] + "****" + value[-4:]
    return "***"


def mask_number(number: str) -> str:
    if len(number) >= 7:
        return number[:3] + "****" + number[-4:]
    return "***"


def validate_number(number: str) -> str:
    number = (number or "").strip()
    if not NUMBER_RE.match(number):
        _bad("NUMBER_INVALID", "号码格式不正确")
    return number


def _ticket(
    conn: sqlite3.Connection, ticket_no: str, number: str, source: str, priority: int,
    complaint_id: int | None = None, appeal_id: int | None = None,
    status: str = "OPEN",
) -> dict[str, Any]:
    now = now_ts()
    sla_minutes = int(get_setting(conn, "sla_minutes", "1440") or 1440)
    conn.execute(
        "INSERT INTO tickets(ticket_no, tenant_id, complaint_id, appeal_id, number, source, priority, "
        "status, assignee_user_id, sla_due_at, resolution, resolution_note, created_at, updated_at, closed_at) "
        "VALUES(?, 'default', ?, ?, ?, ?, ?, ?, NULL, ?, '', '', ?, ?, 0)",
        (ticket_no, complaint_id, appeal_id, number, source, priority, status, now + sla_minutes * 60, now, now),
    )
    return dict(conn.execute("SELECT * FROM tickets WHERE ticket_no=?", (ticket_no,)).fetchone())


def create_complaint(
    conn: sqlite3.Connection, number: str, category: str, description: str,
    evidence_text: str, contact: str, consent: bool, ip_hash_value: str, source: str = "mobile",
) -> dict[str, Any]:
    number = validate_number(number)
    if category not in CATEGORY_LABELS:
        _bad("CATEGORY_INVALID", "投诉类型不正确")
    description = (description or "").strip()
    if len(description) < 5:
        _bad("DESCRIPTION_TOO_SHORT", "请至少填写 5 个字的投诉描述")
    if not consent:
        _bad("CONSENT_REQUIRED", "请先同意隐私与处理告知")
    priority = 1 if category in ("fraud", "harassment") else (3 if category == "sales" else 2)
    ticket_no = _new_no("T")
    now = now_ts()
    conn.execute(
        "INSERT INTO complaints(ticket_no, tenant_id, number, category, description, evidence_text, "
        "contact, consent, source, ip_hash, status, priority, assignee_user_id, resolution, resolution_note, "
        "created_at, updated_at) VALUES(?, 'default', ?, ?, ?, ?, ?, 1, ?, ?, 'NEW', ?, NULL, '', '', ?, ?)",
        (ticket_no, number, category, description, (evidence_text or "").strip()[:2000],
         (contact or "").strip()[:80], source, ip_hash_value, priority, now, now),
    )
    complaint_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    ticket = _ticket(conn, ticket_no, number, source, priority, complaint_id=complaint_id, status="OPEN")
    audit(conn, "手机用户" if source == "mobile" else source, "public", "COMPLAINT_CREATED", ticket_no,
          {"number": number, "category": category, "priority": priority}, ip_hash_value)
    evidence_check = integrations.verify_evidence(conn, ticket_no)
    integrations.meter_event(conn, "complaint", 1, ticket_no)
    integrations.emit_event(conn, "complaint.created", {
        "ticket_no": ticket_no, "number": number, "category": category, "priority": priority,
        "evidence_status": evidence_check["status"], "evidence_score": evidence_check["score"],
    })
    integrations.emit_event(conn, "ticket.created", {
        "ticket_no": ticket_no, "number": number, "source": source, "priority": priority,
    })
    conn.commit()
    return {
        "ok": True, "ticket_no": ticket_no, "complaint_id": complaint_id,
        "status": "NEW", "status_label": STATUS_LABELS["NEW"],
        "sla_due_at": ticket["sla_due_at"], "evidence_check": evidence_check,
        "message": "投诉已提交，请保存工单号以便查询进度。",
    }


def create_appeal(
    conn: sqlite3.Connection, number: str, reason: str, evidence_text: str,
    contact: str, consent: bool, ip_hash_value: str,
) -> dict[str, Any]:
    number = validate_number(number)
    reason = (reason or "").strip()
    if len(reason) < 5:
        _bad("REASON_TOO_SHORT", "请至少填写 5 个字的申诉理由")
    if not consent:
        _bad("CONSENT_REQUIRED", "请先同意隐私与处理告知")
    row = conn.execute("SELECT state, version FROM number_state WHERE number=?", (number,)).fetchone()
    version_before = int(row["version"]) if row else 0
    if not row or row["state"] not in ("BLOCKED", "SUSPECT"):
        _bad("APPEAL_NOT_ALLOWED", "该号码当前不在疑似或确认拦截状态，暂不能发起申诉")
    appeal_no = _new_no("A")
    ticket_no = _new_no("T")
    now = now_ts()
    conn.execute(
        "INSERT INTO appeals(appeal_no, tenant_id, number, reason, evidence_text, contact, consent, "
        "status, reviewer_user_id, decision_note, version_before, version_after, created_at, updated_at) "
        "VALUES(?, 'default', ?, ?, ?, ?, 1, 'SUBMITTED', NULL, '', ?, 0, ?, ?)",
        (appeal_no, number, reason, (evidence_text or "").strip()[:2000],
         (contact or "").strip()[:80], version_before, now, now),
    )
    appeal_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    _ticket(conn, ticket_no, number, "mobile", 1, appeal_id=appeal_id, status="OPEN")
    audit(conn, "号码持有人", "public", "APPEAL_CREATED", appeal_no,
          {"number": number, "version_before": version_before, "ticket_no": ticket_no}, ip_hash_value)
    evidence_check = integrations.verify_evidence(conn, ticket_no)
    integrations.meter_event(conn, "appeal", 1, appeal_no)
    integrations.emit_event(conn, "appeal.created", {
        "appeal_no": appeal_no, "ticket_no": ticket_no, "number": number,
        "version_before": version_before, "evidence_status": evidence_check["status"],
        "evidence_score": evidence_check["score"],
    })
    integrations.emit_event(conn, "ticket.created", {
        "ticket_no": ticket_no, "number": number, "source": "mobile", "priority": 1,
    })
    conn.commit()
    return {
        "ok": True, "appeal_no": appeal_no, "appeal_id": appeal_id, "ticket_no": ticket_no,
        "status": "SUBMITTED", "status_label": APPEAL_STATUS_LABELS["SUBMITTED"],
        "version_before": version_before, "evidence_check": evidence_check,
        "message": "申诉已提交，复核结果将通过工单号通知。",
    }


def _ticket_row(conn: sqlite3.Connection, ticket_no: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM tickets WHERE ticket_no=?", (ticket_no,)).fetchone()
    if not row:
        _bad("TICKET_NOT_FOUND", "工单不存在", 404)
    return row


def ticket_detail(conn: sqlite3.Connection, ticket_no: str) -> dict[str, Any]:
    row = _ticket_row(conn, ticket_no)
    item = dict(row)
    item["status_label"] = TICKET_STATUS_LABELS.get(item["status"], item["status"])
    item["priority_label"] = {1: "高", 2: "中", 3: "低"}.get(item["priority"], "中")
    if item["complaint_id"]:
        complaint = conn.execute("SELECT * FROM complaints WHERE complaint_id=?", (item["complaint_id"],)).fetchone()
        if complaint:
            c = dict(complaint)
            c["category_label"] = CATEGORY_LABELS.get(c["category"], c["category"])
            c["status_label"] = STATUS_LABELS.get(c["status"], c["status"])
            c["contact_masked"] = mask_contact(c["contact"])
            c["number_masked"] = mask_number(c["number"])
            item["complaint"] = c
    if item["appeal_id"]:
        appeal = conn.execute("SELECT * FROM appeals WHERE appeal_id=?", (item["appeal_id"],)).fetchone()
        if appeal:
            a = dict(appeal)
            a["status_label"] = APPEAL_STATUS_LABELS.get(a["status"], a["status"])
            a["contact_masked"] = mask_contact(a["contact"])
            a["number_masked"] = mask_number(a["number"])
            item["appeal"] = a
    item["number_state"] = confidence.query_number(conn, item["number"])
    item["marks"] = [
        dict(r) for r in conn.execute(
            "SELECT mark_type, time_window, origin_region, origin_carrier, counted, created_at "
            "FROM mark_raw WHERE number=? ORDER BY id DESC LIMIT 12", (item["number"],)
        ).fetchall()
    ]
    item["audit"] = [
        dict(r) for r in conn.execute(
            "SELECT actor, actor_role, action, target, detail_json, created_at FROM audit_log "
            "WHERE target=? ORDER BY id DESC LIMIT 20", (ticket_no,)
        ).fetchall()
    ]
    item["evidence_check"] = integrations.get_evidence_check(conn, ticket_no)
    qa_row = conn.execute("SELECT * FROM qa_reviews WHERE ticket_no=?", (ticket_no,)).fetchone()
    if qa_row:
        qa = dict(qa_row)
        try:
            qa["dimensions"] = json.loads(qa.pop("dimensions_json") or "[]")
        except json.JSONDecodeError:
            qa["dimensions"] = []
        try:
            qa["flags"] = json.loads(qa.pop("flags_json") or "[]")
        except json.JSONDecodeError:
            qa["flags"] = []
        item["qa_review"] = qa
    return item


def list_tickets(conn: sqlite3.Connection, status: str = "", q: str = "", limit: int = 100) -> list[dict[str, Any]]:
    sql = ("SELECT t.*, c.category, c.description, c.contact, c.evidence_text, "
           "a.reason AS appeal_reason FROM tickets t "
           "LEFT JOIN complaints c ON c.complaint_id=t.complaint_id "
           "LEFT JOIN appeals a ON a.appeal_id=t.appeal_id WHERE 1=1")
    args: list[Any] = []
    if status:
        sql += " AND t.status=?"
        args.append(status)
    if q:
        sql += " AND (t.ticket_no LIKE ? OR t.number LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY t.priority ASC, t.created_at DESC LIMIT ?"
    args.append(max(1, min(limit, 500)))
    rows = []
    for r in conn.execute(sql, args).fetchall():
        d = dict(r)
        d["status_label"] = TICKET_STATUS_LABELS.get(d["status"], d["status"])
        d["priority_label"] = {1: "高", 2: "中", 3: "低"}.get(d["priority"], "中")
        d["category_label"] = CATEGORY_LABELS.get(d.get("category") or "", "申诉")
        d["contact_masked"] = mask_contact(d.get("contact") or "")
        d["number_masked"] = mask_number(d["number"])
        rows.append(d)
    return rows


def update_ticket(
    conn: sqlite3.Connection, ticket_no: str, actor: str, actor_role: str, ip: str,
    status: str | None = None, assignee_user_id: int | None = None,
    resolution: str | None = None, resolution_note: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    row = _ticket_row(conn, ticket_no)
    allowed = set(TICKET_STATUS_LABELS)
    if status and status not in allowed:
        _bad("STATUS_INVALID", "工单状态不正确")
    now = now_ts()
    fields = ["updated_at=?"]
    args: list[Any] = [now]
    if status:
        fields.append("status=?")
        args.append(status)
        if status in ("RESOLVED", "REJECTED", "CLOSED"):
            fields.append("closed_at=?")
            args.append(now)
    if assignee_user_id is not None:
        fields.append("assignee_user_id=?")
        args.append(assignee_user_id)
    if resolution is not None:
        fields.append("resolution=?")
        args.append(resolution)
    if resolution_note is not None:
        fields.append("resolution_note=?")
        args.append(resolution_note)
    args.append(ticket_no)
    conn.execute(f"UPDATE tickets SET {', '.join(fields)} WHERE ticket_no=?", args)

    if row["complaint_id"]:
        cstatus = {"OPEN": "NEW", "TRIAGED": "TRIAGED", "INVESTIGATING": "INVESTIGATING",
                   "RESOLVED": "RESOLVED", "REJECTED": "REJECTED", "CLOSED": "RESOLVED"}.get(status or "")
        if cstatus:
            conn.execute(
                "UPDATE complaints SET status=?, updated_at=? WHERE complaint_id=?",
                (cstatus, now, row["complaint_id"]),
            )
        if resolution:
            conn.execute(
                "UPDATE complaints SET resolution=?, updated_at=? WHERE complaint_id=?",
                (resolution, now, row["complaint_id"]),
            )
        if resolution_note:
            conn.execute(
                "UPDATE complaints SET resolution_note=?, updated_at=? WHERE complaint_id=?",
                (resolution_note, now, row["complaint_id"]),
            )
    audit(conn, actor, actor_role, "TICKET_UPDATE", ticket_no,
          {"status": status, "assignee_user_id": assignee_user_id, "note": note}, ip)
    final = (status or "") in ("RESOLVED", "REJECTED", "CLOSED")
    if final:
        integrations.run_qa(conn, ticket_no)
        integrations.emit_event(conn, "ticket.resolved", {
            "ticket_no": ticket_no, "number": row["number"], "status": status,
            "resolution": resolution or "", "actor": actor, "role": actor_role,
        })
    conn.commit()
    return ticket_detail(conn, ticket_no)


def _ticket_for_appeal(conn: sqlite3.Connection, appeal_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM tickets WHERE appeal_id=?", (appeal_id,)).fetchone()


def approve_appeal(
    conn: sqlite3.Connection, appeal_id: int, actor: str, actor_role: str, ip: str,
    note: str, node, expected_version: int | None = None, reviewer_id: int | None = None,
) -> dict[str, Any]:
    appeal = conn.execute("SELECT * FROM appeals WHERE appeal_id=?", (appeal_id,)).fetchone()
    if not appeal:
        _bad("APPEAL_NOT_FOUND", "申诉不存在", 404)
    if appeal["status"] in ("APPROVED", "REJECTED"):
        _bad("APPEAL_FINAL", "该申诉已经完成复核，不能重复处理")
    if expected_version is not None and int(appeal["version_before"]) != int(expected_version):
        _bad("VERSION_CONFLICT", "号码版本已变化，请刷新后重新复核", 409)
    result = confidence.appeal_number(conn, appeal["number"], reason=f"申诉复核通过：{note or appeal['reason']}")
    node_result = node.invalidate(appeal["number"], result["version"])
    now = now_ts()
    conn.execute(
        "UPDATE appeals SET status='APPROVED', reviewer_user_id=?, decision_note=?, version_after=?, "
        "updated_at=? WHERE appeal_id=?",
        (reviewer_id, (note or "")[:500], result["version"], now, appeal_id),
    )
    ticket = _ticket_for_appeal(conn, appeal_id)
    if ticket:
        conn.execute(
            "UPDATE tickets SET status='RESOLVED', resolution='APPEAL_APPROVED', resolution_note=?, "
            "updated_at=?, closed_at=? WHERE ticket_id=?",
            ((note or "申诉复核通过，已回滚号码版本")[:500], now, now, ticket["ticket_id"]),
        )
    audit(conn, actor, actor_role, "APPEAL_APPROVED", appeal["appeal_no"],
          {"number": appeal["number"], "version_after": result["version"], "node": node_result, "note": note}, ip)
    if ticket:
        integrations.run_qa(conn, ticket["ticket_no"])
    integrations.meter_event(conn, "rollback", 1, appeal["appeal_no"])
    integrations.emit_event(conn, "appeal.approved", {
        "appeal_no": appeal["appeal_no"], "ticket_no": ticket["ticket_no"] if ticket else None,
        "number": appeal["number"], "version": result["version"], "state": result["state"],
    })
    integrations.emit_event(conn, "number.version_changed", {
        "number": appeal["number"], "version": result["version"], "state": result["state"],
        "reason": "appeal_approved", "appeal_no": appeal["appeal_no"],
    })
    if node_result.get("action") == "KEPT":
        integrations.emit_event(conn, "node.broadcast_failed", {
            "number": appeal["number"], "version": result["version"], "node": node_result,
        })
    if ticket:
        integrations.emit_event(conn, "ticket.resolved", {
            "ticket_no": ticket["ticket_no"], "number": appeal["number"],
            "status": "RESOLVED", "resolution": "APPEAL_APPROVED", "actor": actor, "role": actor_role,
        })
    conn.commit()
    return {"ok": True, "appeal_no": appeal["appeal_no"], "number": appeal["number"],
            "version": result["version"], "state": result["state"], "node": node_result,
            "ticket_no": ticket["ticket_no"] if ticket else None}


def reject_appeal(
    conn: sqlite3.Connection, appeal_id: int, actor: str, actor_role: str, ip: str, note: str
) -> dict[str, Any]:
    appeal = conn.execute("SELECT * FROM appeals WHERE appeal_id=?", (appeal_id,)).fetchone()
    if not appeal:
        _bad("APPEAL_NOT_FOUND", "申诉不存在", 404)
    if appeal["status"] in ("APPROVED", "REJECTED"):
        _bad("APPEAL_FINAL", "该申诉已经完成复核，不能重复处理")
    now = now_ts()
    conn.execute(
        "UPDATE appeals SET status='REJECTED', decision_note=?, updated_at=? WHERE appeal_id=?",
        ((note or "复核后维持原拦截")[:500], now, appeal_id),
    )
    ticket = _ticket_for_appeal(conn, appeal_id)
    if ticket:
        conn.execute(
            "UPDATE tickets SET status='REJECTED', resolution='APPEAL_REJECTED', resolution_note=?, "
            "updated_at=?, closed_at=? WHERE ticket_id=?",
            ((note or "复核后维持原拦截")[:500], now, now, ticket["ticket_id"]),
        )
    audit(conn, actor, actor_role, "APPEAL_REJECTED", appeal["appeal_no"],
          {"number": appeal["number"], "note": note}, ip)
    if ticket:
        integrations.run_qa(conn, ticket["ticket_no"])
        integrations.emit_event(conn, "ticket.resolved", {
            "ticket_no": ticket["ticket_no"], "number": appeal["number"],
            "status": "REJECTED", "resolution": "APPEAL_REJECTED", "actor": actor, "role": actor_role,
        })
    integrations.emit_event(conn, "appeal.rejected", {
        "appeal_no": appeal["appeal_no"], "ticket_no": ticket["ticket_no"] if ticket else None,
        "number": appeal["number"], "note": note,
    })
    conn.commit()
    return {"ok": True, "appeal_no": appeal["appeal_no"], "status": "REJECTED"}


def record_number_rollback(
    conn: sqlite3.Connection, number: str, version: int, state: str, node_result: dict[str, Any],
    actor: str, actor_role: str, reason: str, ticket_no: str | None = None,
) -> None:
    """人工回滚后统一写计量与出站事件，避免管理端/开放 API 各写一套。"""
    integrations.meter_event(conn, "rollback", 1, ticket_no or number)
    integrations.emit_event(conn, "number.version_changed", {
        "number": number, "version": version, "state": state, "reason": reason,
        "actor": actor, "role": actor_role,
    })
    if node_result.get("action") == "KEPT":
        integrations.emit_event(conn, "node.broadcast_failed", {
            "number": number, "version": version, "node": node_result,
        })


def list_appeals(conn: sqlite3.Connection, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
    sql = "SELECT * FROM appeals WHERE 1=1"
    args: list[Any] = []
    if status:
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(max(1, min(limit, 500)))
    rows = []
    for r in conn.execute(sql, args).fetchall():
        d = dict(r)
        d["status_label"] = APPEAL_STATUS_LABELS.get(d["status"], d["status"])
        d["contact_masked"] = mask_contact(d["contact"])
        d["number_masked"] = mask_number(d["number"])
        rows.append(d)
    return rows


def overview(conn: sqlite3.Connection, node) -> dict[str, Any]:
    complaint_counts = {r["status"]: r["c"] for r in conn.execute(
        "SELECT status, COUNT(*) AS c FROM complaints GROUP BY status"
    ).fetchall()}
    appeal_counts = {r["status"]: r["c"] for r in conn.execute(
        "SELECT status, COUNT(*) AS c FROM appeals GROUP BY status"
    ).fetchall()}
    state_counts = {r["state"]: r["c"] for r in conn.execute(
        "SELECT state, COUNT(*) AS c FROM number_state GROUP BY state"
    ).fetchall()}
    open_tickets = conn.execute(
        "SELECT COUNT(*) AS c FROM tickets WHERE status IN ('OPEN','TRIAGED','INVESTIGATING')"
    ).fetchone()["c"]
    recent_tickets = list_tickets(conn, limit=8)
    recent_audit = [dict(r) for r in conn.execute(
        "SELECT actor, actor_role, action, target, detail_json, created_at FROM audit_log "
        "ORDER BY id DESC LIMIT 12"
    ).fetchall()]
    return {
        "complaint_counts": complaint_counts,
        "appeal_counts": appeal_counts,
        "state_counts": state_counts,
        "open_tickets": open_tickets,
        "recent_tickets": recent_tickets,
        "recent_audit": recent_audit,
        "node": node.snapshot(),
        "generated_at": now_ts(),
    }


def list_audit(conn: sqlite3.Connection, q: str = "", limit: int = 100) -> list[dict[str, Any]]:
    sql = "SELECT * FROM audit_log WHERE 1=1"
    args: list[Any] = []
    if q:
        sql += " AND (actor LIKE ? OR action LIKE ? OR target LIKE ?)"
        args += [f"%{q}%"] * 3
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(max(1, min(limit, 500)))
    rows = []
    for r in conn.execute(sql, args).fetchall():
        d = dict(r)
        try:
            d["detail"] = json.loads(d.pop("detail_json") or "{}")
        except json.JSONDecodeError:
            d["detail"] = {}
        rows.append(d)
    return rows
