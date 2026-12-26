# -*- coding: utf-8 -*-
"""Minimal SIP/RTP lab UA for CCIS softphone and bidirectional audio checks."""
from __future__ import annotations

import hashlib
import random
import re
import socket
import threading
import time
import uuid
from typing import Dict, Optional, Tuple


def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def local_ip_for(server: str) -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((server, 5060))
        return sock.getsockname()[0]
    finally:
        sock.close()


def parse_headers(message: str) -> Tuple[str, Dict[str, str], str]:
    head, _, body = message.partition("\r\n\r\n")
    lines = head.split("\r\n")
    start = lines[0] if lines else ""
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    return start, headers, body


def parse_auth(header: str) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for match in re.finditer(r'(\w+)=(?:"([^"]*)"|([^,\s]+))', header):
        result[match.group(1).lower()] = match.group(2) if match.group(2) is not None else match.group(3)
    return result


def digest_response(user: str, password: str, method: str, uri: str, challenge: Dict[str, str], nc: str, cnonce: str) -> str:
    realm = challenge.get("realm", "")
    nonce = challenge.get("nonce", "")
    qop = challenge.get("qop", "")
    ha1 = md5("%s:%s:%s" % (user, realm, password))
    ha2 = md5("%s:%s" % (method, uri))
    if qop:
        qop = qop.split(",")[0].strip()
        return md5("%s:%s:%s:%s:%s:%s" % (ha1, nonce, nc, cnonce, qop, ha2))
    return md5("%s:%s:%s" % (ha1, nonce, ha2))


