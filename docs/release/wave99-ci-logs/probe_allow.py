# Debug _opener_package_allows for the docx template path
import os, sys
from pathlib import Path
sys.path.insert(0, r"D:\JARVIS\backend")
# Load worker helpers without full sandbox arming
import tools.sandbox_worker as sw
import docx
p = Path(docx.__file__).parent / "templates" / "default.docx"
key = sw._plain_path_key(str(p.resolve()))
print("key", key)
print("roots", sw._INTERPRETER_READ_ROOTS[:5], "...")
print("under", any(sw._under_root(key, r) for r in sw._INTERPRETER_READ_ROOTS))
print("module_suffix", sw._module_suffix(key))
root = sw._package_read_root(docx.__file__)
print("docx package root", root)
print("under docx root", sw._under_root(key, root) if root else None)
