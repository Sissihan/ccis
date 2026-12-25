# -*- coding: utf-8 -*-
"""管理后台 / 客服工作台接口（会话鉴权）。"""
from __future__ import annotations

import sqlite3
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request

from app.core import auth, confidence, integrations, product
from app.db import connect, get_setting, rows_to_dicts, set_setting
from app.schemas import (
    AppealDecisionRequest, BillingPlanRequest, LoginRequest, ProductSettingRequest,
    TicketResolveRequest, TicketUpdateRequest, WebhookCreateRequest,
)

router = APIRouter(prefix="/api/admin")


def _conn(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.db_path)


def _user(request: Request, roles=("admin", "cs")) -> dict:
    return auth.require_user(request, roles)


@router.post("/login")
def login(payload: LoginRequest, request: Request):
    ip = auth.client_ip(request)
    with closing(_conn(request)) as conn:
        user = auth.authenticate(conn, payload.username.strip(), payload.password)
        token, expires_at = auth.create_session(conn, user["user_id"], ip)
        product.audit(conn, user["username"], user["role"], "LOGIN", "admin", {"ip": ip})
        conn.commit()
        return {
            "ok": True, "token": token, "expires_at": expires_at,
            "user": {"user_id": user["user_id"], "username": user["username"],
                     "role": user["role"], "role_label": auth.ROLE_LABELS.get(user["role"], user["role"]),
                     "display_name": user["display_name"]},
        }


@router.post("/logout")
def logout(request: Request):
    user = _user(request)
    token = auth._bearer(request)
    with closing(_conn(request)) as conn:
        auth.drop_session(conn, token)
        product.audit(conn, user["username"], user["role"], "LOGOUT", "admin")
        conn.commit()
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    return {"ok": True, "user": _user(request)}


@router.get("/overview")
def overview(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        return product.overview(conn, request.app.state.node)


@router.get("/tickets")
def tickets(request: Request, status: str = "", q: str = "", limit: int = 100):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "items": product.list_tickets(conn, status.upper(), q, limit)}


@router.get("/tickets/{ticket_no}")
def ticket_detail(ticket_no: str, request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "item": product.ticket_detail(conn, ticket_no.upper())}


@router.post("/tickets/{ticket_no}/update")
def update_ticket(ticket_no: str, payload: TicketUpdateRequest, request: Request):
    user = _user(request)
    with closing(_conn(request)) as conn:
        item = product.update_ticket(
            conn, ticket_no.upper(), user["username"], user["role"], auth.client_ip(request),
            status=payload.status, assignee_user_id=payload.assignee_user_id,
            resolution=payload.resolution, resolution_note=payload.resolution_note, note=payload.note,
        )
        return {"ok": True, "item": item}


@router.post("/tickets/{ticket_no}/resolve")
def resolve_ticket(ticket_no: str, payload: TicketResolveRequest, request: Request):
    user = _user(request)
    if payload.decision == "rollback":
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail={"code": "ADMIN_REQUIRED", "message": "回滚号码需要管理员权限"})
    with closing(_conn(request)) as conn:
        if payload.decision == "rollback":
            item = _rollback_for_ticket(
                conn, request, ticket_no.upper(), payload.note, payload.expected_version,
                user["username"], user["role"],
            )
        else:
            mapping = {"maintain": ("RESOLVED", "MAINTAIN_BLOCK"), "reject": ("REJECTED", "REJECTED"),
                       "investigate": ("INVESTIGATING", ""), "close": ("CLOSED", "CLOSED")}
            status, resolution = mapping[payload.decision]
            item = product.update_ticket(
                conn, ticket_no.upper(), user["username"], user["role"], auth.client_ip(request),
                status=status, resolution=resolution or None, resolution_note=payload.note, note=payload.note,
            )
        return {"ok": True, "item": item}


def _rollback_for_ticket(
    conn: sqlite3.Connection, request: Request, ticket_no: str, note: str,
    expected_version: int | None, actor: str, role: str,
) -> dict:
    ticket = conn.execute("SELECT * FROM tickets WHERE ticket_no=?", (ticket_no,)).fetchone()
    if not ticket:
        product._bad("TICKET_NOT_FOUND", "工单不存在", 404)
    state = conn.execute("SELECT state, version FROM number_state WHERE number=?", (ticket["number"],)).fetchone()
    if not state:
        product._bad("NUMBER_NOT_FOUND", "号码不存在", 404)
    if expected_version is not None and int(state["version"]) != int(expected_version):
        product._bad("VERSION_CONFLICT", "号码版本已变化，请刷新后重试", 409)
    result = confidence.appeal_number(conn, ticket["number"], reason=f"客服工单 {ticket_no} 回滚：{note}")
    node_result = request.app.state.node.invalidate(ticket["number"], result["version"])
    product.record_number_rollback(
        conn, ticket["number"], result["version"], result["state"], node_result,
        actor, role, f"ticket_rollback:{ticket_no}", ticket_no,
    )
    product.update_ticket(
        conn, ticket_no, actor, role, auth.client_ip(request),
        status="RESOLVED", resolution="ROLLED_BACK",
        resolution_note=note or "经复核回滚号码版本", note=note,
    )
    product.audit(conn, actor, role, "NUMBER_ROLLBACK", ticket_no,
                  {"number": ticket["number"], "version": result["version"], "node": node_result}, auth.client_ip(request))
    conn.commit()
    return product.ticket_detail(conn, ticket_no)


