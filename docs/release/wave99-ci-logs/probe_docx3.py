# Check if default.docx exists and what open from docx.opc sees
import docx, os
from pathlib import Path
p = Path(docx.__file__).parent / "templates" / "default.docx"
print("exists", p.exists(), "size", p.stat().st_size if p.exists() else None)
# Simulate sandbox_worker package root logic briefly
