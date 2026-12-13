from pathlib import Path
import xml.etree.ElementTree as ET

def names(p):
    root=ET.parse(p).getroot()
    out=[]
    for tc in root.iter("testcase"):
        f=tc.find("failure")
        if f is not None:
            out.append(f"{tc.get('classname').split('.')[-1]}::{tc.get('name')}")
    return out

a=set(names(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-cd976d9\pytest-junit\pytest-junit.xml"))
b=set(names(r"D:\JARVIS\docs\release\wave99-ci-logs\artifacts-5f66508\pytest-junit\pytest-junit.xml"))
print("baseline", len(a))
for x in sorted(a): print(" B", x)
print("wave99", len(b))
for x in sorted(b): print(" W", x)
print("fixed", len(a-b))
for x in sorted(a-b): print(" +", x)
print("new/regress", len(b-a))
for x in sorted(b-a): print(" -", x)
print("still", len(a&b))
for x in sorted(a&b): print(" =", x)
