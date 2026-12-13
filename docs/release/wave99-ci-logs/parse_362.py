from pathlib import Path
import xml.etree.ElementTree as ET, json
p=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-362d639\pytest-junit\pytest-junit.xml")
root=ET.parse(p).getroot()
fails=[]
for tc in root.iter("testcase"):
    f=tc.find("failure")
    if f is not None:
        msg=(f.get("message") or "")[:200].replace("\n"," ")
        fails.append((f"{tc.get('classname').split('.')[-1]}::{tc.get('name')}", msg))
print("fail_count", len(fails))
for n,m in fails:
    print("---"); print(n); print(m)
off=json.loads(Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-362d639\offline-eval\backend\benchmarks\harness_goal\last_result.json").read_text(encoding="utf-8"))
print("offline", off.get("passed"), [(s.get("ok"),s.get("returncode")) for s in (off.get("security") or [])])
