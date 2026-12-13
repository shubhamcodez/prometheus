from tools.python_sandbox import run_sandboxed_python
code = """
from pptx import Presentation
p = Presentation()
print("ok slides", len(p.slides))
"""
r = run_sandboxed_python(code, timeout_sec=30)
print("ok", r.get("ok"))
print("err", (r.get("error") or "")[:400])
