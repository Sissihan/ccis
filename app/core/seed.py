# -*- coding: utf-8 -*-
"""演示种子数据。"""
from __future__ import annotations

import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from app import config
from app.core import auth
from app.db import connect, get_setting, set_setting, reset_db, init_db


def seed_demo(conn: sqlite3.Connection) -> None:
    now = int(time.time())
    for number, state in [("1000", "NORMAL"), ("2000", "NORMAL"), ("2001", "NORMAL"), ("2002", "NORMAL")]:
        if conn.execute("SELECT 1 FROM number_state WHERE number=?", (number,)).fetchone():
            continue
        conn.execute(
            "INSERT INTO number_state(number, state, reputation, independent_count, version, "
            "cooldown_until, consumed_digests_json, last_update, created_at, updated_at) "
            "VALUES(?, ?, ?, 0, 1, 0, '[]', ?, ?, ?)",
            (number, state, config.REP_INIT, now, now, now),
        )
    set_setting(conn, "global_mode", "block_confirmed")
    set_setting(conn, "whitelist", '["1000","2000"]')
    set_setting(conn, "segment_allow", '["400","800"]')
    if not conn.execute("SELECT 1 FROM events WHERE kind='INIT'").fetchone():
        conn.execute(
            "INSERT INTO events(kind, number, message, payload_json, created_at) VALUES('INIT', '', ?, '{}', ?)",
            ("演示实例初始化：本地 SIP 模拟 + 云端置信度服务", now),
        )
    conn.commit()


def ensure_demo(db_path) -> None:
    init_db(db_path)
    with closing(connect(db_path)) as conn:
        seed_demo(conn)
    ensure_product_seed(db_path)


def reset_demo(db_path) -> None:
    reset_db(db_path)
    with closing(connect(db_path)) as conn:
        seed_demo(conn)
    ensure_product_seed(db_path)


def ensure_product_seed(db_path) -> None:
    """初始化单租户管理员、客服账号、API Key 与演示工单。"""
    path = Path(db_path)
    data_dir = path.parent
    with closing(connect(db_path)) as conn:
        now = int(time.time())
        conn.execute(
            "INSERT OR IGNORE INTO tenants(tenant_id, name, status, created_at) VALUES('default', ?, 'ACTIVE', ?)",
            ("香港中文大学 · 数学系演示租户", now),
        )

        if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            admin_password = os.environ.get("CCIS_ADMIN_PASSWORD") or secrets.token_urlsafe(9)
            cs_password = os.environ.get("CCIS_CS_PASSWORD") or secrets.token_urlsafe(9)
            auth.create_user(conn, "admin", admin_password, "admin", "平台管理员")
            auth.create_user(conn, "cs", cs_password, "cs", "客服审核员")
            conn.commit()
            auth.write_credentials(
                data_dir / "admin-credentials.txt",
                [
                    "CCIS 置信铃盾 · 演示管理账号（首次部署生成）",
                    "管理员：admin / " + admin_password,
                    "客服审核员：cs / " + cs_password,
                    "请登录后立即在正式环境中更换；本文件不在 Web 静态目录中，不会被公网直接访问。",
                ],
            )
        else:
            # 兼容旧库：已有用户但没有管理员时补一个，不覆盖已有密码。
            if not conn.execute("SELECT 1 FROM users WHERE role='admin' AND active=1").fetchone():
                password = os.environ.get("CCIS_ADMIN_PASSWORD") or secrets.token_urlsafe(9)
                auth.create_user(conn, "admin", password, "admin", "平台管理员")
                conn.commit()
                auth.write_credentials(data_dir / "admin-credentials.txt", [
                    "CCIS 置信铃盾 · 补建管理员账号",
                    "管理员：admin / " + password,
                ])

        if not conn.execute("SELECT 1 FROM api_keys WHERE active=1 LIMIT 1").fetchone():
            key = auth.generate_api_key(conn, "客服系统-演示", "cs")
            auth.write_credentials(data_dir / "openapi-key.txt", [
                "CCIS 开放 API Key（客服系统演示）",
                "X-API-Key: " + key,
                "仅用于 openapi/v1 接口；服务端只保存摘要，请妥善保管。",
            ])

        defaults = {
            "global_mode": "block_confirmed",
            "whitelist": '["1000","2000"]',
            "segment_allow": '["400","800"]',
            "sla_minutes": "1440",
            "complaint_rate_limit": "5",
            "auto_assign": "1",
            "evidence_required": "0",
            "retention_days": "180",
        }
        for key, value in defaults.items():
            if not get_setting(conn, key):
                set_setting(conn, key, value)

        from app.core import integrations
        if not conn.execute("SELECT 1 FROM billing_plans LIMIT 1").fetchone():
            integrations.active_plan(conn)

        if not conn.execute("SELECT 1 FROM complaints LIMIT 1").fetchone():
            from app.core import product
            product.create_complaint(
                conn, "2001", "fraud",
                "连续接到自称平台客服的退款电话，对方要求提供短信验证码，怀疑是诈骗。",
                "通话时间约 2026-12-02 14:20，主叫自称客服，要求加微信。", "", True,
                "seed-demo", "mobile",
            )
            product.create_complaint(
                conn, "2002", "sales",
                "反复接到装修公司推销电话，已明确拒绝后仍持续拨打。",
                "近三天共接到 4 次，时间段集中在 18:00-20:00。", "", True,
                "seed-demo", "mobile",
            )
        conn.commit()
        integrations.backfill(conn)
