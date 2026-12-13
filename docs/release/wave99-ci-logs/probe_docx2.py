from tools.python_sandbox import run_sandboxed_python
code = """
from docx import Document
d = Document()
d.add_paragraph("hi")
d.save("brief.docx")
print("saved")
"""
r = run_sandboxed_python(code, timeout_sec=30)
print("ok", r.get("ok"))
print("err", (r.get("error") or "")[:500])
print("stdout", r.get("stdout"))
print("tb", (r.get("traceback") or "")[:800])
