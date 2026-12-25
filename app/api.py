# -*- coding: utf-8 -*-
"""CCIS 原型 API。"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app import config
from app.core import confidence, tokens
from app.core.node import NodeStore
from app.core.seed import reset_demo, seed_demo
from app.db import connect, get_setting, set_setting, rows_to_dicts
from app.schemas import AppealRequest, CallRequest, NodeInvalidateRequest, ReportRequest, SettingRequest, TokenRegisterRequest

router = APIRouter(prefix="/api")


def get_db_path(request: Request) -> Path:
    return request.app.state.db_path


def get_node(request: Request) -> NodeStore:
    return request.app.state.node


@contextmanager
def db_conn(path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _settings(conn: sqlite3.Connection) -> dict:
    return {
        "global_mode": get_setting(conn, "global_mode", "block_confirmed"),
        "whitelist": json.loads(get_setting(conn, "whitelist", "[]")),
        "segment_allow": json.loads(get_setting(conn, "segment_allow", "[]")),
    }


def _dashboard(conn: sqlite3.Connection, node: NodeStore) -> dict:
    confidence.refresh_all(conn)
    state_counts = {row["state"]: row["c"] for row in conn.execute(
        "SELECT state, COUNT(*) AS c FROM number_state GROUP BY state"
    ).fetchall()}
    numbers = rows_to_dicts(conn.execute(
        "SELECT number, state, reputation, independent_count, version, cooldown_until, updated_at "
        "FROM number_state ORDER BY updated_at DESC, number ASC"
    ).fetchall())
    for n in numbers:
        n["state_label"] = config.STATE_LABELS.get(n["state"], n["state"])
    events = rows_to_dicts(conn.execute(
        "SELECT kind, number, message, created_at FROM events ORDER BY id DESC LIMIT 18"
    ).fetchall())
    token_stats = tokens.token_summary(conn)
    return {
        "app": {"name": config.APP_NAME, "en": config.APP_NAME_EN, "tech": config.TECH_NAME,
                "tech_en": config.TECH_NAME_EN},
        "state_counts": state_counts,
        "numbers": numbers,
        "events": events,
        "tokens": token_stats,
        "node": node.snapshot(),
        "settings": _settings(conn),
        "thresholds": {
            "n_threshold": config.N_THRESHOLD,
            "t_block": config.T_BLOCK,
            "t_suspect": config.T_SUSPECT,
            "h_threshold": config.H_THRESHOLD,
            "consistency": config.CONSISTENCY_THRESHOLD,
            "cooldown_seconds": config.COOLDOWN_SECONDS,
        },
    }


@router.get("/health")
def health():
    return {"ok": True, "time": int(time.time()), "name": config.APP_NAME}


@router.get("/dashboard")
def dashboard(db_path: Path = Depends(get_db_path), node: NodeStore = Depends(get_node)):
    with db_conn(db_path) as conn:
        return _dashboard(conn, node)


@router.get("/settings")
def get_settings(db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        return _settings(conn)


@router.post("/settings")
def update_settings(payload: SettingRequest, db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        set_setting(conn, "global_mode", payload.global_mode)
        set_setting(conn, "whitelist", json.dumps(payload.whitelist, ensure_ascii=False))
        set_setting(conn, "segment_allow", json.dumps(payload.segment_allow, ensure_ascii=False))
        conn.commit()
        return {"ok": True, "settings": _settings(conn)}


@router.post("/tokens/register")
def register_tokens(payload: TokenRegisterRequest, db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        result = tokens.register_tokens(conn, payload.session_id, [t.model_dump() for t in payload.tokens])
        return result


@router.get("/tokens/summary")
def token_summary(db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        return tokens.token_summary(conn)


@router.post("/report")
def report(payload: ReportRequest, db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        return confidence.apply_report(
            conn, payload.number, payload.mark_type, payload.time_window,
            payload.token_digest.lower(), payload.origin_region, payload.origin_carrier,
        )


@router.get("/query/{number}")
def query(number: str, db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        return confidence.query_number(conn, number)


@router.get("/numbers")
def numbers(db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        confidence.refresh_all(conn)
        result = rows_to_dicts(conn.execute(
            "SELECT number, state, reputation, independent_count, version, cooldown_until, updated_at "
            "FROM number_state ORDER BY updated_at DESC"
        ).fetchall())
        for n in result:
            n["state_label"] = config.STATE_LABELS.get(n["state"], n["state"])
        return result


@router.get("/numbers/{number}")
def number_detail(number: str, db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        detail = confidence.query_number(conn, number)
        marks = rows_to_dicts(conn.execute(
            "SELECT mark_type, time_window, token_digest, origin_region, origin_carrier, counted, created_at "
            "FROM mark_raw WHERE number=? ORDER BY id DESC LIMIT 200", (number,)
        ).fetchall())
        for m in marks:
            m["token_tail"] = m.pop("token_digest")[-10:]
            m["mark_label"] = config.MARK_LABELS.get(m["mark_type"], m["mark_type"])
        detail["marks"] = marks
        return detail


@router.post("/appeal")
def appeal(payload: AppealRequest, db_path: Path = Depends(get_db_path), node: NodeStore = Depends(get_node)):
    with db_conn(db_path) as conn:
        result = confidence.appeal_number(conn, payload.number, payload.reason)
    node_result = node.invalidate(payload.number, result["version"])
    return {**result, "node": node_result}


@router.post("/node/invalidate")
def node_invalidate(payload: NodeInvalidateRequest, node: NodeStore = Depends(get_node)):
    return node.invalidate(payload.number, payload.version)


@router.get("/node/cache")
def node_cache(node: NodeStore = Depends(get_node)):
    return node.snapshot()


@router.post("/node/audit")
def node_audit(db_path: Path = Depends(get_db_path), node: NodeStore = Depends(get_node)):
    with db_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT number, version FROM number_state WHERE version > 0 AND state != 'BLOCKED'"
        ).fetchall()
    versions = {row["number"]: int(row["version"]) for row in rows}
    return node.audit(versions)


@router.post("/call")
def call(payload: CallRequest, db_path: Path = Depends(get_db_path), node: NodeStore = Depends(get_node)):
    with db_conn(db_path) as conn:
        cloud = confidence.query_number(conn, payload.caller)
        settings = _settings(conn)
    node_result = node.consult(payload.caller, cloud["version"], cloud["state"])

    if payload.caller in settings["whitelist"]:
        decision, code, reason = "ALLOW", 200, "命中个性化白名单/通讯录"
    elif any(payload.caller.startswith(prefix) for prefix in settings["segment_allow"]):
        decision, code, reason = "ALLOW", 200, "命中号段放行规则"
    elif settings["global_mode"] == "block_all_suspect" and cloud["state"] == "SUSPECT":
        decision, code, reason = "BLOCK", 603, "全局设置为拦截全部疑似"
    elif cloud["state"] == "BLOCKED":
        decision, code, reason = "BLOCK", 603, "公共号码库确认拦截"
    elif cloud["state"] == "SUSPECT":
        decision, code, reason = "WARN", 180, "疑似号码，接续并提示"
    else:
        decision, code, reason = "ALLOW", 200, "公共号码库未拦截"

    with db_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO events(kind, number, message, payload_json, created_at) VALUES('CALL', ?, ?, ?, ?)",
            (payload.caller, f"{payload.caller} → {payload.callee}：{decision}（{reason}）",
             json.dumps({"decision": decision, "code": code, "state": cloud["state"],
                         "version": cloud["version"], "cache": node_result}, ensure_ascii=False),
             int(time.time())),
        )
        conn.commit()
    return {
        "caller": payload.caller, "callee": payload.callee,
        "decision": decision, "sip_code": code, "reason": reason,
        "sip_header": cloud["sip_header"], "cloud": cloud, "node": node_result,
        "notice": "本地 SIP 模拟；真实 FreeSWITCH 接入时使用同一 P-Spam-Indicator 语义",
    }


@router.post("/demo/reset")
def demo_reset(db_path: Path = Depends(get_db_path), node: NodeStore = Depends(get_node)):
    reset_demo(db_path)
    node.clear()
    with db_conn(db_path) as conn:
        seed_demo(conn)
    return {"ok": True, "message": "演示数据已重置"}


@router.post("/demo/fast-forward/{number}")
def fast_forward(number: str, db_path: Path = Depends(get_db_path)):
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT cooldown_until FROM number_state WHERE number=?", (number,)).fetchone()
        if row is None or int(row["cooldown_until"]) == 0:
            return {"ok": False, "message": "该号码不在冷却期"}
        conn.execute("UPDATE number_state SET cooldown_until=? WHERE number=?", (int(time.time()) - 1, number))
        conn.commit()
        return {"ok": True, "message": "已快进冷却期", "state": confidence.query_number(conn, number)}


@router.get("/experiments")
def experiments():
    """专利仿真数据，仅作研究证据展示；与原型运行数据分区标注。"""
    return {
        "disclaimer": "以下为专利说明书中的仿真数据，不是运营商网络实测，也不是本原型运行结果。",
        "rows": [
            {"scheme": "A 仅信誉分阈值", "false_block": "12.09%", "spam_promotion": "100.00%",
             "count_bias": "+0.998", "residual_after_broadcast": "100.00% / 100.00%"},
            {"scheme": "B 三项判据 + 令牌摘要去重", "false_block": "3.30%", "spam_promotion": "27.27%",
             "count_bias": "+0.025", "residual_after_broadcast": "4.92% / 0.00%"},
            {"scheme": "B' 无令牌摘要哈希（对照）", "false_block": "3.30%", "spam_promotion": "27.27%",
             "count_bias": "-0.390", "residual_after_broadcast": "5.92% / 0.00%"},
            {"scheme": "C B + PPCA 增强", "false_block": "0.00%", "spam_promotion": "0.00%",
             "count_bias": "+0.025", "residual_after_broadcast": "不适用"},
        ],
        "boundary": "权利要求1对来源天然分散的分布式设备农场不设防；从属权利要求4的 PPCA 增强用于该场景。",
    }


async def domain_error_handler(request: Request, exc: confidence.DomainError):
    return JSONResponse(status_code=exc.status_code, content={"ok": False, "code": exc.code, "message": exc.message})
