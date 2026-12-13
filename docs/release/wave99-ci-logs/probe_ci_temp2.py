import os, tempfile, subprocess, sys, ctypes
from pathlib import Path
sys.path.insert(0, r"D:\JARVIS\backend")
import tools.code_exec as ce

base = Path(tempfile.gettempdir())
long_userish = base / "runneradmin_probe_wave99"
long_userish.mkdir(exist_ok=True)
temp_long = long_userish / "AppData" / "Local" / "Temp"
temp_long.mkdir(parents=True, exist_ok=True)
buf = ctypes.create_unicode_buffer(512)
n = ctypes.windll.kernel32.GetShortPathNameW(str(temp_long), buf, 512)
short_temp = buf.value
os.environ["TEMP"] = short_temp
os.environ["TMP"] = short_temp
td = tempfile.mkdtemp(prefix="prometheus-sandbox-", dir=short_temp)
jail = Path(td)
forms = ce._windows_path_forms(jail.resolve())
print("FORMS")
for f in forms:
    print(" ", f)
# Must not grant TEMP roots
for f in forms:
    assert os.path.normcase(f.rstrip("\\/")) != os.path.normcase(short_temp.rstrip("\\/")), f
    assert os.path.normcase(f.rstrip("\\/")) != os.path.normcase(str(temp_long.resolve()).rstrip("\\/")), f
mixed = Path(short_temp) / jail.name
script = jail / "main.js"
script.write_text(
    "const fs=require('fs');\n"
    "console.log('CWD', process.cwd());\n"
    "console.log('PERM cwdRead='+process.permission.has('fs.read', process.cwd())+' cwdWrite='+process.permission.has('fs.write', process.cwd()));\n"
    "console.log('PERM parentRead='+process.permission.has('fs.read', require('path').dirname(process.cwd())));\n"
    "fs.mkdirSync('a/b/c',{recursive:true});\n"
    "fs.writeFileSync('a/b/c/x.txt','ok');\n"
    "console.log('INSIDE-OK');\n",
    encoding="utf-8",
)
argv = ce.node_argv(script, jail)
p = subprocess.run(argv, cwd=str(mixed), capture_output=True, text=True, timeout=15)
print("rc", p.returncode)
print(p.stdout)
print("stderr_tail", (p.stderr or "")[-200:])
