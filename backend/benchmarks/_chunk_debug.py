import tempfile
from pathlib import Path
from unittest.mock import patch

from tools.artifact_store import chunk_index, prompt_handle, read_chunks
from tools.chunk_lookup import open_relevant


def block(lead, secret=""):
    core = lead.rstrip() + "\n" + ("y" * 80) + "\n" + (secret + "\n" if secret else "")
    if len(core) > 799:
        return core[:799] + "\n"
    return core + ("y" * (799 - len(core))) + "\n"


pieces = [block("This chunk states the release code.", "VERDICT-82")]
pieces.extend(block(f"ONLY-FILLER-{i}.") for i in range(2, 15))
pieces.append(block("This chunk states the expected rate.", "0.0825"))
document = "".join(pieces)
with tempfile.TemporaryDirectory() as td:
    with patch("tools.artifact_store.data_root", return_value=Path(td)):
        catalog = prompt_handle(document, name="report.txt", run_id="run1")
        opened = open_relevant(
            "What result code and expected rate does the text report?",
            catalog,
            complete=lambda _messages: '{"chunks":["c01","c15"]}',
        )
        print("keys", opened)
        print("direct", read_chunks("report.txt", ["c01", "c15"], run_id="run1").get("ok"))
        print("index", len(chunk_index("report.txt", run_id="run1")))
        print("has secret", "VERDICT-82" in (Path(td) / "prometheus-artifacts" / "run1" / "report-c01.txt").read_text(encoding="utf-8"))
