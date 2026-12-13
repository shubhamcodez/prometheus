import os, tempfile, subprocess, sys, ctypes
from pathlib import Path
sys.path.insert(0, r"D:\JARVIS\backend")

# Create a long path under temp, then get its short form and use that as TEMP
base = Path(tempfile.gettempdir())
# Make a directory with a long name under temp
long_userish = base / "runneradmin_probe_wave99"
long_userish.mkdir(exist_ok=True)
temp_long = long_userish / "AppData" / "Local" / "Temp"
temp_long.mkdir(parents=True, exist_ok=True)
buf = ctypes.create_unicode_buffer(512)
n = ctypes.windll.kernel32.GetShortPathNameW(str(temp_long), buf, 512)
print("short_temp", n, buf.value if n else None)
if not n:
    print("no short path available; skip sim")
    raise SystemExit(0)
short_temp = buf.value
os.environ["TEMP"] = short_temp
os.environ["TMP"] = short_temp
# Force tempfile to use it
import tools.code_exec as ce
from importlib import reload
# show forms for a new sandbox under short TEMP
td = tempfile.mkdtemp(prefix="prometheus-sandbox-", dir=short_temp)
jail = Path(td)
print("jail", jail)
print("resolve", jail.resolve())
print("forms_old")
for f in ce._windows_path_forms(jail.resolve()):
    print(" ", f)
# cwd simulation: often the short TEMP form + long leaf
mixed = Path(short_temp) / jail.name
print("mixed", mixed, "exists", mixed.exists())

script = jail / "main.js"
script.write_text(
    "const fs=require('fs');\n"
    "console.log('CWD', process.cwd());\n"
    "console.log('PERM cwdRead='+process.permission.has('fs.read', process.cwd())+' cwdWrite='+process.permission.has('fs.write', process.cwd()));\n"
    "fs.mkdirSync('a/b/c',{recursive:true});\n"
    "fs.writeFileSync('a/b/c/x.txt','ok');\n"
    "console.log('INSIDE-OK');\n",
    encoding="utf-8",
)
argv = ce.node_argv(script, jail)
print("allows:")
for a in argv:
    if "allow-fs" in a: print(" ", a)
# run with cwd=mixed (short temp form) like CI
p = subprocess.run(argv, cwd=str(mixed), capture_output=True, text=True, timeout=15)
print("rc", p.returncode)
print(p.stdout)
print(p.stderr[-600:] if p.stderr else "")
