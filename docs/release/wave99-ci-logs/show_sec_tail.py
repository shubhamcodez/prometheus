import json
from pathlib import Path
p=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-ea8fa02\offline-eval\backend\benchmarks\harness_goal\last_result.json")
data=json.loads(p.read_text(encoding="utf-8"))
tail=data["security"][0]["tail"]
# print last 3500 chars
print(tail[-3500:])
