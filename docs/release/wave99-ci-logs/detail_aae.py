from pathlib import Path
import xml.etree.ElementTree as ET
p=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-aae5fa3\pytest-junit\pytest-junit.xml")
root=ET.parse(p).getroot()
for tc in root.iter("testcase"):
    f=tc.find("failure")
    if f is None: continue
    name=tc.get("name")
    if name in ("test_run_host_probes_ok_on_detected_windows","test_open_checkpointer_reuses_handle","test_pytest_style_still_runs","test_minilm_scores_the_refund_passage_above_the_weather","test_list_rereads_only_the_chat_that_changed"):
        print("="*60, name)
        print((f.text or f.get("message") or "")[:1200])
