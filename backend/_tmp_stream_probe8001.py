import json
import urllib.request
from pathlib import Path

token = Path(r"C:\Users\007sh\AppData\Roaming\Prometheus\secrets\prometheus-api-token").read_text().strip()
body = json.dumps({"message": "hi", "chat_id": None}).encode()
req = urllib.request.Request(
    "http://127.0.0.1:8001/chat/send-message/stream",
    data=body,
    headers={"Content-Type": "application/json", "X-Prometheus-Token": token},
    method="POST",
)
print("requesting 8001…", flush=True)
with urllib.request.urlopen(req, timeout=120) as r:
    print("status", r.status, flush=True)
    data = r.read().decode("utf-8", errors="replace")
    print(data[:4000], flush=True)
    print("LEN", len(data), "has_done", '"done"' in data, flush=True)
