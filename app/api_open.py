# -*- coding: utf-8 -*-
"""面向客服系统 / 集成方的版本化开放 API。"""
from __future__ import annotations

import sqlite3
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request

from app.core import auth, confidence, integrations, product
from app.db import connect, rows_to_dicts
from app.schemas import OpenRollbackRequest, OpenTicketResolveRequest, OpenTicketUpdateRequest

router = APIRouter(prefix="/openapi/v1")


def _conn(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.db_path)


def _principal(request: Request, roles=("cs", "admin")) -> dict:
    return auth.require_api_key(request, roles)


def _meter(conn: sqlite3.Connection, request: Request, ref: str = "") -> None:
    integrations.meter_event(conn, "api_call", 1, ref or request.url.path)
    conn.commit()


@router.get("/health")
def health(request: Request):
    _principal(request)
    with closing(_conn(request)) as conn:
        _meter(conn, request, "health")
    return {"ok": True, "service": "CCIS", "version": "1.0", "scope": "openapi"}


@router.get("/billing/usage")
def billing_usage(request: Request):
    _principal(request)
    with closing(_conn(request)) as conn:
        summary = integrations.billing_summary(conn)
        _meter(conn, request, "billing/usage")
        return {"ok": True, "summary": summary}


@router.get("/numbers/{number}")
def number(number: str, request: Request):
    _principal(request)
    with closing(_conn(request)) as conn:
        _meter(conn, request, f"numbers/{number}")
        return {"ok": True, "item": confidence.query_number(conn, number)}


@router.get("/tickets")
def tickets(request: Request, status: str = "", q: str = "", limit: int = 100):
    _principal(request)
    with closing(_conn(request)) as conn:
        _meter(conn, request, "tickets")
        return {"ok": True, "items": product.list_tickets(conn, status.upper(), q, limit)}


@router.get("/tickets/summary")
def summary(request: Request):
    _principal(request)
    with closing(_conn(request)) as conn:
        _meter(conn, request, "tickets/summary")
        return {"ok": True, "items": rows_to_dicts(conn.execute(
            "SELECT status, COUNT(*) AS count FROM tickets GROUP BY status"
        ).fetchall())}


@router.get("/tickets/{ticket_no}")
def ticket(ticket_no: str, request: Request):
    _principal(request)
    with closing(_conn(request)) as conn:
        _meter(conn, request, f"tickets/{ticket_no}")
        return {"ok": True, "item": product.ticket_detail(conn, ticket_no.upper())}


@router.post("/tickets/{ticket_no}/update")
def update_ticket(ticket_no: str, payload: OpenTicketUpdateRequest, request: Request):
    principal = _principal(request)
    with closing(_conn(request)) as conn:
        item = product.update_ticket(
            conn, ticket_no.upper(), f"api:{principal['label']}", f"api-{principal['role']}",
            auth.client_ip(request), status=payload.status, assignee_user_id=payload.assignee_id,
            note=payload.note,
        )
        _meter(conn, request, f"tickets/{ticket_no}/update")
        return {"ok": True, "item": item}


@router.post("/tickets/{ticket_no}/resolve")
def resolve_ticket(ticket_no: str, payload: OpenTicketResolveRequest, request: Request):
    principal = _principal(request)
    if payload.decision == "rollback" and principal["role"] != "admin":
        raise HTTPException(status_code=403, detail={"code": "ADMIN_REQUIRED", "message": "回滚号码需要 admin 角色的 API Key"})
    with closing(_conn(request)) as conn:
        if payload.decision == "rollback":
            trow = conn.execute("SELECT * FROM tickets WHERE ticket_no=?", (ticket_no.upper(),)).fetchone()
            if not trow:
                product._bad("TICKET_NOT_FOUND", "工单不存在", 404)
            item = _rollback(conn, request, trow["number"], payload.expected_version, payload.note,
                             f"api:{principal['label']}", f"api-{principal['role']}")
            product.update_ticket(
                conn, ticket_no.upper(), f"api:{principal['label']}", f"api-{principal['role']}",
                auth.client_ip(request), status="RESOLVED", resolution="ROLLED_BACK",
                resolution_note=payload.note, note=payload.note,
            )
            _meter(conn, request, f"tickets/{ticket_no}/resolve")
            return {"ok": True, "item": product.ticket_detail(conn, ticket_no.upper()), "rollback": item}
        mapping = {"maintain": ("RESOLVED", "MAINTAIN_BLOCK"), "reject": ("REJECTED", "REJECTED"),
                   "investigate": ("INVESTIGATING", ""), "close": ("CLOSED", "CLOSED")}
        status, resolution = mapping[payload.decision]
        item = product.update_ticket(
            conn, ticket_no.upper(), f"api:{principal['label']}", f"api-{principal['role']}",
            auth.client_ip(request), status=status, resolution=resolution or None,
            resolution_note=payload.note, note=payload.note,
        )
        _meter(conn, request, f"tickets/{ticket_no}/resolve")
        return {"ok": True, "item": item}


@router.post("/numbers/{number}/rollback")
def rollback(number: str, payload: OpenRollbackRequest, request: Request):
    principal = _principal(request, ("admin",))
    with closing(_conn(request)) as conn:
        item = _rollback(conn, request, number, payload.expected_version, payload.reason,
                         f"api:{principal['label']}", f"api-{principal['role']}")
        _meter(conn, request, f"numbers/{number}/rollback")
        return {"ok": True, **item}


def _rollback(
    conn: sqlite3.Connection, request: Request, number: str, expected_version: int | None,
    reason: str, actor: str, role: str,
) -> dict:
    state = conn.execute("SELECT state, version FROM number_state WHERE number=?", (number,)).fetchone()
    if not state:
        product._bad("NUMBER_NOT_FOUND", "号码不存在", 404)
    if expected_version is not None and int(state["version"]) != int(expected_version):
        product._bad("VERSION_CONFLICT", "号码版本已变化，请刷新后重试", 409)
    result = confidence.appeal_number(conn, number, reason=reason or "开放 API 人工回滚")
    node_result = request.app.state.node.invalidate(number, result["version"])
    product.record_number_rollback(
        conn, number, result["version"], result["state"], node_result,
        actor, role, "openapi_manual_rollback",
    )
    product.audit(conn, actor, role, "NUMBER_ROLLBACK", number,
                  {"version": result["version"], "node": node_result, "reason": reason},
                  auth.client_ip(request))
    conn.commit()
    return {"number": number, "version": result["version"], "state": result["state"], "node": node_result}


@router.get("/audit")
def audit(request: Request, q: str = "", limit: int = 100):
    principal = _principal(request)
    with closing(_conn(request)) as conn:
        items = product.list_audit(conn, q, limit)
        for item in items:
            item["viewer"] = principal["label"]
        _meter(conn, request, "audit")
        return {"ok": True, "items": items}
