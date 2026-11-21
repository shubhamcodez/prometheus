"""F24 Wave42: public hostile DNS deny synthetic (UDP wire, no elevation).

Does **not** claim: Chromium/system DNS hijack, real internet hostile DNS,
always-on elevated firewall, Landlock/Seatbelt, Authenticode, clean-lab VM,
leap, or Actions Go. F24 remains Partial for elevated / other-OS residual.
"""
from __future__ import annotations

import socket
import unittest

from agents.browser_use.hostile_dns_synthetic import (
    DEFAULT_HOSTILE_NAME,
    DEFAULT_METADATA_NAME,
    DEFAULT_MIXED_NAME,
    DEFAULT_REBIND_NAME,
    HOSTILE_CGNAT,
    HOSTILE_LOOPBACK,
    HOSTILE_METADATA,
    HOSTILE_RFC1918,
    PUBLIC_PIN,
    HostileDnsServer,
    build_query,
    parse_a_answers,
    platform_dns_guarantees,
    prove_public_hostile_dns_deny,
    query_a,
)


class HostileDnsWireCodecTests(unittest.TestCase):
    def test_build_and_parse_roundtrip_via_server(self):
        server = HostileDnsServer({DEFAULT_HOSTILE_NAME: [HOSTILE_RFC1918]})
        try:
            ns = server.start()
            answers = query_a(DEFAULT_HOSTILE_NAME, nameserver=ns)
            self.assertEqual(answers, [HOSTILE_RFC1918])
            self.assertGreaterEqual(server.query_count, 1)
            self.assertIn(DEFAULT_HOSTILE_NAME, server.last_qnames)
        finally:
            server.stop()

    def test_parse_a_answers_empty_on_truncated(self):
        self.assertEqual(parse_a_answers(b""), [])
        self.assertEqual(parse_a_answers(build_query("x.test")[:8]), [])

    def test_unknown_name_returns_empty_answer_set(self):
        server = HostileDnsServer({})
        try:
            ns = server.start()
            self.assertEqual(query_a("missing.prometheus.test", nameserver=ns), [])
        finally:
            server.stop()

    def test_flip_changes_subsequent_wire_answers(self):
        server = HostileDnsServer({DEFAULT_REBIND_NAME: [PUBLIC_PIN]})
        try:
            ns = server.start()
            self.assertEqual(query_a(DEFAULT_REBIND_NAME, nameserver=ns), [PUBLIC_PIN])
            server.flip(DEFAULT_REBIND_NAME, [HOSTILE_METADATA])
            self.assertEqual(
                query_a(DEFAULT_REBIND_NAME, nameserver=ns, qid=0x1111),
                [HOSTILE_METADATA],
            )
        finally:
            server.stop()


class HostileDnsDenyProofTests(unittest.TestCase):
    def test_platform_dns_guarantees_honest(self):
        g = platform_dns_guarantees()
        self.assertTrue(g["public_hostile_dns_synthetic"])
        self.assertFalse(g["public_hostile_dns_real_internet"])
        self.assertFalse(g["chromium_system_dns_hijack"])
        self.assertFalse(g["elevation_required"])

    def test_prove_public_hostile_dns_deny_full_matrix(self):
        proof = prove_public_hostile_dns_deny()
        self.assertTrue(proof.ok, proof.detail)
        self.assertEqual(proof.wire_hostile_answers, [HOSTILE_RFC1918])
        self.assertEqual(proof.wire_metadata_answers, [HOSTILE_METADATA])
        self.assertEqual(set(proof.wire_mixed_answers), {PUBLIC_PIN, HOSTILE_LOOPBACK})
        self.assertEqual(proof.classify_hostile, "PRIVATE_ADDRESS")
        self.assertEqual(proof.classify_metadata, "PRIVATE_ADDRESS")
        self.assertEqual(proof.classify_mixed, "PRIVATE_ADDRESS")
        self.assertTrue(proof.continue_hostile_aborted)
        self.assertTrue(proof.continue_metadata_aborted)
        self.assertTrue(proof.continue_mixed_aborted)
        self.assertTrue(proof.connect_hostile_pin_forbidden)
        self.assertEqual(proof.rebind_first_public, [PUBLIC_PIN])
        self.assertEqual(proof.rebind_second_private, [HOSTILE_METADATA])
        self.assertTrue(proof.rebind_pin_kept_public)
        self.assertEqual(proof.rebind_connect_dialed_pin, [(PUBLIC_PIN, 443)])
        self.assertTrue(proof.rebind_post_flip_classify_private)
        self.assertEqual(proof.nameserver[0], "127.0.0.1")
        self.assertGreater(proof.nameserver[1], 0)
        self.assertFalse(proof.elevation_required)
        self.assertFalse(proof.claims_chromium_system_dns)
        self.assertFalse(proof.claims_real_internet_hostile_dns)

    def test_cgnat_and_loopback_wire_answers_also_refuse(self):
        """Extra hostile classes on the same UDP synthetic path."""
        from unittest.mock import patch

        from agents.browser_use.hostile_dns_synthetic import _gai_from_ips
        from tools.web_research import EGRESS_PRIVATE_ADDRESS, classify_browser_egress

        server = HostileDnsServer(
            {
                "cgnat.prometheus.test": [HOSTILE_CGNAT],
                "loop.prometheus.test": [HOSTILE_LOOPBACK],
            }
        )
        try:
            ns = server.start()
            for name, expect in (
                ("cgnat.prometheus.test", HOSTILE_CGNAT),
                ("loop.prometheus.test", HOSTILE_LOOPBACK),
            ):
                answers = query_a(name, nameserver=ns)
                self.assertEqual(answers, [expect], name)
                with patch(
                    "tools.web_research.socket.getaddrinfo",
                    _gai_from_ips(answers),
                ):
                    self.assertEqual(
                        classify_browser_egress(f"http://{name}/"),
                        EGRESS_PRIVATE_ADDRESS,
                        name,
                    )
        finally:
            server.stop()

    def test_server_binds_loopback_only(self):
        server = HostileDnsServer({DEFAULT_HOSTILE_NAME: [HOSTILE_RFC1918]})
        try:
            host, port = server.start()
            self.assertEqual(host, "127.0.0.1")
            # Confirm the socket is not on a non-loopback bind.
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.settimeout(0.5)
                sock.sendto(build_query(DEFAULT_HOSTILE_NAME), (host, port))
                data, addr = sock.recvfrom(4096)
            finally:
                sock.close()
            self.assertEqual(addr[0], "127.0.0.1")
            self.assertEqual(parse_a_answers(data), [HOSTILE_RFC1918])
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
