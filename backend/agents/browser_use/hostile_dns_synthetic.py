"""F24 Wave42: public hostile DNS deny synthetic (no elevation).

Spins a loopback UDP nameserver that answers A records with private /
metadata / CGNAT addresses for public-looking hostnames. A raw DNS client
queries that wire protocol (not a ``getaddrinfo`` monkeypatch alone). Product
egress policy (``classify_browser_egress`` / ``pinned_browser_continue`` /
CONNECT pin proxy) must refuse those answers.

Honesty bounds:

* Not Chromium/system resolver pointed at this nameserver (needs admin / hosts
  / DoH config — out of scope without elevation).
* Not real internet hostile DNS / public rebind on the open net.
* Not always-on elevated Windows Firewall / Landlock / Seatbelt.
* Closes the in-repo **public hostile DNS deny synthetic** residual only.
"""
from __future__ import annotations

import ipaddress
import select
import socket
import struct
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

# Public-looking labels that the synthetic answers with hostile RDATA.
DEFAULT_HOSTILE_NAME = "evil.prometheus.test"
DEFAULT_METADATA_NAME = "meta.prometheus.test"
DEFAULT_MIXED_NAME = "mixed.prometheus.test"
DEFAULT_REBIND_NAME = "rebind.prometheus.test"

# Hostile / private answers a public DNS might return under rebind / poison.
HOSTILE_LOOPBACK = "127.0.0.1"
HOSTILE_RFC1918 = "10.66.66.66"
HOSTILE_METADATA = "169.254.169.254"
HOSTILE_CGNAT = "100.64.0.1"
PUBLIC_PIN = "8.8.8.8"


def _encode_name(name: str) -> bytes:
    out = bytearray()
    for label in (name or "").strip(".").lower().split("."):
        if not label:
            continue
        raw = label.encode("ascii", errors="ignore")
        if len(raw) > 63:
            raw = raw[:63]
        out.append(len(raw))
        out.extend(raw)
    out.append(0)
    return bytes(out)


