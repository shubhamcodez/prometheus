# Instrument: copy worker logic offline for pptx open stack
import sys, os
from pathlib import Path
sys.path.insert(0, r"D:\JARVIS\backend")
import tools.sandbox_worker as sw
import pptx
from pptx import Presentation

# Monkey to print frames when checking default.pptx
key = None
p = Path(pptx.__file__).parent / "templates" / "default.pptx"
key = sw._plain_path_key(str(p.resolve()))
print("key", key)

# Simulate frame walk as if called from a fake stack by calling Presentation
# and hooking _opener_package_allows
orig = sw._opener_package_allows

def wrapped(k):
    print("allows?", k)
    frame = sys._getframe(1)
    depth=0
    while frame is not None and depth < 25:
        g = frame.f_globals if isinstance(frame.f_globals, dict) else {}
        name = g.get("__name__")
        skip = sw._skip_frame(frame)
        lib = sw._frame_is_library(frame)
        file = g.get("__file__")
        root = sw._package_read_root(file) if isinstance(file, str) else None
        under = sw._under_root(k, root) if root else None
        print(f"  [{depth}] skip={skip} lib={lib} name={name} file={file} root={root} under={under} code={frame.f_code.co_filename}::{frame.f_code.co_name}")
        frame = frame.f_back
        depth += 1
    return orig(k)

sw._opener_package_allows = wrapped
# Can't easily arm full sandbox; just call is_zipfile path through open with audit?
print("direct owned", sw._package_read_root(str(Path(pptx.__file__))))
