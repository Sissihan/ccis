# -*- coding: utf-8 -*-
"""CCIS inbound ESL controller.

FreeSWITCH parks unscreened calls to 1000. This process reads the caller
number, asks CCIS POST /api/call for the same decision used by the web
demo, then either declines with SIP 603 or transfers the call back into
the default dialplan.
"""
from __future__ import annotations

import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, Optional, Tuple
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
LOG_PATH = Path(os.getenv("CCIS_ESL_LOG", str(HERE / "controller.log")))
ESL_HOST = os.getenv("FS_ESL_HOST", "127.0.0.1")
ESL_PORT = int(os.getenv("FS_ESL_PORT", "8021"))
CCIS_BASE = os.getenv("CCIS_BASE", "http://127.0.0.1:8134").rstrip("/")
SCREEN_EXT = os.getenv("CCIS_SCREEN_EXT", "1000")
RECONNECT_SECONDS = float(os.getenv("CCIS_ESL_RECONNECT", "3"))
DEFAULT_SOCKET_CONF = Path(
    os.getenv(
        "FS_EVENT_SOCKET_CONF",
        r"C:\Program Files\FreeSWITCH\conf\autoload_configs\event_socket.conf.xml",
    )
)


def log(message: str) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + message
    print(line, flush=True)
    try:
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def load_esl_password() -> str:
    env = os.getenv("FS_ESL_PASSWORD", "").strip()
    if env:
        return env
    if not DEFAULT_SOCKET_CONF.is_file():
        raise SystemExit("FS_ESL_PASSWORD is required")
    root = ElementTree.parse(DEFAULT_SOCKET_CONF).getroot()
    for param in root.iter("param"):
        if param.get("name") == "password" and param.get("value"):
            return param.get("value", "")
    raise SystemExit("FS_ESL_PASSWORD is required")


class EslClient:
    def __init__(self, host: str, port: int, timeout: float = 8.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""

    def close(self) -> None:
        try:
            self.sock.sendall(b"exit\n\n")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def _fill(self) -> None:
        chunk = self.sock.recv(4096)
        if not chunk:
            raise ConnectionError("ESL connection closed")
        self.buf += chunk

    def read_message(self) -> Tuple[str, str]:
        while b"\n\n" not in self.buf:
            self._fill()
        header_bytes, rest = self.buf.split(b"\n\n", 1)
        self.buf = rest
        header = header_bytes.decode("utf-8", "replace")
        length = 0
        for line in header.splitlines():
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1].strip())
        while len(self.buf) < length:
            self._fill()
        body = self.buf[:length].decode("utf-8", "replace")
        self.buf = self.buf[length:]
        return header, body

    def send(self, command: str) -> Tuple[str, str]:
        self.sock.sendall((command + "\n\n").encode("utf-8"))
        return self.read_message()

    def expect_ok(self, command: str) -> str:
        header, body = self.send(command)
        text = header + "\n" + body
        if "+OK" not in text and "Reply-Text: +OK" not in text:
            raise ConnectionError(command.split(" ", 1)[0] + " failed: " + text.strip())
        return text

    def api(self, command: str) -> str:
        header, body = self.send("api " + command)
        return (body or header).strip()


def parse_event(body: str) -> Dict[str, str]:
    event: Dict[str, str] = {}
    for line in body.splitlines():
        if ": " in line:
            key, value = line.split(": ", 1)
            event[key] = value
    return event


def authenticate(client: EslClient, password: str) -> None:
    banner, _ = client.read_message()
    if "auth/request" not in banner:
        raise ConnectionError("FreeSWITCH did not send auth/request")
    header, body = client.send("auth " + password)
    if "+OK accepted" not in (header + body):
        raise ConnectionError("ESL auth failed")


