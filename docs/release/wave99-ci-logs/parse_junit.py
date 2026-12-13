import xml.etree.ElementTree as ET
from pathlib import Path

p = Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-cd976d9\pytest-junit\pytest-junit.xml")
root = ET.parse(p).getroot()
fails = []
for tc in root.iter("testcase"):
    fail = tc.find("failure")
    err = tc.find("error")
    if fail is not None or err is not None:
        msg = (fail if fail is not None else err).get("message") or ""
        fails.append((f"{tc.get('classname')}::{tc.get('name')}", msg[:180]))
print("n_fail", len(fails))
for name, msg in fails:
    print(name)
    print(" ", msg.replace("\n", " | "))
