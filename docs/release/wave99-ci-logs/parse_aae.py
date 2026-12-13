from pathlib import Path
import xml.etree.ElementTree as ET, json
p=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-aae5fa3\pytest-junit\pytest-junit.xml")
root=ET.parse(p).getroot()
fails=[]
for tc in root.iter("testcase"):
    f=tc.find("failure")
    if f is not None:
        msg=(f.get("message") or "")[:160].replace("\n"," ")
        fails.append((f"{tc.get('classname').split('.')[-1]}::{tc.get('name')}", msg))
print("fail_count", len(fails))
for n,m in fails:
    print("---"); print(n); print(m)
off=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-aae5fa3\offline-eval\backend\benchmarks\harness_goal\last_result.json")
data=json.loads(off.read_text(encoding="utf-8"))
print("offline_passed", data.get("passed"))
print("security", [(s.get("ok"), s.get("returncode")) for s in (data.get("security") or [])])