@router.get("/appeals")
def appeals(request: Request, status: str = "", limit: int = 100):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "items": product.list_appeals(conn, status.upper(), limit)}


@router.get("/appeals/{appeal_id}")
def appeal_detail(appeal_id: int, request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        row = conn.execute("SELECT * FROM appeals WHERE appeal_id=?", (appeal_id,)).fetchone()
        if not row:
            product._bad("APPEAL_NOT_FOUND", "申诉不存在", 404)
        item = dict(row)
        item["status_label"] = product.APPEAL_STATUS_LABELS.get(item["status"], item["status"])
        item["contact_masked"] = product.mask_contact(item["contact"])
        item["number_masked"] = product.mask_number(item["number"])
        item["number_state"] = confidence.query_number(conn, item["number"])
        return {"ok": True, "item": item}


@router.post("/appeals/{appeal_id}/approve")
def approve_appeal(appeal_id: int, payload: AppealDecisionRequest, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        return product.approve_appeal(
            conn, appeal_id, user["username"], user["role"], auth.client_ip(request),
            payload.note, request.app.state.node, payload.expected_version, user["user_id"],
        )


@router.post("/appeals/{appeal_id}/reject")
def reject_appeal(appeal_id: int, payload: AppealDecisionRequest, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        return product.reject_appeal(
            conn, appeal_id, user["username"], user["role"], auth.client_ip(request), payload.note,
        )


@router.get("/numbers")
def numbers(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        confidence.refresh_all(conn)
        rows = rows_to_dicts(conn.execute(
            "SELECT number, state, reputation, independent_count, version, cooldown_until, updated_at "
            "FROM number_state ORDER BY updated_at DESC"
        ).fetchall())
        for n in rows:
            n["state_label"] = confidence.config.STATE_LABELS.get(n["state"], n["state"])
        return {"ok": True, "items": rows}


@router.get("/numbers/{number}")
def number_detail(number: str, request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        detail = confidence.query_number(conn, number)
        detail["marks"] = rows_to_dicts(conn.execute(
            "SELECT mark_type, time_window, origin_region, origin_carrier, counted, created_at "
            "FROM mark_raw WHERE number=? ORDER BY id DESC LIMIT 30", (number,)
        ).fetchall())
        return {"ok": True, "item": detail}


@router.post("/numbers/{number}/rollback")
def rollback_number(number: str, payload: AppealDecisionRequest, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        state = conn.execute("SELECT state, version FROM number_state WHERE number=?", (number,)).fetchone()
        if not state:
            product._bad("NUMBER_NOT_FOUND", "号码不存在", 404)
        if payload.expected_version is not None and int(state["version"]) != int(payload.expected_version):
            product._bad("VERSION_CONFLICT", "号码版本已变化，请刷新后重试", 409)
        result = confidence.appeal_number(conn, number, reason=payload.note or "管理员人工回滚")
        node_result = request.app.state.node.invalidate(number, result["version"])
        product.record_number_rollback(
            conn, number, result["version"], result["state"], node_result,
            user["username"], user["role"], "admin_manual_rollback",
        )
        product.audit(conn, user["username"], user["role"], "NUMBER_ROLLBACK", number,
                      {"version": result["version"], "node": node_result, "note": payload.note},
                      auth.client_ip(request))
        conn.commit()
        return {"ok": True, **result, "node": node_result}


@router.get("/settings")
def settings(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "settings": _settings(conn)}


def _settings(conn: sqlite3.Connection) -> dict:
    return {
        "global_mode": get_setting(conn, "global_mode", "block_confirmed"),
        "whitelist": _json_list(get_setting(conn, "whitelist", '["1000","2000"]')),
        "segment_allow": _json_list(get_setting(conn, "segment_allow", '["400","800"]')),
        "sla_minutes": int(get_setting(conn, "sla_minutes", "1440") or 1440),
        "complaint_rate_limit": int(get_setting(conn, "complaint_rate_limit", "5") or 5),
        "auto_assign": get_setting(conn, "auto_assign", "1") == "1",
        "evidence_required": get_setting(conn, "evidence_required", "0") == "1",
        "retention_days": int(get_setting(conn, "retention_days", "180") or 180),
    }


def _json_list(value: str) -> list:
    import json
    try:
        data = json.loads(value or "[]")
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


@router.put("/settings")
def update_settings(payload: ProductSettingRequest, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        import json
        set_setting(conn, "global_mode", payload.global_mode)
        set_setting(conn, "whitelist", json.dumps(payload.whitelist, ensure_ascii=False))
        set_setting(conn, "segment_allow", json.dumps(payload.segment_allow, ensure_ascii=False))
        set_setting(conn, "sla_minutes", str(payload.sla_minutes))
        set_setting(conn, "complaint_rate_limit", str(payload.complaint_rate_limit))
        set_setting(conn, "auto_assign", "1" if payload.auto_assign else "0")
        set_setting(conn, "evidence_required", "1" if payload.evidence_required else "0")
        set_setting(conn, "retention_days", str(payload.retention_days))
        product.audit(conn, user["username"], user["role"], "SETTINGS_UPDATE", "policy",
                      payload.model_dump(), auth.client_ip(request))
        conn.commit()
        return {"ok": True, "settings": _settings(conn)}


@router.get("/audit")
def audit_log(request: Request, q: str = "", limit: int = 100):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "items": product.list_audit(conn, q, limit)}


@router.get("/users")
def users(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        rows = rows_to_dicts(conn.execute(
            "SELECT user_id, username, role, display_name, active, last_login_at FROM users ORDER BY user_id"
        ).fetchall())
        for r in rows:
            r["role_label"] = auth.ROLE_LABELS.get(r["role"], r["role"])
        return {"ok": True, "items": rows}


@router.get("/node")
def node_status(request: Request):
    _user(request)
    return {"ok": True, "node": request.app.state.node.snapshot()}


@router.post("/node/audit")
def node_audit(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        rows = conn.execute(
            "SELECT number, version FROM number_state WHERE version > 0 AND state != 'BLOCKED'"
        ).fetchall()
    versions = {row["number"]: int(row["version"]) for row in rows}
    return {"ok": True, **request.app.state.node.audit(versions)}


@router.get("/api-keys")
def list_api_keys(request: Request):
    _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        rows = rows_to_dicts(conn.execute(
            "SELECT label, role, active, created_at, last_used_at FROM api_keys ORDER BY created_at"
        ).fetchall())
        return {"ok": True, "items": rows}


@router.post("/api-keys")
def create_api_key(request: Request, label: str = "客服系统", role: str = "cs"):
    user = _user(request, ("admin",))
    if role not in ("cs", "admin"):
        product._bad("ROLE_INVALID", "API Key 角色只能是 cs 或 admin")
    with closing(_conn(request)) as conn:
        key = auth.generate_api_key(conn, label[:60], role)
        product.audit(conn, user["username"], user["role"], "API_KEY_CREATED", label, {"role": role},
                      auth.client_ip(request))
        conn.commit()
    return {"ok": True, "api_key": key, "label": label, "role": role,
            "warning": "请立即保存，服务端只保存摘要，之后无法再次查看完整 Key。"}


# ---------------------------------------------------------------------------
# Webhook / 计费 / 证据核验 / 质检
# ---------------------------------------------------------------------------

@router.get("/webhooks")
def webhooks(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "events": integrations.WEBHOOK_EVENTS,
                "items": integrations.list_endpoints(conn)}


@router.post("/webhooks")
def create_webhook(payload: WebhookCreateRequest, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        try:
            item = integrations.create_endpoint(
                conn, payload.label, payload.url, payload.events, payload.secret, payload.active
            )
        except ValueError as exc:
            product._bad("WEBHOOK_INVALID", str(exc))
        product.audit(conn, user["username"], user["role"], "WEBHOOK_CREATED", str(item["endpoint_id"]),
                      {"url": payload.url, "events": payload.events}, auth.client_ip(request))
        conn.commit()
        return {"ok": True, "item": item,
                "warning": "secret 只在创建时返回一次；请保存用于校验 X-CCIS-Signature。"}


@router.delete("/webhooks/{endpoint_id}")
def delete_webhook(endpoint_id: int, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        integrations.delete_endpoint(conn, endpoint_id)
        product.audit(conn, user["username"], user["role"], "WEBHOOK_DELETED", str(endpoint_id), {},
                      auth.client_ip(request))
        conn.commit()
        return {"ok": True}


@router.post("/webhooks/dispatch")
def dispatch_webhooks(request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        result = integrations.dispatch_pending(conn, limit=30)
        product.audit(conn, user["username"], user["role"], "WEBHOOK_DISPATCH", "queue",
                      {"tried": result["tried"], "success": result["success"], "failed": result["failed"]},
                      auth.client_ip(request))
        conn.commit()
        return {"ok": True, **result}


@router.post("/webhooks/{endpoint_id}/test")
def test_webhook(endpoint_id: int, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        try:
            result = integrations.test_endpoint(conn, endpoint_id)
        except ValueError as exc:
            product._bad("WEBHOOK_NOT_FOUND", str(exc), 404)
        product.audit(conn, user["username"], user["role"], "WEBHOOK_TEST", str(endpoint_id),
                      {"success": result["success"], "failed": result["failed"]}, auth.client_ip(request))
        conn.commit()
        return {"ok": True, **result}


@router.get("/webhook-deliveries")
def webhook_deliveries(request: Request, limit: int = 50):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "items": integrations.list_deliveries(conn, limit)}


@router.post("/webhook-deliveries/{delivery_id}/retry")
def retry_webhook_delivery(delivery_id: int, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        integrations.retry_delivery(conn, delivery_id)
        product.audit(conn, user["username"], user["role"], "WEBHOOK_RETRY", str(delivery_id), {},
                      auth.client_ip(request))
        conn.commit()
        return {"ok": True}


@router.get("/billing/summary")
def billing_summary(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        summary = integrations.billing_summary(conn)
        conn.commit()
        return {"ok": True, "summary": summary}


@router.get("/billing/plans")
def billing_plans(request: Request):
    _user(request)
    with closing(_conn(request)) as conn:
        plan = integrations.active_plan(conn)
        conn.commit()
        return {"ok": True, "items": [plan]}


@router.put("/billing/plan")
def update_billing_plan(payload: BillingPlanRequest, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        plan = integrations.update_plan(conn, payload.name, payload.monthly_fee,
                                        payload.included_units, payload.overage_price)
        product.audit(conn, user["username"], user["role"], "BILLING_PLAN_UPDATE", "billing",
                      payload.model_dump(), auth.client_ip(request))
        conn.commit()
        return {"ok": True, "plan": plan}


@router.post("/billing/invoices/generate")
def generate_invoice(request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        result = integrations.generate_invoice(conn)
        product.audit(conn, user["username"], user["role"], "INVOICE_GENERATED",
                      result["invoice"]["invoice_no"], {"amount": result["invoice"]["amount"]},
                      auth.client_ip(request))
        conn.commit()
        return {"ok": True, **result}


@router.post("/billing/invoices/{invoice_id}/pay")
def pay_invoice(invoice_id: int, request: Request):
    user = _user(request, ("admin",))
    with closing(_conn(request)) as conn:
        invoice = integrations.pay_invoice(conn, invoice_id)
        product.audit(conn, user["username"], user["role"], "INVOICE_PAID", invoice["invoice_no"],
                      {"amount": invoice["amount"]}, auth.client_ip(request))
        conn.commit()
        return {"ok": True, "invoice": invoice}


@router.get("/qa")
def qa_list(request: Request, limit: int = 50):
    _user(request)
    with closing(_conn(request)) as conn:
        return {"ok": True, "items": integrations.list_qa(conn, limit)}


@router.post("/qa/{ticket_no}/run")
def qa_run(ticket_no: str, request: Request):
    user = _user(request)
    with closing(_conn(request)) as conn:
        try:
            result = integrations.run_qa(conn, ticket_no.upper())
        except ValueError as exc:
            product._bad("TICKET_NOT_FOUND", str(exc), 404)
        product.audit(conn, user["username"], user["role"], "QA_RUN", ticket_no.upper(),
                      {"score": result["score"], "status": result["status"]}, auth.client_ip(request))
        conn.commit()
        return {"ok": True, "item": result}


@router.post("/tickets/{ticket_no}/verify")
def verify_ticket_evidence(ticket_no: str, request: Request):
    user = _user(request)
    with closing(_conn(request)) as conn:
        try:
            result = integrations.verify_evidence(conn, ticket_no.upper())
        except ValueError as exc:
            product._bad("TICKET_NOT_FOUND", str(exc), 404)
        product.audit(conn, user["username"], user["role"], "EVIDENCE_VERIFIED", ticket_no.upper(),
                      {"score": result["score"], "status": result["status"]}, auth.client_ip(request))
        conn.commit()
        return {"ok": True, "item": result}