def _parse_name(buf: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    jumped = False
    pos = offset
    end = offset
    seen = 0
    while pos < len(buf) and seen < 64:
        length = buf[pos]
        if length == 0:
            pos += 1
            if not jumped:
                end = pos
            break
        if length & 0xC0 == 0xC0:
            if pos + 1 >= len(buf):
                raise ValueError("truncated DNS pointer")
            pointer = ((length & 0x3F) << 8) | buf[pos + 1]
            if not jumped:
                end = pos + 2
            pos = pointer
            jumped = True
            seen += 1
            continue
        pos += 1
        if pos + length > len(buf):
            raise ValueError("truncated DNS label")
        labels.append(buf[pos : pos + length].decode("ascii", errors="ignore").lower())
        pos += length
        if not jumped:
            end = pos
        seen += 1
    return ".".join(labels), end


def build_query(name: str, *, qid: int = 0xBEEF, qtype: int = 1) -> bytes:
    """DNS query for ``name`` (default A / IN)."""
    header = struct.pack("!HHHHHH", qid & 0xFFFF, 0x0100, 1, 0, 0, 0)
    return header + _encode_name(name) + struct.pack("!HH", qtype, 1)


def parse_a_answers(packet: bytes) -> list[str]:
    """Extract A RDATA strings from a DNS response packet."""
    if len(packet) < 12:
        return []
    _qid, flags, qdcount, ancount, _nscount, _arcount = struct.unpack(
        "!HHHHHH", packet[:12]
    )
    if (flags & 0x8000) == 0:
        return []
    pos = 12
    for _ in range(qdcount):
        _name, pos = _parse_name(packet, pos)
        pos += 4  # QTYPE + QCLASS
        if pos > len(packet):
            return []
    answers: list[str] = []
    for _ in range(ancount):
        _name, pos = _parse_name(packet, pos)
        if pos + 10 > len(packet):
            break
        rtype, _rclass, _ttl, rdlen = struct.unpack("!HHIH", packet[pos : pos + 10])
        pos += 10
        if pos + rdlen > len(packet):
            break
        rdata = packet[pos : pos + rdlen]
        pos += rdlen
        if rtype == 1 and rdlen == 4:
            answers.append(socket.inet_ntoa(rdata))
    return answers


def query_a(
    name: str,
    *,
    nameserver: tuple[str, int],
    timeout: float = 2.0,
    qid: int = 0xBEEF,
) -> list[str]:
    """UDP A query against ``nameserver`` (host, port). No system resolver."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(build_query(name, qid=qid), nameserver)
        data, _addr = sock.recvfrom(4096)
    finally:
        sock.close()
    return parse_a_answers(data)


class HostileDnsServer:
    """Loopback UDP DNS that answers configured hostnames with hostile A RDATA."""

    def __init__(
        self,
        records: dict[str, list[str]] | None = None,
        *,
        bind_host: str = "127.0.0.1",
    ) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, list[str]] = {
            (k or "").strip(".").lower(): list(v)
            for k, v in (records or {}).items()
        }
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._bind_host = bind_host
        self.port = 0
        self.query_count = 0
        self.last_qnames: list[str] = []

    def set_records(self, records: dict[str, list[str]]) -> None:
        with self._lock:
            self._records = {
                (k or "").strip(".").lower(): list(v) for k, v in records.items()
            }

    def flip(self, name: str, ips: list[str]) -> None:
        key = (name or "").strip(".").lower()
        with self._lock:
            self._records[key] = list(ips)

    @property
    def nameserver(self) -> tuple[str, int]:
        if not self.port:
            raise RuntimeError("hostile DNS server is not started")
        return (self._bind_host, self.port)

    def start(self) -> tuple[str, int]:
        if self._sock is not None:
            return self.nameserver
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind((self._bind_host, 0))
        sock.settimeout(0.3)
        self._sock = sock
        self.port = int(sock.getsockname()[1])
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._serve,
            name="prometheus-hostile-dns",
            daemon=True,
        )
        self._thread.start()
        return self.nameserver

    def stop(self) -> None:
        self._stop.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self.port = 0

    def _serve(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                reply = self._build_reply(data)
            except Exception:
                continue
            if reply:
                try:
                    sock.sendto(reply, addr)
                except OSError:
                    return

    def _build_reply(self, query: bytes) -> bytes | None:
        if len(query) < 12:
            return None
        qid, flags, qdcount, _anc, _nsc, _arc = struct.unpack("!HHHHHH", query[:12])
        if qdcount < 1:
            return None
        qname, pos = _parse_name(query, 12)
        if pos + 4 > len(query):
            return None
        qtype, qclass = struct.unpack("!HH", query[pos : pos + 4])
        question = query[12 : pos + 4]
        with self._lock:
            ips = list(self._records.get(qname.lower(), []))
            self.query_count += 1
            self.last_qnames.append(qname.lower())
        # Always respond (RA); NXDOMAIN-style empty answers when unknown.
        rcode = 0
        answers = bytearray()
        ancount = 0
        if qtype == 1 and qclass == 1:
            for ip in ips:
                try:
                    packed = socket.inet_aton(ip)
                except OSError:
                    continue
                # Pointer to question name at offset 12.
                answers.extend(struct.pack("!HHHIH", 0xC00C, 1, 1, 30, 4))
                answers.extend(packed)
                ancount += 1
        header = struct.pack(
            "!HHHHHH",
            qid,
            0x8180 | rcode,  # response + recursion available
            1,
            ancount,
            0,
            0,
        )
        return header + question + bytes(answers)


def _gai_from_ips(ips: list[str]) -> Callable[..., list]:
    """Build a getaddrinfo stand-in that returns the wire-learned IPs."""

    def fake(host, *args, **kwargs):  # noqa: ANN001
        out = []
        for ip in ips:
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            family = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
            out.append((family, socket.SOCK_STREAM, 6, "", (ip, 0)))
        if not out:
            raise socket.gaierror(11001, "getaddrinfo failed")
        return out

    return fake


@dataclass
class HostileDnsDenyProof:
    """Structured proof for Wave42 evidence / tests."""

    ok: bool
    wire_hostile_answers: list[str] = field(default_factory=list)
    wire_metadata_answers: list[str] = field(default_factory=list)
    wire_mixed_answers: list[str] = field(default_factory=list)
    classify_hostile: str = ""
    classify_metadata: str = ""
    classify_mixed: str = ""
    continue_hostile_aborted: bool = False
    continue_metadata_aborted: bool = False
    continue_mixed_aborted: bool = False
    connect_hostile_pin_forbidden: bool = False
    rebind_first_public: list[str] = field(default_factory=list)
    rebind_second_private: list[str] = field(default_factory=list)
    rebind_pin_kept_public: bool = False
    rebind_connect_dialed_pin: list[tuple[str, int]] = field(default_factory=list)
    rebind_post_flip_classify_private: bool = False
    nameserver: tuple[str, int] = ("", 0)
    elevation_required: bool = False
    claims_chromium_system_dns: bool = False
    claims_real_internet_hostile_dns: bool = False
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "wire_hostile_answers": list(self.wire_hostile_answers),
            "wire_metadata_answers": list(self.wire_metadata_answers),
            "wire_mixed_answers": list(self.wire_mixed_answers),
            "classify_hostile": self.classify_hostile,
            "classify_metadata": self.classify_metadata,
            "classify_mixed": self.classify_mixed,
            "continue_hostile_aborted": self.continue_hostile_aborted,
            "continue_metadata_aborted": self.continue_metadata_aborted,
            "continue_mixed_aborted": self.continue_mixed_aborted,
            "connect_hostile_pin_forbidden": self.connect_hostile_pin_forbidden,
            "rebind_first_public": list(self.rebind_first_public),
            "rebind_second_private": list(self.rebind_second_private),
            "rebind_pin_kept_public": self.rebind_pin_kept_public,
            "rebind_connect_dialed_pin": list(self.rebind_connect_dialed_pin),
            "rebind_post_flip_classify_private": self.rebind_post_flip_classify_private,
            "nameserver": list(self.nameserver),
            "elevation_required": self.elevation_required,
            "claims_chromium_system_dns": self.claims_chromium_system_dns,
            "claims_real_internet_hostile_dns": self.claims_real_internet_hostile_dns,
            "detail": self.detail,
        }


def _connect_forbidden_for_pin(host: str, pin_ip: str) -> bool:
    """CONNECT to ``host`` with a blocked pin must 403 and never dial."""
    from agents.browser_use.https_pin_proxy import HttpsPinProxy, HttpsPinTable

    dialed: list[tuple[str, int]] = []

    def dial(ip: str, port: int) -> socket.socket:
        dialed.append((ip, port))
        raise AssertionError("must not dial hostile pin")

    pins = HttpsPinTable()
    pins.remember(host, pin_ip)
    proxy = HttpsPinProxy(pins, dial=dial)
    try:
        url = proxy.start()
        port = int(url.rsplit(":", 1)[1])
        client = socket.create_connection(("127.0.0.1", port), timeout=2.0)
        try:
            target = f"{host}:443".encode("ascii")
            client.sendall(
                b"CONNECT " + target + b" HTTP/1.1\r\nHost: " + target + b"\r\n\r\n"
            )
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 4096:
                chunk = client.recv(256)
                if not chunk:
                    break
                resp += chunk
        finally:
            client.close()
        return resp.startswith(b"HTTP/1.1 403") and dialed == []
    finally:
        proxy.stop()


def _connect_dials_pin(host: str, pin_ip: str) -> list[tuple[str, int]]:
    """CONNECT must dial the registered public pin (rebind cannot move dial)."""
    from agents.browser_use.https_pin_proxy import HttpsPinProxy, HttpsPinTable

    dialed: list[tuple[str, int]] = []

    def dial(ip: str, port: int) -> socket.socket:
        dialed.append((ip, port))
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        local_port = srv.getsockname()[1]

        def accept_once() -> None:
            conn, _ = srv.accept()
            conn.close()
            srv.close()

        threading.Thread(target=accept_once, daemon=True).start()
        return socket.create_connection(("127.0.0.1", local_port), timeout=2.0)

    pins = HttpsPinTable()
    pins.remember(host, pin_ip)
    proxy = HttpsPinProxy(pins, dial=dial)
    try:
        url = proxy.start()
        port = int(url.rsplit(":", 1)[1])
        client = socket.create_connection(("127.0.0.1", port), timeout=2.0)
        try:
            target = f"{host}:443".encode("ascii")
            client.sendall(
                b"CONNECT " + target + b" HTTP/1.1\r\nHost: " + target + b"\r\n\r\n"
            )
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 4096:
                chunk = client.recv(256)
                if not chunk:
                    break
                resp += chunk
        finally:
            client.close()
        if not resp.startswith(b"HTTP/1.1 200"):
            return []
        return list(dialed)
    finally:
        proxy.stop()


def prove_public_hostile_dns_deny() -> HostileDnsDenyProof:
    """Run the full Wave42 synthetic without elevation.

    Wire DNS answers feed product classify / continue / CONNECT deny paths.
    """
    from unittest.mock import patch

    from tools.web_research import (
        EGRESS_PRIVATE_ADDRESS,
        classify_browser_egress,
        pinned_browser_continue,
    )

    proof = HostileDnsDenyProof(ok=False)
    server = HostileDnsServer(
        {
            DEFAULT_HOSTILE_NAME: [HOSTILE_RFC1918],
            DEFAULT_METADATA_NAME: [HOSTILE_METADATA],
            DEFAULT_MIXED_NAME: [PUBLIC_PIN, HOSTILE_LOOPBACK],
            DEFAULT_REBIND_NAME: [PUBLIC_PIN],
        }
    )
    try:
        ns = server.start()
        proof.nameserver = ns

        # --- Wire protocol: hostile / metadata / mixed ---
        proof.wire_hostile_answers = query_a(DEFAULT_HOSTILE_NAME, nameserver=ns)
        proof.wire_metadata_answers = query_a(DEFAULT_METADATA_NAME, nameserver=ns)
        proof.wire_mixed_answers = query_a(DEFAULT_MIXED_NAME, nameserver=ns)

        if proof.wire_hostile_answers != [HOSTILE_RFC1918]:
            proof.detail = f"hostile wire mismatch: {proof.wire_hostile_answers}"
            return proof
        if proof.wire_metadata_answers != [HOSTILE_METADATA]:
            proof.detail = f"metadata wire mismatch: {proof.wire_metadata_answers}"
            return proof
        if set(proof.wire_mixed_answers) != {PUBLIC_PIN, HOSTILE_LOOPBACK}:
            proof.detail = f"mixed wire mismatch: {proof.wire_mixed_answers}"
            return proof

        # --- Product classify / continue on wire-learned IPs ---
        with patch(
            "tools.web_research.socket.getaddrinfo",
            _gai_from_ips(proof.wire_hostile_answers),
        ):
            proof.classify_hostile = classify_browser_egress(
                f"https://{DEFAULT_HOSTILE_NAME}/"
            )
            proof.continue_hostile_aborted = (
                pinned_browser_continue(f"https://{DEFAULT_HOSTILE_NAME}/") is None
            )
        with patch(
            "tools.web_research.socket.getaddrinfo",
            _gai_from_ips(proof.wire_metadata_answers),
        ):
            proof.classify_metadata = classify_browser_egress(
                f"http://{DEFAULT_METADATA_NAME}/latest/meta-data/"
            )
            proof.continue_metadata_aborted = (
                pinned_browser_continue(
                    f"http://{DEFAULT_METADATA_NAME}/latest/meta-data/"
                )
                is None
            )
        with patch(
            "tools.web_research.socket.getaddrinfo",
            _gai_from_ips(proof.wire_mixed_answers),
        ):
            proof.classify_mixed = classify_browser_egress(
                f"http://{DEFAULT_MIXED_NAME}/"
            )
            proof.continue_mixed_aborted = (
                pinned_browser_continue(f"http://{DEFAULT_MIXED_NAME}/") is None
            )

        if proof.classify_hostile != EGRESS_PRIVATE_ADDRESS:
            proof.detail = f"hostile classify={proof.classify_hostile}"
            return proof
        if proof.classify_metadata != EGRESS_PRIVATE_ADDRESS:
            proof.detail = f"metadata classify={proof.classify_metadata}"
            return proof
        if proof.classify_mixed != EGRESS_PRIVATE_ADDRESS:
            proof.detail = f"mixed classify={proof.classify_mixed}"
            return proof
        if not (
            proof.continue_hostile_aborted
            and proof.continue_metadata_aborted
            and proof.continue_mixed_aborted
        ):
            proof.detail = "continue did not abort on hostile wire answers"
            return proof

        proof.connect_hostile_pin_forbidden = _connect_forbidden_for_pin(
            DEFAULT_HOSTILE_NAME, HOSTILE_RFC1918
        )
        if not proof.connect_hostile_pin_forbidden:
            proof.detail = "CONNECT did not 403 hostile pin"
            return proof

        # --- Rebind after pin: first public wire → pin; flip to private ---
        proof.rebind_first_public = query_a(DEFAULT_REBIND_NAME, nameserver=ns)
        if proof.rebind_first_public != [PUBLIC_PIN]:
            proof.detail = f"rebind first={proof.rebind_first_public}"
            return proof

        from agents.browser_use.https_pin_proxy import HttpsPinTable

        pins = HttpsPinTable()
        with patch(
            "tools.web_research.socket.getaddrinfo",
            _gai_from_ips(proof.rebind_first_public),
        ):
            pinned = pinned_browser_continue(
                f"https://{DEFAULT_REBIND_NAME}/page", pin_table=pins
            )
        if pinned != ("", {}):
            proof.detail = f"rebind pin continue unexpected: {pinned}"
            return proof
        if pins.lookup(DEFAULT_REBIND_NAME) != PUBLIC_PIN:
            proof.detail = "rebind pin table missed public IP"
            return proof
        proof.rebind_pin_kept_public = True

        server.flip(DEFAULT_REBIND_NAME, [HOSTILE_METADATA])
        proof.rebind_second_private = query_a(
            DEFAULT_REBIND_NAME, nameserver=ns, qid=0xBEE2
        )
        if proof.rebind_second_private != [HOSTILE_METADATA]:
            proof.detail = f"rebind second={proof.rebind_second_private}"
            return proof

        with patch(
            "tools.web_research.socket.getaddrinfo",
            _gai_from_ips(proof.rebind_second_private),
        ):
            proof.rebind_post_flip_classify_private = (
                classify_browser_egress(f"https://{DEFAULT_REBIND_NAME}/page")
                == EGRESS_PRIVATE_ADDRESS
            )
        if not proof.rebind_post_flip_classify_private:
            proof.detail = "post-flip classify did not refuse"
            return proof

        # CONNECT still dials the *original* public pin (TOCTOU closed).
        proof.rebind_connect_dialed_pin = _connect_dials_pin(
            DEFAULT_REBIND_NAME, PUBLIC_PIN
        )
        if proof.rebind_connect_dialed_pin != [(PUBLIC_PIN, 443)]:
            proof.detail = (
                f"CONNECT dial after rebind={proof.rebind_connect_dialed_pin}"
            )
            return proof

        proof.ok = True
        proof.detail = (
            "public hostile DNS deny synthetic Done (tree): wire UDP answers "
            "refused by classify/continue/CONNECT; rebind-after-pin dials pinned "
            "public IP. Not Chromium system DNS / real internet / elevated firewall."
        )
        return proof
    finally:
        server.stop()


def platform_dns_guarantees() -> dict[str, Any]:
    """Honest DNS residual marker for registry / tests."""
    return {
        "public_hostile_dns_synthetic": True,
        "public_hostile_dns_real_internet": False,
        "chromium_system_dns_hijack": False,
        "elevation_required": False,
        "note": (
            "Wave42 loopback UDP hostile DNS deny synthetic closes the in-repo "
            "public-hostile-DNS residual. Real internet rebind and forcing "
            "Chromium onto a hostile resolver remain out of scope."
        ),
    }
