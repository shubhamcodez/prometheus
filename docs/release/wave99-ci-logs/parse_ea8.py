from pathlib import Path
import xml.etree.ElementTree as ET, json
p=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-ea8fa02\pytest-junit\pytest-junit.xml")
root=ET.parse(p).getroot()
fails=[]
for tc in root.iter("testcase"):
    f=tc.find("failure")
    if f is not None:
        fails.append(f"{tc.get('classname').split('.')[-1]}::{tc.get('name')}")
print("fail_count", len(fails))
for x in fails: print(x)
off=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-ea8fa02\offline-eval\backend\benchmarks\harness_goal\last_result.json")
data=json.loads(off.read_text(encoding="utf-8"))
sec=data.get("security") or []
print("offline_passed", data.get("passed"))
print("security_ok", [(s.get("ok"), s.get("returncode"), (s.get("tail") or "")[-200:]) for s in sec])
