"""F24 Wave48: Landlock/Seatbelt prove tools wired; no fake other-OS Done."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LANDLOCK_C = ROOT / "tools" / "landlock_prove.c"
LANDLOCK_SH = ROOT / "tools" / "landlock_prove.sh"
SEATBELT_SH = ROOT / "tools" / "seatbelt_prove.sh"


class F24LandlockSeatbeltProveTests(unittest.TestCase):
    def test_prove_tools_exist(self) -> None:
        self.assertTrue(LANDLOCK_C.is_file(), LANDLOCK_C)
        self.assertTrue(LANDLOCK_SH.is_file(), LANDLOCK_SH)
        self.assertTrue(SEATBELT_SH.is_file(), SEATBELT_SH)
        text = LANDLOCK_C.read_text(encoding="utf-8")
        self.assertIn("landlock_create_ruleset", text)
        self.assertIn("landlock_linux_done", text)
        # Wave106 regression: READ_FILE must be (1ULL << 2), not << 0 (EXECUTE).
        self.assertIn("LANDLOCK_ACCESS_FS_READ_FILE (1ULL << 2)", text)
        self.assertIn("LANDLOCK_ACCESS_FS_EXECUTE (1ULL << 0)", text)
        self.assertNotIn("LANDLOCK_ACCESS_FS_READ_FILE (1ULL << 0)", text)

    def test_platform_guarantees_detect_without_inventing_done(self) -> None:
        from agents.browser_use.os_process_sandbox import platform_guarantees

        g = platform_guarantees()
        self.assertIn("landlock_prove_tools", g)
        self.assertIn("tools/landlock_prove.c", g["landlock_prove_tools"])
        # Windows: landlock_linux_done tracks prove marker/evidence (Wave106 may be true).
        if sys.platform == "win32":
            from agents.browser_use.os_process_sandbox import _landlock_linux_proved

            self.assertEqual(bool(g["landlock_linux_done"]), bool(_landlock_linux_proved()))
            self.assertFalse(g["seatbelt_macos_done"])
            self.assertIn("seatbelt_prove_tools", g)

    def test_seatbelt_evidence_explicit_when_present(self) -> None:
        evidence = ROOT / "docs" / "release" / "wave48-f24-seatbelt-prove.json"
        if not evidence.is_file():
            self.skipTest("seatbelt evidence not written")
        payload = json.loads(evidence.read_text(encoding="utf-8"))
        self.assertEqual(int(payload["wave"]), 48)
        self.assertFalse(payload.get("seatbelt_macos_done"))


if __name__ == "__main__":
    unittest.main()
