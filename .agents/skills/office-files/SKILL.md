---
name: office-files
description: pptx, docx, and xlsx for a PowerPoint presentation, spreadsheet, or slides.
tools: coding
domain_concepts: pptx, docx, xlsx, slides, spreadsheet, document
inputs: UserPrompt, ComputedResult, MarketBundle, CalendarEvents, EmailList
produces: OfficeDocument
actions_used: sandbox_exec, office_check, workspace_write
verifiers: office_check
---

Layout and library choice live here. `tools/office_check.py` refuses a bad file. It runs when a pptx, docx, or xlsx is written and when a coding or SWE run finishes with one, even if this skill was never loaded. This skill does not refuse the file. Read the checker JSON (`office_check` on a write, `office_checks` after a sandbox run) and fix the file. A failed check means the run is not done. `render: skipped` means no render happened.

Save a plain filename in the sandbox working directory (`deck.pptx`, `brief.docx`, `model.xlsx`). Do not use an absolute path, and do not `write_file` the bytes. The runtime checks the file. A SWE run keeps it on the overlay. A passing file is written to the linked workspace only when that mode allows writes.

### pptx
- New deck: when `node` is on PATH, run JavaScript (`language` javascript) with pptxgenjs and `writeFile({ fileName: "deck.pptx" })`. The Node sandbox is `node --permission` with no network. Do not npm-install.
- If `require("pptxgenjs")` fails because the package is not installed, use python-pptx for a simple deck and tell the user the layout will be weaker.
- python-pptx is for inspection and light edits. It cannot reliably duplicate a slide. Assigning `text_frame.text` replaces runs and collapses formatting; change a run's text instead.
- Keep text at least 0.5 in from the slide edge. Titles 28–36 pt, body 14–18 pt, nothing under 12 pt. Fonts: Calibri, Arial, or Carlito.

### docx
- Use python-docx. It can open an existing file (`Document(path)`), then `save("brief.docx")`.
- Margins at least 0.5 in. Same type sizes and fonts as a deck.

### xlsx
- Use openpyxl. Leave formulas as formulas (`=SUM(A1:A3)`). Do not write the calculated number into a cell that should stay a formula.
- Recalc runs when `soffice` is on PATH, else `C:\Program Files\LibreOffice\program\soffice.com`, else `C:\Program Files (x86)\LibreOffice\program\soffice.com`, in a fresh LibreOffice profile. Do not trust the process exit code. Do not use XLOOKUP, FILTER, UNIQUE, or SEQUENCE; that calc engine will not evaluate them. Use SUM, SUMIF, INDEX/MATCH, VLOOKUP, or IF.
- A workbook with formulas fails closed when `soffice` is missing. A workbook with no formulas does not need soffice. If `soffice` is missing, render is skipped, not passed.

### Text
- No lorem, no TODO, and no `[insert`.
