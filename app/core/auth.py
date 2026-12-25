# -*- coding: utf-8 -*-
"""轻量级账号、会话与 API Key 鉴权。

说明：这是挑战杯演示级实现，密码使用 PBKDF2-HMAC-SHA256，
会话 Token 只保存 SHA-256 摘要；正式上线仍应接入 HTTPS、SSO 与密钥轮换。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

from fastapi import HTTPException, Request

from app.db import connect

SESSION_TTL_SECONDS = 12 * 3600
ROLE_LABELS = {"admin": "平台管理员", "cs": "客服审核员", "ops": "运营"}


def now_ts() -> int:
    return int(time.time())


def hash_password(password: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt_hex, digest_hex = encoded.split("$", 2)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return hmac.compare_digest(digest.hex(), digest_hex)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_user(
    conn: sqlite3.Connection, username: str, password: str, role: str, display_name: str,
    tenant_id: str = "default",
) -> dict[str, Any]:
    user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if user:
        conn.execute(
            "UPDATE users SET password_hash=?, role=?, display_name=?, active=1 WHERE user_id=?",
            (hash_password(password), role, display_name, user["user_id"]),
        )
        return dict(conn.execute("SELECT * FROM users WHERE user_id=?", (user["user_id"],)).fetchone())
    conn.execute(
        "INSERT INTO users(tenant_id, username, password_hash, role, display_name, active, created_at) "
        "VALUES(?, ?, ?, ?, ?, 1, ?)",
        (tenant_id, username, hash_password(password), role, display_name, now_ts()),
    )
    return dict(conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone())


def authenticate(conn: sqlite3.Connection, username: str, password: str) -> dict[str, Any]:
    user = conn.execute("SELECT * FROM users WHERE username=? AND active=1", (username,)).fetchone()
    if not user or not verify_password(password, user["password_hash"]):
        raise HTTPException(status_code=401, detail={"code": "BAD_CREDENTIALS", "message": "账号或密码不正确"})
    conn.execute("UPDATE users SET last_login_at=? WHERE user_id=?", (now_ts(), user["user_id"]))
    conn.commit()
    return dict(user)


def create_session(conn: sqlite3.Connection, user_id: int, ip: str = "") -> tuple[str, int]:
    token = secrets.token_urlsafe(32)
    expires_at = now_ts() + SESSION_TTL_SECONDS
    conn.execute(
        "INSERT INTO admin_sessions(token_hash, user_id, created_at, expires_at, last_seen, ip) "
        "VALUES(?, ?, ?, ?, ?, ?)",
        (hash_token(token), user_id, now_ts(), expires_at, now_ts(), ip),
    )
    conn.commit()
    return token, expires_at


def drop_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM admin_sessions WHERE token_hash=?", (hash_token(token),))
    conn.commit()


def _public_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "user_id": row["user_id"], "username": row["username"], "role": row["role"],
        "role_label": ROLE_LABELS.get(row["role"], row["role"]),
        "display_name": row["display_name"], "tenant_id": row["tenant_id"],
    }


def session_user(conn: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT s.expires_at, u.* FROM admin_sessions s JOIN users u ON u.user_id=s.user_id "
        "WHERE s.token_hash=? AND u.active=1",
        (hash_token(token),),
    ).fetchone()
    if not row or int(row["expires_at"]) < now_ts():
        return None
    conn.execute("UPDATE admin_sessions SET last_seen=? WHERE token_hash=?", (now_ts(), hash_token(token)))
    conn.commit()
    return _public_user(row)


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "").strip()
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.headers.get("x-ccis-token", "").strip()


def require_user(request: Request, roles: Iterable[str] | None = None) -> dict[str, Any]:
    token = _bearer(request)
    if not token:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "请先登录管理后台"})
    with closing(connect(request.app.state.db_path)) as conn:
        user = session_user(conn, token)
    if not user:
        raise HTTPException(status_code=401, detail={"code": "SESSION_EXPIRED", "message": "登录会话已过期，请重新登录"})
    if roles and user["role"] not in set(roles):
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "当前角色无权执行该操作"})
    return user


def require_admin(request: Request) -> dict[str, Any]:
    return require_user(request, ("admin",))


def api_key_user(conn: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    if not key:
        return None
    row = conn.execute(
        "SELECT * FROM api_keys WHERE key_hash=? AND active=1", (hash_token(key),)
    ).fetchone()
    if not row:
        return None
    conn.execute("UPDATE api_keys SET last_used_at=? WHERE key_hash=?", (now_ts(), hash_token(key)))
    conn.commit()
    return {"api_key": True, "label": row["label"], "role": row["role"],
            "role_label": ROLE_LABELS.get(row["role"], row["role"]), "tenant_id": "default"}


def require_api_key(request: Request, roles: Iterable[str] | None = None) -> dict[str, Any]:
    key = request.headers.get("x-api-key", "").strip()
    if not key:
        raise HTTPException(status_code=401, detail={"code": "API_KEY_REQUIRED", "message": "缺少 X-API-Key"})
    with closing(connect(request.app.state.db_path)) as conn:
        principal = api_key_user(conn, key)
    if not principal:
        raise HTTPException(status_code=401, detail={"code": "API_KEY_INVALID", "message": "API Key 无效或已停用"})
    if roles and principal["role"] not in set(roles):
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "该 API Key 无权执行此操作"})
    return principal


def generate_api_key(conn: sqlite3.Connection, label: str, role: str = "cs") -> str:
    key = f"ccis_{secrets.token_urlsafe(28)}"
    conn.execute(
        "INSERT OR REPLACE INTO api_keys(key_hash, label, role, active, created_at, last_used_at) "
        "VALUES(?, ?, ?, 1, ?, 0)",
        (hash_token(key), label, role, now_ts()),
    )
    conn.commit()
    return key


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "")


def ip_hash(ip: str) -> str:
    return hashlib.sha256(("ccis-ip:" + ip).encode("utf-8")).hexdigest()[:24]


def write_credentials(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