def ccis_decide(caller: str, callee: str) -> dict:
    payload = json.dumps({"caller": caller, "callee": callee}).encode("utf-8")
    req = urllib.request.Request(
        CCIS_BASE + "/api/call",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def header_value(sip_header: str) -> str:
    text = (sip_header or "").strip()
    if text.lower().startswith("p-spam-indicator:"):
        return text.split(":", 1)[1].strip()
    return text


def safe_var(value: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(value)).strip()


def setvar(cmd: EslClient, uuid: str, name: str, value: str) -> str:
    return cmd.api("uuid_setvar %s %s %s" % (uuid, name, safe_var(value)))


def caller_number(event: Dict[str, str]) -> str:
    for key in (
        "Caller-Caller-ID-Number",
        "variable_origination_caller_id_number",
        "variable_sip_from_user",
        "Caller-ANI",
    ):
        value = (event.get(key) or "").strip()
        if value and value.lower() not in {"unknown", "anonymous"}:
            return value
    return ""


def destination_number(event: Dict[str, str]) -> str:
    return (
        event.get("Caller-Destination-Number")
        or event.get("variable_destination_number")
        or ""
    ).strip()


def handle_park(cmd: EslClient, event: Dict[str, str]) -> None:
    dest = destination_number(event)
    handled = event.get("variable_ccis_handled") or ""
    uuid = event.get("Unique-ID") or event.get("Channel-Call-UUID") or ""
    caller = caller_number(event)
    if dest != SCREEN_EXT or handled == "true" or not uuid:
        return
    if not caller:
        log("park %s missing caller id, fail-open" % uuid)
        setvar(cmd, uuid, "ccis_handled", "true")
        setvar(cmd, uuid, "ccis_decision", "ALLOW")
        cmd.api("uuid_transfer %s %s XML default" % (uuid, dest))
        return

    try:
        result = ccis_decide(caller, dest)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        log("CCIS query failed for %s: %s" % (caller, exc))
        setvar(cmd, uuid, "ccis_handled", "true")
        setvar(cmd, uuid, "ccis_decision", "ALLOW")
        cmd.api("uuid_transfer %s %s XML default" % (uuid, dest))
        return

    decision = str(result.get("decision") or "ALLOW")
    sip_code = int(result.get("sip_code") or 200)
    reason = str(result.get("reason") or "")
    spam = header_value(str(result.get("sip_header") or ""))
    log("park %s %s->%s decision=%s sip=%s reason=%s" % (uuid, caller, dest, decision, sip_code, reason))

    setvar(cmd, uuid, "ccis_handled", "true")
    setvar(cmd, uuid, "ccis_decision", decision)
    setvar(cmd, uuid, "ccis_sip_code", str(sip_code))
    setvar(cmd, uuid, "ccis_reason", reason)
    if spam:
        setvar(cmd, uuid, "sip_h_P-Spam-Indicator", spam)
        setvar(cmd, uuid, "ccis_header", spam)

    if decision == "BLOCK":
        # This Windows build has no uuid_respond API. uuid_broadcast can
        # execute the respond application; uuid_kill then ends the call.
        respond = cmd.api("uuid_broadcast %s respond::%s aleg" % (uuid, sip_code or 603))
        killed = cmd.api("uuid_kill %s CALL_REJECTED" % uuid)
        log("block %s respond=%s kill=%s" % (uuid, respond, killed))
        return

    if decision == "WARN":
        setvar(cmd, uuid, "ccis_warn", "true")

    transferred = cmd.api("uuid_transfer %s %s XML default" % (uuid, dest))
    log("release %s decision=%s transfer=%s" % (uuid, decision, transferred))


def serve_forever() -> None:
    password = load_esl_password()
    log("CCIS ESL controller starting on %s:%s" % (ESL_HOST, ESL_PORT))

    while True:
        events: Optional[EslClient] = None
        commands: Optional[EslClient] = None
        try:
            events = EslClient(ESL_HOST, ESL_PORT)
            commands = EslClient(ESL_HOST, ESL_PORT)
            authenticate(events, password)
            authenticate(commands, password)
            events.expect_ok("event plain CHANNEL_PARK CHANNEL_HANGUP")
            log("CCIS ESL controller connected")
            events.sock.settimeout(30)
            while True:
                try:
                    header, body = events.read_message()
                except socket.timeout:
                    commands.api("status")
                    continue
                if "text/event-plain" not in header:
                    continue
                event = parse_event(body)
                name = event.get("Event-Name", "")
                if name == "CHANNEL_PARK":
                    handle_park(commands, event)
                elif name == "CHANNEL_HANGUP":
                    uuid = event.get("Unique-ID", "")
                    decision = event.get("variable_ccis_decision", "")
                    if decision:
                        log(
                            "hangup %s decision=%s cause=%s"
                            % (uuid, decision, event.get("Hangup-Cause", ""))
                        )
        except Exception as exc:
            log("ESL controller reconnecting after error: %s" % exc)
            time.sleep(RECONNECT_SECONDS)
        finally:
            if events is not None:
                events.close()
            if commands is not None:
                commands.close()


if __name__ == "__main__":
    try:
        serve_forever()
    except Exception as exc:
        log("ESL controller stopped: %s" % exc)
        raise
