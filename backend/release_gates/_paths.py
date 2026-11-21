"""Resolve normative architecture contract paths (Master Spec Appendix C.1)."""
from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ARCHITECTURE_DIR = REPO_ROOT / "docs" / "architecture"

PLATFORM_CAPABILITIES_YAML = ARCHITECTURE_DIR / "supported-platform-capabilities.yaml"
CLAIM_ELIGIBILITY_YAML = ARCHITECTURE_DIR / "learning-claim-eligibility.yaml"
A11Y_READINESS_YAML = ARCHITECTURE_DIR / "accessibility-readiness.yaml"
PILOT_PROTOCOL_YAML = ARCHITECTURE_DIR / "learning-pilot-protocol.yaml"
