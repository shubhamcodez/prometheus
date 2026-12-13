import os, tempfile, ctypes, subprocess, sys
from pathlib import Path
sys.path.insert(0, r"D:\JARVIS\backend")
from tools.code_exec import _windows_path_forms, node_argv

temp = Path(tempfile.gettempdir())
print("TEMP", temp)
print("forms", _windows_path_forms(temp))

with tempfile.TemporaryDirectory(prefix="prometheus-sandbox-") as td:
    jail = Path(td)
    script = jail / "main.js"
    script.write_text(
        "const fs=require('fs');\n"
        "console.log('CWD', process.cwd());\n"
        "try {\n"
        "  console.log('PERM cwdRead='+process.permission.has('fs.read', process.cwd())+' cwdWrite='+process.permission.has('fs.write', process.cwd()));\n"
        "  console.log('PERM extRead='+process.permission.has('fs.read', '\\\\\\\\?\\\\'+process.cwd())+' extWrite='+process.permission.has('fs.write', '\\\\\\\\?\\\\'+process.cwd()));\n"
        "} catch(e) { console.log('PERMERR', e); }\n"
        "try { fs.mkdirSync('a/b/c', {recursive:true}); fs.writeFileSync('a/b/c/x.txt','ok'); console.log('INSIDE-OK'); }\n"
        "catch(e) { console.log('ERR', e && e.message); console.log('RES', e && e.resource); }\n",
        encoding="utf-8",
    )
    argv = node_argv(script, jail)
    print("ARGV_ALLOW")
    for a in argv:
        if "allow-fs" in a:
            print(" ", a)
    # run with cwd=jail like spawn does
    p = subprocess.run(argv, cwd=str(jail), capture_output=True, text=True, timeout=15)
    print("rc", p.returncode)
    print("STDOUT\n", p.stdout)
    print("STDERR\n", p.stderr[-800:] if p.stderr else "")

    # Now try with \\?\ forms added
    forms = _windows_path_forms(jail.resolve())
    ext = []
    for f in forms:
        if not f.startswith("\\\\?\\"):
            ext.append("\\\\?\\" + f)
    argv2 = [argv[0], "--permission"]
    for f in forms + ext:
        argv2.append(f"--allow-fs-read={f}")
        argv2.append(f"--allow-fs-write={f}")
    argv2.append(str(script.resolve()))
    print("ARGV2_ALLOW")
    for a in argv2:
        if "allow-fs" in a:
            print(" ", a)
    p2 = subprocess.run(argv2, cwd=str(jail), capture_output=True, text=True, timeout=15)
    print("rc2", p2.returncode)
    print("STDOUT2\n", p2.stdout)
    print("STDERR2\n", (p2.stderr or "")[-500:])
