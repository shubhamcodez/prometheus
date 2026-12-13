import xml.etree.ElementTree as ET

root = ET.parse(r"D:\JARVIS\docs\release\wave98-ci-logs\junit\pytest-junit.xml").getroot()
fails = []
for tc in root.iter("testcase"):
    node = tc.find("failure")
    if node is None:
        node = tc.find("error")
    if node is None:
        continue
    msg = (node.get("message") or "")[:220]
    fails.append((tc.get("classname") or "", tc.get("name") or "", msg))
print("fail_count", len(fails))
for c, n, m in fails:
    print(f"- {c}::{n}")
    print(f"  {m.replace(chr(10), ' ')}")
