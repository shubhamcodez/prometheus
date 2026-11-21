"""One-shot helper for offline F20 evidence; not imported by product code."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

here = Path(__file__).resolve().parent
candidates = [here / "pytest-junit.xml", here.parent.parent.parent / "test-artifacts" / "pytest-junit.xml"]
path = next((p for p in candidates if p.exists()), None)
if path is None:
    print("no junit")
    raise SystemExit(1)

root = ET.parse(path).getroot()
suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
tests = failures = errors = skipped = 0
fails: list[str] = []
for suite in suites:
    tests += int(suite.attrib.get("tests") or 0)
    failures += int(suite.attrib.get("failures") or 0)
    errors += int(suite.attrib.get("errors") or 0)
    skipped += int(suite.attrib.get("skipped") or 0)
    for case in suite.findall("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            fails.append(f"{case.attrib.get('classname')}::{case.attrib.get('name')}")

out = here / "pytest-junit-summary.txt"
lines = [
    f"source={path}",
    f"tests={tests} failures={failures} errors={errors} skipped={skipped}",
    f"failed_names_count={len(fails)}",
    *([f"FAIL {name}" for name in fails[:50]]),
]
out.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))