class SipUA:
    def __init__(self, user: str, password: str, server: str, domain: str):
        self.user = user
        self.password = password
        self.server = server
        self.domain = domain
        self.local_ip = local_ip_for(server)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", 0))
        self.sock.settimeout(1.0)
        self.sip_port = self.sock.getsockname()[1]
        self.rtp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rtp.bind(("0.0.0.0", 0))
        self.rtp.settimeout(0.02)
        self.rtp_port = self.rtp.getsockname()[1]
        self.call_id = str(uuid.uuid4())
        self.from_tag = uuid.uuid4().hex[:8]
        self.cseq = 1
        self.auth_header_name = "Authorization"
        self.challenge: Dict[str, str] = {}
        self.running = True
        self.rx_packets = 0
        self.tx_packets = 0
        self.remote_rtp: Optional[Tuple[str, int]] = None
        self.last_invite: Optional[Tuple[str, Dict[str, str], str, Tuple[str, int]]] = None
        self.answered = threading.Event()
        self.got_invite = threading.Event()
        self.final_code = 0
        self.thread = threading.Thread(target=self._sip_loop, daemon=True)
        self.rtp_thread = threading.Thread(target=self._rtp_loop, daemon=True)

    def start(self) -> None:
        self.thread.start()
        self.rtp_thread.start()

    def close(self) -> None:
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            self.rtp.close()
        except OSError:
            pass

    def _send(self, payload: str, addr: Optional[Tuple[str, int]] = None) -> None:
        self.sock.sendto(payload.encode("utf-8"), addr or (self.server, 5060))

    def _auth_line(self, method: str, uri: str) -> str:
        if not self.challenge:
            return ""
        nc = "00000001"
        cnonce = uuid.uuid4().hex[:8]
        response = digest_response(self.user, self.password, method, uri, self.challenge, nc, cnonce)
        parts = [
            'Digest username="%s"' % self.user,
            'realm="%s"' % self.challenge.get("realm", ""),
            'nonce="%s"' % self.challenge.get("nonce", ""),
            'uri="%s"' % uri,
            'response="%s"' % response,
            "algorithm=MD5",
        ]
        if self.challenge.get("qop"):
            parts.extend(['qop=%s' % self.challenge.get("qop").split(",")[0].strip(), "nc=%s" % nc, 'cnonce="%s"' % cnonce])
        if self.challenge.get("opaque"):
            parts.append('opaque="%s"' % self.challenge["opaque"])
        return "%s: %s\r\n" % (self.auth_header_name, ", ".join(parts))

    def register(self) -> bool:
        uri = "sip:%s" % self.domain
        for _ in range(5):
            self.cseq += 1
            msg = (
                "REGISTER %s SIP/2.0\r\n"
                "Via: SIP/2.0/UDP %s:%s;branch=z9hG4bK%s;rport\r\n"
                "Max-Forwards: 70\r\n"
                "From: <sip:%s@%s>;tag=%s\r\n"
                "To: <sip:%s@%s>\r\n"
                "Call-ID: %s\r\n"
                "CSeq: %s REGISTER\r\n"
                "Contact: <sip:%s@%s:%s>\r\n"
                "Expires: 300\r\n"
                "%s"
                "Content-Length: 0\r\n\r\n"
            ) % (
                uri, self.local_ip, self.sip_port, uuid.uuid4().hex[:8],
                self.user, self.domain, self.from_tag,
                self.user, self.domain, self.call_id, self.cseq,
                self.user, self.local_ip, self.sip_port,
                self._auth_line("REGISTER", uri),
            )
            self._send(msg)
            deadline = time.time() + 6
            next_retry = time.time() + 1.5
            while time.time() < deadline:
                if time.time() >= next_retry:
                    self._send(msg)
                    next_retry = time.time() + 1.5
                try:
                    data, _ = self.sock.recvfrom(65535)
                except socket.timeout:
                    continue
                start, headers, _ = parse_headers(data.decode("utf-8", "replace"))
                print("sip_rx", self.user, start, flush=True)
                if "401" in start or "407" in start:
                    raw = headers.get("www-authenticate") or headers.get("proxy-authenticate") or ""
                    self.challenge = parse_auth(raw)
                    self.auth_header_name = "Proxy-Authorization" if "407" in start else "Authorization"
                    break
                if start.startswith("SIP/2.0 200"):
                    return True
        return False

    def invite(self, dest: str) -> int:
        uri = "sip:%s@%s" % (dest, self.domain)
        call_id = str(uuid.uuid4())
        from_tag = uuid.uuid4().hex[:8]
        sdp = self._sdp()
        for attempt in range(4):
            self.cseq += 1
            msg = (
                "INVITE %s SIP/2.0\r\n"
                "Via: SIP/2.0/UDP %s:%s;branch=z9hG4bK%s;rport\r\n"
                "Max-Forwards: 70\r\n"
                "From: <sip:%s@%s>;tag=%s\r\n"
                "To: <sip:%s@%s>\r\n"
                "Call-ID: %s\r\n"
                "CSeq: %s INVITE\r\n"
                "Contact: <sip:%s@%s:%s>\r\n"
                "Content-Type: application/sdp\r\n"
                "%s"
                "Content-Length: %s\r\n\r\n%s"
            ) % (
                uri, self.local_ip, self.sip_port, uuid.uuid4().hex[:8],
                self.user, self.domain, from_tag,
                dest, self.domain, call_id, self.cseq,
                self.user, self.local_ip, self.sip_port,
                self._auth_line("INVITE", uri),
                len(sdp), sdp,
            )
            self._send(msg)
            deadline = time.time() + 45
            next_retry = time.time() + 2
            to_header = ""
            while time.time() < deadline:
                if time.time() >= next_retry:
                    self._send(msg)
                    next_retry = time.time() + 2
                try:
                    data, addr = self.sock.recvfrom(65535)
                except socket.timeout:
                    continue
                text = data.decode("utf-8", "replace")
                start, headers, body = parse_headers(text)
                print("sip_rx", self.user, start, "call", headers.get("call-id"), flush=True)
                if headers.get("call-id") != call_id:
                    self._handle_request(text, addr)
                    continue
                cseq_header = headers.get("cseq", "")
                if cseq_header and not cseq_header.startswith(str(self.cseq) + " "):
                    continue
                if "401" in start or "407" in start:
                    raw = headers.get("www-authenticate") or headers.get("proxy-authenticate") or ""
                    self.challenge = parse_auth(raw)
                    self.auth_header_name = "Proxy-Authorization" if "407" in start else "Authorization"
                    self._send(self._ack(headers, call_id, from_tag, dest, self.cseq))
                    break
                if start.startswith("SIP/2.0 100") or start.startswith("SIP/2.0 180") or start.startswith("SIP/2.0 183"):
                    continue
                code = int(start.split()[1]) if start.startswith("SIP/2.0 ") else 0
                self.final_code = code
                if code == 200:
                    self._apply_sdp(body)
                    to_header = headers.get("to", "")
                    self._send(self._ack(headers, call_id, from_tag, dest, self.cseq, to_header))
                    self.answered.set()
                    return 200
                if code >= 300:
                    self._send(self._ack(headers, call_id, from_tag, dest, self.cseq, headers.get("to", "")))
                    return code
            else:
                return 0
        return self.final_code

    def bye(self, dest: str) -> None:
        return

    def _ack(self, headers: Dict[str, str], call_id: str, from_tag: str, dest: str, cseq: int, to_header: str = "") -> str:
        to_value = to_header or headers.get("to", "<sip:%s@%s>" % (dest, self.domain))
        return (
            "ACK sip:%s@%s SIP/2.0\r\n"
            "Via: SIP/2.0/UDP %s:%s;branch=z9hG4bK%s;rport\r\n"
            "Max-Forwards: 70\r\n"
            "From: <sip:%s@%s>;tag=%s\r\n"
            "To: %s\r\n"
            "Call-ID: %s\r\n"
            "CSeq: %s ACK\r\n"
            "Content-Length: 0\r\n\r\n"
        ) % (dest, self.domain, self.local_ip, self.sip_port, uuid.uuid4().hex[:8],
             self.user, self.domain, from_tag, to_value, call_id, cseq)

    def _sdp(self) -> str:
        return (
            "v=0\r\n"
            "o=lab 0 0 IN IP4 %s\r\n"
            "s=lab\r\n"
            "c=IN IP4 %s\r\n"
            "t=0 0\r\n"
            "m=audio %s RTP/AVP 0 101\r\n"
            "a=rtpmap:0 PCMU/8000\r\n"
            "a=rtpmap:101 telephone-event/8000\r\n"
            "a=sendrecv\r\n"
        ) % (self.local_ip, self.local_ip, self.rtp_port)

    def _apply_sdp(self, body: str) -> None:
        ip_match = re.search(r"c=IN IP4 ([0-9.]+)", body)
        port_match = re.search(r"m=audio (\d+)", body)
        if ip_match and port_match:
            self.remote_rtp = (ip_match.group(1), int(port_match.group(1)))

    def _sip_loop(self) -> None:
        while self.running:
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            text = data.decode("utf-8", "replace")
            print("sip_rx", self.user, text.split("\r\n", 1)[0], flush=True)
            self._handle_request(text, addr)

    def _handle_request(self, text: str, addr: Tuple[str, int]) -> None:
        start, headers, body = parse_headers(text)
        if start.startswith("INVITE "):
            self.last_invite = (text, headers, body, addr)
            self._apply_sdp(body)
            self.got_invite.set()
            self._reply(headers, addr, 100, "Trying")
            self._reply(headers, addr, 180, "Ringing")
            self._reply(headers, addr, 200, "OK", self._sdp(), "application/sdp")
        elif start.startswith("ACK "):
            self.answered.set()
        elif start.startswith("BYE "):
            self._reply(headers, addr, 200, "OK")
        elif start.startswith("OPTIONS "):
            self._reply(headers, addr, 200, "OK")

    def _reply(self, headers: Dict[str, str], addr: Tuple[str, int], code: int, reason: str, body: str = "", content_type: str = "") -> None:
        to_header = headers.get("to", "")
        if "tag=" not in to_header:
            to_header = to_header + ";tag=" + self.from_tag
        extra = ""
        if body:
            extra = "Content-Type: %s\r\n" % content_type
        msg = (
            "SIP/2.0 %s %s\r\n"
            "Via: %s\r\n"
            "From: %s\r\n"
            "To: %s\r\n"
            "Call-ID: %s\r\n"
            "CSeq: %s\r\n"
            "Contact: <sip:%s@%s:%s>\r\n"
            "%s"
            "Content-Length: %s\r\n\r\n%s"
        ) % (
            code, reason, headers.get("via", ""), headers.get("from", ""), to_header,
            headers.get("call-id", ""), headers.get("cseq", ""),
            self.user, self.local_ip, self.sip_port, extra, len(body), body,
        )
        self._send(msg, addr)

    def _rtp_loop(self) -> None:
        seq = random.randint(0, 1000)
        stamp = random.randint(0, 10000)
        ssrc = random.randint(1, 0x7FFFFFFF)
        payload = bytes([0xFF] * 160)
        next_tx = time.time()
        while self.running:
            if self.remote_rtp and self.answered.is_set() and time.time() >= next_tx:
                header = bytes([
                    0x80, 0x00,
                    (seq >> 8) & 0xFF, seq & 0xFF,
                    (stamp >> 24) & 0xFF, (stamp >> 16) & 0xFF, (stamp >> 8) & 0xFF, stamp & 0xFF,
                    (ssrc >> 24) & 0xFF, (ssrc >> 16) & 0xFF, (ssrc >> 8) & 0xFF, ssrc & 0xFF,
                ])
                try:
                    self.rtp.sendto(header + payload, self.remote_rtp)
                    self.tx_packets += 1
                except OSError:
                    pass
                seq = (seq + 1) & 0xFFFF
                stamp = (stamp + 160) & 0xFFFFFFFF
                next_tx += 0.02
            try:
                packet, _ = self.rtp.recvfrom(2048)
                if len(packet) >= 12:
                    self.rx_packets += 1
            except socket.timeout:
                continue
            except OSError:
                break


