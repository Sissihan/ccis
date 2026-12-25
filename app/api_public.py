# -*- coding: utf-8 -*-
"""手机端公开接口：投诉、申诉与进度查询。"""
from __future__ import annotations

import sqlite3
from contextlib import closing

from fastapi import APIRouter, Request

from app.core import auth, product
from app.db import connect, get_setting
from app.schemas import AppealCreate, ComplaintCreate

router = APIRouter(prefix="/api")


def _conn(request: Request) -> sqlite3.Connection:
    return connect(request.app.state.db_path)


@router.get("/public/config")
def public_config(request: Request):
    with closing(_conn(request)) as conn:
        return {
            "categories": [{"value": k, "label": v} for k, v in product.CATEGORY_LABELS.items()],
            "rate_limit_per_hour": int(get_setting(conn, "complaint_rate_limit", "5") or 5),
            "evidence_required": get_setting(conn, "evidence_required", "0") == "1",
            "privacy_notice": "投诉与申诉材料仅用于号码复核，联系方式将脱敏展示；不会公开展示标记者身份。",
        }


@router.post("/complaints")
def create_complaint(payload: ComplaintCreate, request: Request):
    ip = auth.client_ip(request)
    with closing(_conn(request)) as conn:
        limit = int(get_setting(conn, "complaint_rate_limit", "5") or 5)
        product.check_rate_limit(conn, "public", auth.ip_hash(ip), "complaint", limit)
        return product.create_complaint(
            conn, payload.number, payload.category, payload.description,
            payload.evidence_text, payload.contact, payload.consent, auth.ip_hash(ip),
        )


@router.get("/complaints/{ticket_no}")
def complaint_status(ticket_no: str, request: Request):
    with closing(_conn(request)) as conn:
        row = conn.execute(
            "SELECT c.ticket_no, c.number, c.category, c.status, c.priority, c.created_at, c.updated_at, "
            "t.sla_due_at FROM complaints c LEFT JOIN tickets t ON t.ticket_no=c.ticket_no "
            "WHERE c.ticket_no=?", (ticket_no.upper(),)
        ).fetchone()
        if not row:
            product._bad("TICKET_NOT_FOUND", "工单号不存在，请核对后重试", 404)
        item = dict(row)
        item["number_masked"] = product.mask_number(item.pop("number"))
        item["category_label"] = product.CATEGORY_LABELS.get(item["category"], item["category"])
        item["status_label"] = product.STATUS_LABELS.get(item["status"], item["status"])
        item["sla_due_at"] = int(item["sla_due_at"])
        return {"ok": True, **item}


@router.post("/appeals")
def create_appeal(payload: AppealCreate, request: Request):
    ip = auth.client_ip(request)
    with closing(_conn(request)) as conn:
        limit = int(get_setting(conn, "complaint_rate_limit", "5") or 5)
        product.check_rate_limit(conn, "public", auth.ip_hash(ip), "appeal", limit)
        return product.create_appeal(
            conn, payload.number, payload.reason, payload.evidence_text,
            payload.contact, payload.consent, auth.ip_hash(ip),
        )


@router.get("/appeals/{appeal_no}")
def appeal_status(appeal_no: str, request: Request):
    with closing(_conn(request)) as conn:
        row = conn.execute(
            "SELECT appeal_no, number, status, version_before, version_after, created_at, updated_at, "
            "decision_note FROM appeals WHERE appeal_no=?", (appeal_no.upper(),)
        ).fetchone()
        if not row:
            product._bad("APPEAL_NOT_FOUND", "申诉编号不存在，请核对后重试", 404)
        item = dict(row)
        item["number_masked"] = product.mask_number(item.pop("number"))
        item["status_label"] = product.APPEAL_STATUS_LABELS.get(item["status"], item["status"])
        return {"ok": True, **item}


@router.get("/public/health")
def public_health():
    return {"ok": True, "scope": "public"}
