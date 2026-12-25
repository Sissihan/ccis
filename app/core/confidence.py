# -*- coding: utf-8 -*-
"""置信度引擎：去重、交叉验证、信誉分、状态机、回滚与冷却。"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from collections import Counter
from typing import Any

from app import config
from app.db import row_to_dict


class DomainError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def now_ts() -> int:
    return int(time.time())


def _entropy(values: list[str], k: int) -> float:
    if not values or k <= 1:
        return 0.0
    counts = Counter(values)
    total = len(values)
    h = -sum((c / total) * math.log(c / total) for c in counts.values())
    return max(0.0, h / math.log(k))


def _state_label(state: str) -> str:
    return config.STATE_LABELS.get(state, state)


def cross_validate(marks: list[sqlite3.Row]) -> dict[str, Any]:
    """按归属地/时间窗/运营商三个维度计算归一化熵与类型一致比例。"""
    if not marks:
        return {
            "passed": False,
            "reason": "无有效独立标记",
            "independent_count": 0,
            "consistency": 0.0,
            "entropy": {"region": 0.0, "time": 0.0, "carrier": 0.0},
            "dimension_pass": {"region": False, "time": False, "carrier": False},
        }
    regions = [m["origin_region"] for m in marks]
    times = [m["time_window"] for m in marks]
    carriers = [m["origin_carrier"] for m in marks]
    type_counts = Counter(m["mark_type"] for m in marks)
    consistency = max(type_counts.values()) / len(marks)
    entropies = {
        "region": _entropy(regions, config.K_REGION),
        "time": _entropy(times, config.K_TIME),
        "carrier": _entropy(carriers, config.K_CARRIER),
    }
    dimension_pass = {k: v >= config.H_THRESHOLD for k, v in entropies.items()}
    passed = consistency >= config.CONSISTENCY_THRESHOLD and any(dimension_pass.values())
    if not passed:
        reasons = []
        if consistency < config.CONSISTENCY_THRESHOLD:
            reasons.append("类型一致比例未达标")
        if not any(dimension_pass.values()):
            reasons.append("三个维度均未达到分散阈值")
        reason = "；".join(reasons)
    else:
        reason = "至少一维分散且类型一致比例达标"
    return {
        "passed": passed,
        "reason": reason,
        "independent_count": len(marks),
        "consistency": round(consistency, 4),
        "entropy": {k: round(v, 4) for k, v in entropies.items()},
        "dimension_pass": dimension_pass,
        "type_counts": dict(type_counts),
    }


def _counted_marks(conn: sqlite3.Connection, number: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT number, mark_type, time_window, token_digest, origin_region, origin_carrier, "
        "created_at FROM mark_raw WHERE number = ? AND counted = 1 "
        "ORDER BY created_at ASC, id ASC",
        (number,),
    ).fetchall()


def _ensure_number(conn: sqlite3.Connection, number: str, now: int | None = None) -> sqlite3.Row:
    now = now or now_ts()
    row = conn.execute("SELECT * FROM number_state WHERE number = ?", (number,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO number_state(number, state, reputation, independent_count, version, "
            "cooldown_until, consumed_digests_json, last_update, created_at, updated_at) "
            "VALUES(?, 'NORMAL', ?, 0, 1, 0, '[]', ?, ?, ?)",
            (number, config.REP_INIT, now, now, now),
        )
        row = conn.execute("SELECT * FROM number_state WHERE number = ?", (number,)).fetchone()
    return row


def _decay(conn: sqlite3.Connection, row: sqlite3.Row, now: int) -> float:
    rep = float(row["reputation"])
    elapsed = max(0, now - int(row["last_update"]))
    if elapsed:
        rep = min(config.REP_INIT, rep + config.REP_DECAY_PER_HOUR * elapsed / 3600.0)
    return rep


def _event(conn: sqlite3.Connection, kind: str, number: str, message: str, payload: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO events(kind, number, message, payload_json, created_at) VALUES(?, ?, ?, ?, ?)",
        (kind, number, message, json.dumps(payload or {}, ensure_ascii=False), now_ts()),
    )


def _normalise_state(conn: sqlite3.Connection, row: sqlite3.Row, now: int) -> sqlite3.Row:
    """冷却到期后恢复为 NORMAL，并清理过期计数。"""
    if row["state"] == "COOLDOWN" and int(row["cooldown_until"]) <= now:
        conn.execute(
            "UPDATE number_state SET state='NORMAL', reputation=?, independent_count=0, "
            "cooldown_until=0, last_update=?, updated_at=? WHERE number=?",
            (config.REP_INIT, now, now, row["number"]),
        )
        _event(conn, "COOLDOWN_END", row["number"], "冷却期满，恢复计数资格")
        return conn.execute("SELECT * FROM number_state WHERE number = ?", (row["number"],)).fetchone()
    return row


def decide_state(independent_count: int, reputation: float, cross_passed: bool) -> str:
    """按独立数、信誉分和交叉验证重算状态。衰减只回升信誉分，因此读取时也可能触发降级。"""
    if (
        independent_count >= config.N_THRESHOLD
        and reputation <= config.T_BLOCK
        and cross_passed
    ):
        return "BLOCKED"
    if independent_count >= 2 or reputation <= config.T_SUSPECT:
        return "SUSPECT"
    return "NORMAL"


def refresh_number(conn: sqlite3.Connection, number: str, now: int | None = None, commit: bool = True) -> sqlite3.Row:
    """把冷却、信誉分衰减和状态复核写回号码库。降级不递增版本号。"""
    now = now or now_ts()
    row = _ensure_number(conn, number, now)
    row = _normalise_state(conn, row, now)
    if row["state"] == "COOLDOWN":
        if commit:
            conn.commit()
        return row

    rep = _decay(conn, row, now)
    marks = _counted_marks(conn, number)
    cross = cross_validate(marks)
    independent_count = len({m["token_digest"] for m in marks})
    new_state = decide_state(independent_count, rep, bool(cross["passed"]))
    conn.execute(
        "UPDATE number_state SET state=?, reputation=?, independent_count=?, last_update=?, updated_at=? WHERE number=?",
        (new_state, rep, independent_count, now, now, number),
    )
    if new_state != row["state"]:
        reason = "信誉分回升，原晋升条件不再同时满足" if new_state != "BLOCKED" and row["state"] == "BLOCKED" else "计数或信誉分复核"
        _event(
            conn,
            "STATE_CHANGE",
            number,
            f"{_state_label(row['state'])} → {_state_label(new_state)}",
            {
                "from": row["state"],
                "to": new_state,
                "reason": reason,
                "independent_count": independent_count,
                "reputation": round(rep, 2),
                "version": int(row["version"]),
            },
        )
    if commit:
        conn.commit()
    return conn.execute("SELECT * FROM number_state WHERE number = ?", (number,)).fetchone()


def refresh_all(conn: sqlite3.Connection) -> None:
    numbers = [row["number"] for row in conn.execute("SELECT number FROM number_state").fetchall()]
    for number in numbers:
        refresh_number(conn, number, commit=False)
    conn.commit()


def query_number(conn: sqlite3.Connection, number: str) -> dict[str, Any]:
    now = now_ts()
    row = refresh_number(conn, number, now=now, commit=True)
    marks = _counted_marks(conn, number)
    cross = cross_validate(marks)
    return {
        "number": number,
        "state": row["state"],
        "state_label": _state_label(row["state"]),
        "reputation": round(float(row["reputation"]), 2),
        "independent_count": int(row["independent_count"]),
        "version": int(row["version"]),
        "cooldown_until": int(row["cooldown_until"]),
        "cooldown_remaining": max(0, int(row["cooldown_until"]) - now),
        "consumed_digest_count": len(json.loads(row["consumed_digests_json"] or "[]")),
        "cross_validation": cross,
        "sip_header": f"P-Spam-Indicator: state={row['state']}; score={round(float(row['reputation']), 1)}; ver={row['version']}",
    }


def apply_report(
    conn: sqlite3.Connection,
    number: str,
    mark_type: str,
    time_window: str,
    token_digest: str,
    origin_region: str,
    origin_carrier: str,
) -> dict[str, Any]:
    now = now_ts()
    if mark_type not in config.MARK_WEIGHTS:
        raise DomainError("MARK_TYPE_INVALID", "标记类型无效")
    token = conn.execute("SELECT * FROM token_pool WHERE token_digest = ?", (token_digest,)).fetchone()
    if token is None:
        raise DomainError("TOKEN_UNKNOWN", "令牌摘要未注册，拒绝上报")
    if int(token["consumed"]) == 1:
        # 同一令牌在同一号码/类型/时间窗的重复上报：保留审计，不计数
        duplicate = conn.execute(
            "SELECT id FROM mark_raw WHERE number=? AND mark_type=? AND time_window=? AND token_digest=?",
            (number, mark_type, time_window, token_digest),
        ).fetchone()
        if duplicate:
            conn.execute(
                "INSERT INTO mark_raw(number, mark_type, time_window, token_digest, origin_region, "
                "origin_carrier, counted, created_at) VALUES(?, ?, ?, ?, ?, ?, 0, ?)",
                (number, mark_type, time_window, token_digest, origin_region, origin_carrier, now),
            )
            _event(conn, "DUPLICATE", number, "同一令牌重复上报，保留审计但不计入独立用户数",
                   {"token_digest": token_digest[-12:]})
            conn.commit()
            return {"accepted": True, "counted": False, "reason": "同一令牌重复上报，已去重",
                    "number_state": query_number(conn, number)}
        raise DomainError("TOKEN_CONSUMED", "令牌已被消费，且不是同一上下文的重复上报")
    if int(token["issued_at"]) > now + 300 or now - int(token["issued_at"]) > config.TOKEN_TTL_SECONDS:
        raise DomainError("TOKEN_EXPIRED", "令牌签发时刻超出有效期")

    conn.execute("UPDATE token_pool SET consumed=1, consumed_at=? WHERE token_digest=?", (now, token_digest))
    row = _ensure_number(conn, number, now)
    row = _normalise_state(conn, row, now)
    if row["state"] == "COOLDOWN" and int(row["cooldown_until"]) > now:
        conn.execute(
            "INSERT INTO mark_raw(number, mark_type, time_window, token_digest, origin_region, "
            "origin_carrier, counted, created_at) VALUES(?, ?, ?, ?, ?, ?, 0, ?)",
            (number, mark_type, time_window, token_digest, origin_region, origin_carrier, now),
        )
        _event(conn, "COOLDOWN_BLOCK", number, "冷却期内上报，仅审计不计数",
               {"token_digest": token_digest[-12:]})
        conn.commit()
        return {"accepted": True, "counted": False, "reason": "冷却期内，标记不参与计数与交叉验证",
                "number_state": query_number(conn, number)}

    # 去重键：号码 + 类型 + 粗化时间窗 + 令牌摘要
    exists = conn.execute(
        "SELECT id FROM mark_raw WHERE number=? AND mark_type=? AND time_window=? AND token_digest=? AND counted=1",
        (number, mark_type, time_window, token_digest),
    ).fetchone()
    if exists:
        conn.execute(
            "INSERT INTO mark_raw(number, mark_type, time_window, token_digest, origin_region, "
            "origin_carrier, counted, created_at) VALUES(?, ?, ?, ?, ?, ?, 0, ?)",
            (number, mark_type, time_window, token_digest, origin_region, origin_carrier, now),
        )
        _event(conn, "DUPLICATE", number, "同一令牌在同一时间窗重复，未增加独立计数",
               {"token_digest": token_digest[-12:]})
        conn.commit()
        return {"accepted": True, "counted": False, "reason": "同一令牌在同一时间窗重复，已去重",
                "number_state": query_number(conn, number)}

    rep = max(-100.0, _decay(conn, row, now) - config.MARK_WEIGHTS[mark_type])
    conn.execute(
        "INSERT INTO mark_raw(number, mark_type, time_window, token_digest, origin_region, "
        "origin_carrier, counted, created_at) VALUES(?, ?, ?, ?, ?, ?, 1, ?)",
        (number, mark_type, time_window, token_digest, origin_region, origin_carrier, now),
    )
    marks = _counted_marks(conn, number)
    cross = cross_validate(marks)
    independent_count = len({m["token_digest"] for m in marks})

    new_state = decide_state(independent_count, rep, bool(cross["passed"]))

    conn.execute(
        "UPDATE number_state SET state=?, reputation=?, independent_count=?, last_update=?, updated_at=? WHERE number=?",
        (new_state, rep, independent_count, now, now, number),
    )
    if new_state != row["state"]:
        _event(conn, "STATE_CHANGE", number, f"{_state_label(row['state'])} → {_state_label(new_state)}",
               {"from": row["state"], "to": new_state, "independent_count": independent_count,
                "reputation": round(rep, 2), "cross": cross})
    else:
        _event(conn, "REPORT", number, "标记计入独立用户数",
               {"mark_type": mark_type, "independent_count": independent_count,
                "reputation": round(rep, 2)})
    conn.commit()
    return {"accepted": True, "counted": True, "reason": "已计入独立用户数",
            "number_state": query_number(conn, number)}


def appeal_number(conn: sqlite3.Connection, number: str, reason: str = "模拟申诉成立") -> dict[str, Any]:
    now = now_ts()
    row = _ensure_number(conn, number, now)
    row = _normalise_state(conn, row, now)
    if row["state"] not in ("BLOCKED", "SUSPECT"):
        raise DomainError("APPEAL_NOT_ALLOWED", "仅疑似或确认拦截号码可发起申诉回滚")
    marks = _counted_marks(conn, number)
    digests = sorted({m["token_digest"] for m in marks})
    version = int(row["version"]) + 1
    cooldown_until = now + config.COOLDOWN_SECONDS
    # 回滚同时把旧的独立标记退出计数，避免冷却结束后旧标记被重新累计
    conn.execute("UPDATE mark_raw SET counted=0 WHERE number=? AND counted=1", (number,))
    conn.execute(
        "UPDATE number_state SET state='COOLDOWN', reputation=?, independent_count=0, version=?, "
        "cooldown_until=?, consumed_digests_json=?, last_update=?, updated_at=? WHERE number=?",
        (config.REP_INIT, version, cooldown_until, json.dumps(digests), now, now, number),
    )
    _event(conn, "APPEAL", number, reason, {"version": version, "cooldown_until": cooldown_until,
                                            "consumed_digest_count": len(digests)})
    conn.commit()
    return {"number": number, "version": version, "state": "COOLDOWN",
            "cooldown_until": cooldown_until, "consumed_digest_count": len(digests),
            "number_state": query_number(conn, number)}