def main() -> None:
    import os
    server = os.getenv("SIP_SERVER", "").strip()
    domain = os.getenv("SIP_DOMAIN", server).strip()
    password = os.getenv("SIP_PASSWORD", "").strip()
    if not server or not password:
        raise SystemExit("SIP_SERVER and SIP_PASSWORD are required")
    callee = SipUA("1000", password, server, domain)
    caller = SipUA("2000", password, server, domain)
    blocked = SipUA("2001", password, server, domain)
    print("local_ip", callee.local_ip)
    registered = {
        "1000": callee.register(),
        "2000": caller.register(),
        "2001": blocked.register(),
    }
    print("register_1000", registered["1000"])
    print("register_2000", registered["2000"])
    print("register_2001", registered["2001"])
    callee.start()
    caller.rtp_thread.start()
    blocked.rtp_thread.start()
    code = caller.invite("1000")
    print("invite_2000", code, "got_invite", callee.got_invite.is_set())
    time.sleep(3)
    print("audio_2000_tx", caller.tx_packets, "rx", caller.rx_packets)
    print("audio_1000_tx", callee.tx_packets, "rx", callee.rx_packets)
    print("remote_rtp_2000", caller.remote_rtp)
    print("remote_rtp_1000", callee.remote_rtp)
    blocked_code = blocked.invite("1000")
    print("invite_2001", blocked_code)
    ok_reg = all(registered.values())
    ok_audio = caller.rx_packets >= 40 and callee.rx_packets >= 40
    ok_block = blocked_code == 603
    print("SOFTPHONE_AUDIO_OK" if (ok_reg and code == 200 and ok_audio and ok_block) else "SOFTPHONE_AUDIO_FAIL")
    for ua in (callee, caller, blocked):
        ua.close()


if __name__ == "__main__":
    main()
