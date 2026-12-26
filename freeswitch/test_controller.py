# -*- coding: utf-8 -*-
"""Place two loopback calls through the CCIS park dialplan and check decisions."""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

FS_CLI = os.getenv("FS_CLI", r"C:\Program Files\FreeSWITCH\fs_cli.exe")
CCIS_BASE = os.getenv("CCIS_BASE", "http://127.0.0.1:8134").rstrip("/")
LOG_PATH = Path(os.getenv("CCIS_ESL_LOG", r"C:\CCIS\freeswitch\controller.log"))
SOCKET_CONF = Path(
    os.getenv(
        "FS_EVENT_SOCKET_CONF",
        r"C:\Program Files\FreeSWITCH\conf\autoload_configs\event_socket.conf.xml",
    )
)


def load_password() -> str:
    env = os.getenv("FS_ESL_PASSWORD", "").strip()
    if env:
        return env
    root = ElementTree.parse(SOCKET_CONF).getroot()
    for param in root.iter("param"):
        if param.get("name") == "password" and param.get("value"):
            return param.get("value", "")
    raise SystemExit("FS_ESL_PASSWORD is required")


def fs(command: str, password: str, check: bool = True) -> str:
    completed = subprocess.run(
        [FS_CLI, "-H", "127.0.0.1", "-P", "8021", "-p", password, "-x", command],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    out = ((completed.stdout or "") + (completed.stderr or "")).strip()
    if check and completed.returncode != 0 and not out:
        raise SystemExit("fs_cli failed: " + command)
    return out


def http_json(path: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        CCIS_BASE + path,
        data=data,
        headers={"Content-Type": "application/json"} if payload is not None else {},
        method="GET" if payload is None else "POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def dashboard_messages() -> list[str]:
    data = http_json("/api/dashboard")
    return [row.get("message", "") for row in data.get("events", [])]


def expected_decision(caller: str) -> str:
    return str(http_json("/api/call", {"caller": caller, "callee": "1000"}).get("decision") or "")


def originate(caller: str, password: str) -> str:
    cmd = (
        "originate {origination_caller_id_number=%s,origination_caller_id_name=%s,"
        "ignore_early_media=true}loopback/1000/default &sleep(2500)"
        % (caller, caller)
    )
    return fs(cmd, password, check=False)


def log_text() -> str:
    if not LOG_PATH.is_file():
        return ""
    return LOG_PATH.read_text(encoding="utf-8", errors="replace")


def main() -> None:
    password = load_password()
    health = http_json("/api/health")
    if not health.get("ok"):
        raise SystemExit("CCIS health check failed")

    expect_2001 = expected_decision("2001")
    expect_2000 = expected_decision("2000")
    print("expected_2001:", expect_2001)
    print("expected_2000:", expect_2000)

    before_log = log_text()
    print("originate_2001:", originate("2001", password))
    print("originate_2000:", originate("2000", password))
    fs("hupall NORMAL_CLEARING", password, check=False)

    new_log = log_text()[len(before_log) :]
    print("new_log:")
    print(new_log)

    blocked_ok = ("2001->1000" in new_log and ("decision=%s" % expect_2001) in new_log)
    allowed_ok = ("2000->1000" in new_log and ("decision=%s" % expect_2000) in new_log)
    if expect_2001 == "BLOCK":
        blocked_ok = blocked_ok and ("CALL_REJECTED" in new_log or "block " in new_log)
    if expect_2000 == "ALLOW":
        allowed_ok = allowed_ok and ("release " in new_log or "decision=ALLOW" in new_log)
    if not blocked_ok or not allowed_ok:
        raise SystemExit("CONTROLLER_TEST_FAIL")
    print("CONTROLLER_TEST_OK")


if __name__ == "__main__":
    main()
