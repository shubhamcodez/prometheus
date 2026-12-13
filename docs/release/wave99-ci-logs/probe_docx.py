from tools.python_sandbox import run_sandboxed_python
code = """
import docx, pathlib
p = pathlib.Path(docx.__file__).parent / "templates" / "default.docx"
print("exists", p.exists())
print("path", p)
try:
    data = p.read_bytes()[:20]
    print("bytes", len(data))
except Exception as e:
    print("read_err", type(e).__name__, e)
from docx import Document
d = Document()
d.add_paragraph("hi")
d.save("brief.docx")
print("saved")
"""
r = run_sandboxed_python(code, timeout_sec=30)
print("ok", r.get("ok"))
print("err", r.get("error"))
print("stdout", r.get("stdout"))
