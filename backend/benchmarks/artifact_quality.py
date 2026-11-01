"""Quality when the model picks chunks instead of reading a short head.

Fifteen chunks. The release code is in the first and the rate is in the last.
Neither value is in the preview line. Modes:

- full: the whole note is in the prompt
- catalog: previews only
- agentic: the NPU names the chunks, those bodies are loaded, then it answers

    python -m benchmarks.artifact_quality
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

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


def _block(lead: str, secret: str = "") -> str:
    core = lead.rstrip() + "\n" + ("y" * 80) + "\n" + (secret + "\n" if secret else "")
    if len(core) > 799:
        return core[:799] + "\n"
    return core + ("y" * (799 - len(core))) + "\n"


def _document() -> str:
    pieces = [_block("This chunk states the release code.", NEEDLE)]
    pieces.extend(_block(f"Filler notes for module {i:02d}.") for i in range(2, 15))
    pieces.append(_block("This chunk states the expected rate.", RATE))
    return "".join(pieces)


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


def _ask(user: str) -> tuple[str, float, int]:
    from agents.npu_runtime import generate
    from memory.tokens import estimate_tokens

    messages = [
        {"role": "system", "content": "Answer from the text. One line, the two values."},
        {"role": "user", "content": user},
    ]
    t0 = time.time()
    text = generate(messages, max_new_tokens=40)
    tokens = estimate_tokens(user)
    return text or "", round(time.time() - t0, 1), tokens


def run() -> dict:
    from agents.npu_runtime import generate
    from tools.artifact_store import prompt_handle
    from tools.chunk_lookup import open_relevant

    document = _document()
    rows = []
    with tempfile.TemporaryDirectory() as td:
        with patch("tools.artifact_store.data_root", return_value=Path(td)):
            catalog = prompt_handle(document, name="report.txt", run_id="bench")
            print(
                f"catalog has code={NEEDLE in catalog} rate={RATE in catalog} chars={len(catalog)}",
                flush=True,
            )
            for mode, shown in (("full", document), ("catalog", catalog)):
                print(f"[{mode}] generating", flush=True)
                text, seconds, tokens = _ask(shown + "\n\n" + QUESTION)
                score = _score(text)
                score.update({"mode": mode, "seconds": seconds, "prompt_tokens": tokens, "chunks": [], "how": ""})
                rows.append(score)
                print(f"[{mode}] passed={score['passed']} seconds={seconds} reply={score['final_head']!r}", flush=True)

            print("[agentic] selecting chunks", flush=True)
            t0 = time.time()

            def _complete(messages):
                return generate(messages, max_new_tokens=40)

            opened = open_relevant(QUESTION, catalog, provider="npu", complete=_complete)
            select_s = round(time.time() - t0, 1)
            print(
                f"[agentic] how={opened.get('how')} chunks={opened.get('chunks')} seconds={select_s}",
                flush=True,
            )
            context = (opened.get("content") or "") + "\n\n" + QUESTION
            print("[agentic] answering", flush=True)
            text, seconds, tokens = _ask(context)
            score = _score(text)
            score.update(
                {
                    "mode": "agentic",
                    "seconds": round(select_s + seconds, 1),
                    "prompt_tokens": tokens,
                    "chunks": opened.get("chunks") or [],
                    "how": opened.get("how") or "",
                    "opened_has_code": NEEDLE in (opened.get("content") or ""),
                    "opened_has_rate": RATE in (opened.get("content") or ""),
                }
            )
            rows.append(score)
            print(f"[agentic] passed={score['passed']} seconds={score['seconds']} reply={score['final_head']!r}", flush=True)

    summary = {
        "model": "phi-3.5-mini-instruct-onnx-qnn",
        "device": "htp",
        "rows": rows,
        "passed": sum(1 for row in rows if row["passed"]),
        "total": len(rows),
    }
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "artifact_quality_last.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({"passed": summary["passed"], "total": summary["total"]}), flush=True)
    return summary


if __name__ == "__main__":
    run()
