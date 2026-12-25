# -*- coding: utf-8 -*-
"""令牌摘要注册：云端只保存摘要，不保存令牌原文。"""
from __future__ import annotations

import sqlite3
import time

from app import config


def _now() -> int:
    return int(time.time())


def register_tokens(conn: sqlite3.Connection, session_id: str, tokens: list[dict]) -> dict:
    now = _now()
    session = conn.execute("SELECT * FROM token_sessions WHERE session_id = ?", (session_id,)).fetchone()
    if session is None or int(session["expires_at"]) <= now:
        conn.execute(
            "INSERT INTO token_sessions(session_id, issued_count, created_at, expires_at) VALUES(?, 0, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET issued_count=0, created_at=excluded.created_at, "
            "expires_at=excluded.expires_at",
            (session_id, now, now + config.TOKEN_TTL_SECONDS),
        )
        issued_before = 0
    else:
        issued_before = int(session["issued_count"])
    if issued_before + len(tokens) > config.TOKEN_QUOTA_PER_SESSION:
        # 允许重复同步既有摘要，不把重复项计入新配额
        existing_digests = {
            item["token_digest"].lower() for item in tokens
            if conn.execute("SELECT 1 FROM token_pool WHERE token_digest=?", (item["token_digest"].lower(),)).fetchone()
        }
        new_count = len(tokens) - len(existing_digests)
        if issued_before + new_count > config.TOKEN_QUOTA_PER_SESSION:
            return {
                "registered": 0,
                "duplicates": len(existing_digests),
                "remaining": max(0, config.TOKEN_QUOTA_PER_SESSION - issued_before),
                "error": f"会话配额不足：每会话最多 {config.TOKEN_QUOTA_PER_SESSION} 个令牌",
            }
    registered = 0
    duplicates = 0
    for item in tokens:
        digest = item["token_digest"].lower()
        issued_at = int(item.get("issued_at") or now)
        try:
            conn.execute(
                "INSERT INTO token_pool(token_digest, issued_at, session_id, consumed) VALUES(?, ?, ?, 0)",
                (digest, issued_at, session_id),
            )
            registered += 1
        except sqlite3.IntegrityError:
            duplicates += 1
    conn.execute(
        "UPDATE token_sessions SET issued_count = issued_count + ? WHERE session_id = ?",
        (registered, session_id),
    )
    conn.commit()
    total = conn.execute("SELECT COUNT(*) AS c FROM token_pool").fetchone()["c"]
    consumed = conn.execute("SELECT COUNT(*) AS c FROM token_pool WHERE consumed=1").fetchone()["c"]
    return {
        "registered": registered,
        "duplicates": duplicates,
        "remaining": max(0, config.TOKEN_QUOTA_PER_SESSION - issued_before - registered),
        "quota": config.TOKEN_QUOTA_PER_SESSION,
        "pool_total": total,
        "pool_consumed": consumed,
    }


def token_summary(conn: sqlite3.Connection) -> dict:
    total = conn.execute("SELECT COUNT(*) AS c FROM token_pool").fetchone()["c"]
    consumed = conn.execute("SELECT COUNT(*) AS c FROM token_pool WHERE consumed=1").fetchone()["c"]
    sessions = conn.execute("SELECT COUNT(*) AS c FROM token_sessions").fetchone()["c"]
    return {
        "pool_total": total,
        "pool_consumed": consumed,
        "pool_available": total - consumed,
        "sessions": sessions,
        "quota": config.TOKEN_QUOTA_PER_SESSION,
    }
