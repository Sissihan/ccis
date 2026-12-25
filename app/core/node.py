# -*- coding: utf-8 -*-
"""被叫侧节点缓存模拟：版本比对、失效广播、周期审计。"""
from __future__ import annotations

import threading
import time
from typing import Any


class NodeStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[str, int] = {}
        self._log: list[dict[str, Any]] = []
        self._invalidated: dict[str, int] = {}

    def _add_log(self, kind: str, number: str, message: str) -> None:
        self._log.insert(0, {"kind": kind, "number": number, "message": message,
                             "at": int(time.time())})
        del self._log[100:]

    def invalidate(self, number: str, version: int) -> dict[str, Any]:
        with self._lock:
            local = self._cache.get(number)
            if local is None:
                self._invalidated[number] = version
                self._add_log("INVALIDATE", number, f"本地无缓存，记录失效版本 v{version}")
                return {"number": number, "action": "NO_CACHE", "version": version}
            if local < version:
                self._cache.pop(number, None)
                self._invalidated[number] = version
                self._add_log("INVALIDATE", number, f"本地 v{local} < 广播 v{version}，旧规则已失效")
                return {"number": number, "action": "REMOVED", "local_version": local, "version": version}
            self._add_log("MISMATCH", number, f"本地 v{local} ≥ 广播 v{version}，保持并上报异常")
            return {"number": number, "action": "KEPT", "local_version": local, "version": version}

    def consult(self, number: str, cloud_version: int, cloud_state: str) -> dict[str, Any]:
        with self._lock:
            local = self._cache.get(number)
            if cloud_state != "BLOCKED":
                if local is not None:
                    self._cache.pop(number, None)
                    self._add_log("STALE", number, f"云端状态已不是确认拦截，清除本地规则 v{local}")
                    return {"hit": False, "action": "STATE_CLEARED", "local_version": local}
                return {"hit": False, "action": "MISS", "local_version": None}
            if local is not None and local < cloud_version:
                self._cache.pop(number, None)
                self._add_log("STALE", number, f"本地 v{local} < 云端 v{cloud_version}，查询时清除")
                return {"hit": False, "action": "STALE_REMOVED", "local_version": local}
            if local is not None:
                return {"hit": True, "action": "CACHE_HIT", "local_version": local}
            self._cache[number] = cloud_version
            self._add_log("CACHE", number, f"写入本地拦截规则 v{cloud_version}")
            return {"hit": True, "action": "CACHE_WRITE", "local_version": cloud_version}

    def audit(self, cloud_versions: dict[str, int]) -> dict[str, Any]:
        removed = []
        with self._lock:
            for number, version in cloud_versions.items():
                local = self._cache.get(number)
                if local is not None and local < version:
                    self._cache.pop(number, None)
                    removed.append({"number": number, "local_version": local, "cloud_version": version})
            self._add_log("AUDIT", "", f"周期审计完成，清除 {len(removed)} 条落后规则")
        return {"removed": removed, "cache_size": len(self._cache)}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "cache": [{"number": k, "version": v} for k, v in sorted(self._cache.items())],
                "cache_size": len(self._cache),
                "invalidated": [{"number": k, "version": v} for k, v in sorted(self._invalidated.items())],
                "log": self._log[:20],
            }

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._invalidated.clear()
            self._log.clear()
