import os, tempfile, sys
from pathlib import Path
sys.path.insert(0, r"D:\JARVIS\backend")

# Simulate CI: TEMP is short-user form, resolve expands it
# We can't easily make RUNNER~1 locally, but we can simulate the logic.

def proposed_forms(path):
    forms=[]; seen=set()
    def add(raw):
        text=(raw or "").strip()
        if not text: return
        key=os.path.normcase(text)
        if key in seen: return
        seen.add(key); forms.append(text)
    add(str(path))
    try: add(str(Path(path).resolve()))
    except OSError: pass
    import ctypes
    get_short=ctypes.windll.kernel32.GetShortPathNameW
    get_long=ctypes.windll.kernel32.GetLongPathNameW
    for candidate in list(forms):
        buf=ctypes.create_unicode_buffer(512)
        n=int(get_short(candidate, buf, 512) or 0)
        if n: add(buf.value)
        buf=ctypes.create_unicode_buffer(1024)
        n=int(get_long(candidate, buf, 1024) or 0)
        if n: add(buf.value)
    # TEMP/TMP remount
    try:
        resolved=Path(path).resolve()
    except OSError:
        resolved=Path(path)
    for key in ("TEMP","TMP"):
        raw=(os.environ.get(key) or "").strip()
        if not raw: continue
        roots=[]
        for root in (Path(raw),):
            roots.append(root)
            try: roots.append(root.resolve())
            except OSError: pass
            buf=ctypes.create_unicode_buffer(512)
            n=int(get_short(str(root), buf, 512) or 0)
            if n: roots.append(Path(buf.value))
            buf=ctypes.create_unicode_buffer(1024)
            n=int(get_long(str(root), buf, 1024) or 0)
            if n: roots.append(Path(buf.value))
        for root in roots:
            try:
                rel=resolved.relative_to(root.resolve() if root.exists() else root)
            except Exception:
                try:
                    rel=resolved.relative_to(Path(raw).resolve())
                except Exception:
                    continue
            add(str(root / rel))
            add(str(Path(raw) / rel))
    # \\?\ forms
    for f in list(forms):
        if f.startswith("\\\\?\\") or f.startswith("\\\\"):
            continue
        add("\\\\?\\" + f)
    return forms

with tempfile.TemporaryDirectory(prefix="prometheus-sandbox-") as td:
    jail=Path(td)
    print("TEMP", os.environ.get("TEMP"))
    print("forms")
    for f in proposed_forms(jail):
        print(" ", f)
