from pathlib import Path
import xml.etree.ElementTree as ET
p=Path(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-5f66508\pytest-junit\pytest-junit.xml")
root=ET.parse(p).getroot()
want={"BrandEnvAliasTests","LlamaRuntimeTests","OfficeSandboxTests","OfficeSizeTests","GrepTests","ShellSessionBoundTests","VectorStoreTests","InteractiveStopGrandchildTests","PipeStopGrandchildTests","SpawnJobCloseTests"}
for tc in root.iter("testcase"):
    f=tc.find("failure")
    if f is None: continue
    cls=(tc.get("classname") or "").split(".")[-1]
    if cls not in want: continue
    msg=(f.get("message") or "")[:300].replace("\n"," | ")
    print(cls+"::"+tc.get("name"))
    print(" ", msg)
    print()
