"""Needle QA on NPU after remove_chunking.

Chunk catalog / agentic open arms lost the n≥100 battery (best baseline was
no_chunk at 0.16; no chunk arm cleared 0.95×). This probe keeps the full-inline
path only.

    python -m benchmarks.artifact_quality
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from benchmarks.catalog import DATA

NEEDLE = "VERDICT-82"
RATE = "0.0825"
QUESTION = (
    "What result code and expected rate does the text report? "
    "Reply with those two values on one line."
)


def _document() -> str:
    filler = "\n".join(f"notes about module {i:03d} with no result." for i in range(20))
    return (
        f"The release code is {NEEDLE}.\n{filler}\n"
        f"The expected rate for that release is {RATE}.\n"
    )


def _score(text: str) -> dict:
    body = text or ""
    low = body.lower()
    return {
        "has_code": NEEDLE.lower() in low,
        "has_rate": RATE in body,
        "passed": NEEDLE.lower() in low and RATE in body,
        "chars": len(body),
        "final_head": body[:240],
    }


def run() -> dict:
    from agents.npu_runtime import generate
    from memory.tokens import estimate_tokens

    document = _document()
    user = f"{QUESTION}\n\nText:\n{document}"
    messages = [
        {"role": "system", "content": "Answer from the text. One line, the two values."},
        {"role": "user", "content": user},
    ]
    t0 = time.time()
    text = generate(messages, max_new_tokens=40) or ""
    seconds = round(time.time() - t0, 1)
    scored = _score(text)
    row = {
        "mode": "full",
        "chunking_removed": True,
        "seconds": seconds,
        "prompt_tokens": estimate_tokens(user),
        "reply": text[:400],
        **scored,
    }
    out = {
        "ok": True,
        "decision": "remove_chunking",
        "modes": {"full": row},
    }
    DATA.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = DATA / f"artifact_quality_{stamp}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    (DATA / "artifact_quality_last.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":
    result = run()
    modes = (result or {}).get("modes") or {}
    full = modes.get("full") or {}
    raise SystemExit(0 if full.get("passed") else 1)
