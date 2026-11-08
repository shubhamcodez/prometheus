"""Check pptx, docx, and xlsx files after they are written.

The skill can tell the model how to lay a file out. This module is what
refuses a bad one. It runs in the backend process, not in the sandbox worker.
PDF render and formula recalc run when ``soffice`` is on PATH or at a usual
LibreOffice install path. A missing binary skips render and fails a formula
workbook closed. The conversion uses a fresh profile and ignores the exit code.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from agents.lifecycles.office import OfficeCheckOutcome, set_office_check

_OFFICE_SUFFIXES = {".pptx": "pptx", ".docx": "docx", ".xlsx": "xlsx"}
_SLIDE_XML = re.compile(r"^ppt/slides/slide\d+\.xml$")
_SHEET_XML = re.compile(r"^xl/worksheets/sheet\d+\.xml$")
_PLACEHOLDER = re.compile(r"lorem|\btodo\b|\[insert", re.IGNORECASE)
# Shell, DDE, and network formulas. Normal math and references stay allowed.
_DANGEROUS_FORMULA = re.compile(
    r"(?i)(?:"
    r"\b(?:CMD|DDE|EXEC|CALL|REGISTER|WEBSERVICE|FILTERXML|IMPORTXML|RTD)\s*\("
    r"|CMD\s*\|"
    r")"
)
_MAX_BYTES = 25_000_000
_TEXT_CAP = 50_000
_RASTER_PAGE_MAX = 40
_SOFFICE_TIMEOUT_SEC = 120
_SOFFICE_LOCK = threading.Lock()
# PATH first, then the usual Windows installs. The console wrapper waits for
# the output file; soffice.exe can return before that file exists.
_SOFFICE_INSTALL_PATHS = (
    Path(r"C:\Program Files\LibreOffice\program\soffice.com"),
    Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.com"),
)


def is_office_path(path: str | Path) -> bool:
    return Path(str(path)).suffix.lower() in _OFFICE_SUFFIXES


def soffice_executable() -> Optional[str]:
    """Return the first soffice binary that exists.

    Lookup order: PATH (``soffice``, then ``soffice.com``, then ``soffice.exe``),
    then ``C:\\Program Files\\LibreOffice\\program\\soffice.com``, then
    ``C:\\Program Files (x86)\\LibreOffice\\program\\soffice.com``.
    A PATH hit prefers ``soffice.com`` beside that binary.
    """
    found = shutil.which("soffice") or shutil.which("soffice.com") or shutil.which("soffice.exe")
    if found:
        sibling = Path(found).with_name("soffice.com")
        if sibling.is_file():
            return str(sibling)
        return found
    for candidate in _SOFFICE_INSTALL_PATHS:
        if candidate.is_file():
            return str(candidate)
    return None


def check_office_file(
    path: str | Path,
    *,
    expected: Optional[list[str]] = None,
    require_content: bool = True,
) -> dict[str, Any]:
    """Structural, text, formula, and optional render checks for one office file."""
    target = Path(path)
    kind = _OFFICE_SUFFIXES.get(target.suffix.lower())
    report: dict[str, Any] = {
        "ok": False,
        "path": str(target),
        "name": target.name,
        "kind": kind,
        "errors": [],
        "render": OfficeCheckOutcome.SKIPPED.value,
        "render_reason": "",
        "recalc": OfficeCheckOutcome.SKIPPED.value,
        "recalc_reason": "",
        "slides": None,
        "pdf_pages": None,
        "cached_values": {},
        "text_excerpt": "",
    }
    if kind is None:
        report["errors"].append("not an office file")
        return report
    if not target.is_file():
        report["errors"].append("file is missing")
        return report
    try:
        size = target.stat().st_size
    except OSError as exc:
        report["errors"].append(str(exc))
        return report
    if size > _MAX_BYTES or size <= 0:
        report["errors"].append(f"office file is {size} bytes")
        return report

    try:
        archive = _read_archive(target, kind)
    except zipfile.BadZipFile:
        report["errors"].append("corrupt zip")
        return report
    except ValueError as exc:
        report["errors"].append(str(exc))
        return report
    report["errors"].extend(archive["errors"])
    if report["errors"]:
        report["render_reason"] = "structural checks failed before render"
        report["recalc_reason"] = "structural checks failed before recalc"
        return report

    try:
        text, slides = _extract_text(target, kind)
    except Exception as exc:
        report["errors"].append(f"text extract failed: {type(exc).__name__}: {exc}")
        report["render_reason"] = "text extract failed before render"
        return report
    report["text_excerpt"] = text[:500]
    report["slides"] = slides
    if kind == "pptx" and not slides:
        report["errors"].append("empty slide list")
    if kind == "docx" and not text.strip():
        report["errors"].append("empty document body")
    elif require_content and not text.strip():
        if kind == "pptx":
            report["errors"].append("empty slide content")
        elif kind == "xlsx":
            report["errors"].append("empty used range")
    if _PLACEHOLDER.search(text):
        report["errors"].append("placeholder text (lorem, TODO, or [insert)")
    for needle in [str(item) for item in (expected or []) if str(item)]:
        if needle not in text:
            report["errors"].append(f"missing expected text: {needle}")
    if report["errors"]:
        report["render_reason"] = "text checks failed before render"
        report["recalc_reason"] = "text checks failed before recalc"
        return report

    if kind == "xlsx":
        dangerous = _dangerous_formula_errors(target)
        if dangerous:
            report["errors"].extend(dangerous)
            report["recalc"] = set_office_check(
                report.get("recalc"), OfficeCheckOutcome.FAILED
            ).value
            report["recalc_reason"] = dangerous[0]
            report["render"] = set_office_check(
                report.get("render"), OfficeCheckOutcome.SKIPPED
            ).value
            report["render_reason"] = "xlsx is checked by formula recalc, not page render"
            report["ok"] = False
            return report
        recalc = _recalc_xlsx(target)
        report["recalc"] = set_office_check(
            report.get("recalc"), recalc.get("recalc")
        ).value
        report["recalc_reason"] = recalc.get("reason") or ""
        report["cached_values"] = recalc.get("cached_values") or {}
        report["errors"].extend(recalc.get("errors") or [])
        report["render"] = set_office_check(
            report.get("render"), OfficeCheckOutcome.SKIPPED
        ).value
        report["render_reason"] = "xlsx is checked by formula recalc, not page render"
    else:
        rendered = _render_pdf(target, kind, slides)
        report["render"] = set_office_check(
            report.get("render"), rendered.get("render")
        ).value
        report["render_reason"] = rendered.get("reason") or ""
        report["pdf_pages"] = rendered.get("pdf_pages")
        report["errors"].extend(rendered.get("errors") or [])
        report["recalc_reason"] = "not a workbook"

    report["ok"] = not report["errors"]
    return report


def harvest_office_files(root: str | Path, dest: str | Path | None = None) -> list[dict[str, Any]]:
    """Check office files written into a sandbox directory. Copy them when dest is set."""
    base = Path(root)
    if not base.is_dir():
        return []
    out_dir = Path(dest) if dest else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    reports: list[dict[str, Any]] = []
    for path in _iter_office(base):
        try:
            report = check_office_file(path)
        except Exception as exc:
            report = {
                "ok": False,
                "path": path.name,
                "name": path.name,
                "kind": _OFFICE_SUFFIXES.get(path.suffix.lower()),
                "errors": [f"office check failed: {type(exc).__name__}: {exc}"],
                "render": OfficeCheckOutcome.SKIPPED.value,
                "render_reason": "checker raised",
                "recalc": OfficeCheckOutcome.SKIPPED.value,
                "recalc_reason": "",
                "slides": None,
                "pdf_pages": None,
                "cached_values": {},
                "text_excerpt": "",
            }
        report["name"] = path.name
        report["path"] = path.name
        reports.append(report)
        if out_dir is None:
            continue
        try:
            if path.stat().st_size > _MAX_BYTES:
                continue
            (out_dir / path.name).write_bytes(path.read_bytes())
        except OSError:
            continue
    return reports


def merge_office_checks(result: dict[str, Any], reports: list[dict[str, Any]]) -> dict[str, Any]:
    if not reports:
        return result
    out = dict(result)
    out["office_checks"] = reports
    if any(not item.get("ok") for item in reports):
        out["ok"] = False
        if not out.get("error"):
            out["error"] = "office file check failed"
    return out


def check_overlay_file(
    workspace: Any,
    rel: str,
    *,
    expected: Optional[list[str]] = None,
    require_content: bool = True,
) -> dict[str, Any]:
    data = overlay_office_bytes(workspace, rel)
    name = Path(rel).name
    if data is None:
        errors = ["missing office file"]
        try:
            from tools.overlay_workspace import normalize_rel, resolve_under

            target = resolve_under(getattr(workspace, "root", ""), normalize_rel(rel))
            if target.is_file():
                size = target.stat().st_size
                if size > _MAX_BYTES:
                    errors = [f"office file is {size} bytes"]
        except (OSError, ValueError):
            pass
        return {
            "ok": False,
            "path": rel,
            "name": name,
            "kind": _OFFICE_SUFFIXES.get(Path(rel).suffix.lower()),
            "errors": errors,
                "render": OfficeCheckOutcome.SKIPPED.value,
                "render_reason": "",
                "recalc": OfficeCheckOutcome.SKIPPED.value,
                "recalc_reason": "",
            "slides": None,
            "pdf_pages": None,
            "cached_values": {},
            "text_excerpt": "",
        }
    handle = tempfile.NamedTemporaryFile(suffix=Path(rel).suffix, delete=False)
    try:
        handle.write(data)
        handle.close()
        report = check_office_file(handle.name, expected=expected, require_content=require_content)
    finally:
        Path(handle.name).unlink(missing_ok=True)
    report["path"] = rel.replace("\\", "/")
    report["name"] = name
    return report


def attach_office_write(result: dict[str, Any], workspace: Any, rel: str) -> dict[str, Any]:
    """Attach a checker report to a successful write of an office path."""
    if not isinstance(result, dict) or not result.get("ok") or not is_office_path(rel):
        return result
    report = check_overlay_file(workspace, rel)
    out = dict(result)
    out["office_check"] = report
    if not report.get("ok"):
        out["ok"] = False
        out["error"] = "office file check failed"
    return out


def office_changed_reports(workspace: Any) -> list[dict[str, Any]]:
    deleted = getattr(workspace, "deleted", set()) or set()
    reports: list[dict[str, Any]] = []
    for rel in workspace.changed_paths():
        if rel in deleted or not is_office_path(rel):
            continue
        reports.append(check_overlay_file(workspace, rel))
    return reports


def office_finish_block(workspace: Any) -> Optional[dict[str, Any]]:
    """Return a refusal payload when a changed office file fails. None means done."""
    bad = [item for item in office_changed_reports(workspace) if not item.get("ok")]
    if not bad:
        return None
    return {"ok": False, "error": "office file check failed", "files": bad}


def overlay_office_bytes(workspace: Any, rel: str) -> Optional[bytes]:
    from tools.overlay_workspace import normalize_rel, resolve_under

    try:
        rel_n = normalize_rel(rel)
    except ValueError:
        return None
    blobs = getattr(workspace, "blobs", {}) or {}
    if rel_n in blobs:
        return bytes(blobs[rel_n])
    files = getattr(workspace, "files", {}) or {}
    if rel_n in files:
        text = files[rel_n]
        if isinstance(text, str):
            return text.encode("utf-8")
        return bytes(text)
    try:
        target = resolve_under(workspace.root, rel_n)
    except (ValueError, OSError):
        return None
    if target.is_file():
        try:
            size = target.stat().st_size
        except OSError:
            return None
        if size > _MAX_BYTES or size <= 0:
            return None
        return target.read_bytes()
    return None


def keep_passing_office_files(
    src: str | Path,
    workspace_root: str | None,
    reports: list[dict[str, Any]],
) -> dict[str, Any]:
    """Copy sandbox office files that passed into a linked workspace, when writes are allowed."""
    passed = {str(item.get("name")) for item in reports if item.get("ok") and item.get("name")}
    if not passed:
        return {"saved": [], "blocked": False, "reason": ""}
    root = (workspace_root or "").strip()
    if not root:
        return {"saved": [], "blocked": False, "reason": "no linked workspace"}
    from agents.execution_policy import deny_if_blocked, force_hitl

    blocked = deny_if_blocked("workspace_write")
    if blocked or force_hitl("workspace_write"):
        reason = (blocked or {}).get("error") or "workspace write needs confirmation"
        return {"saved": [], "blocked": True, "reason": reason}
    from tools.overlay_workspace import resolve_under

    saved: list[str] = []
    base = Path(src)
    for path in sorted(base.iterdir()) if base.is_dir() else []:
        if not path.is_file() or path.name not in passed:
            continue
        try:
            if path.stat().st_size > _MAX_BYTES:
                continue
        except OSError:
            continue
        target = resolve_under(Path(root), path.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
        saved.append(path.name)
    return {"saved": saved, "blocked": False, "reason": ""}


def _iter_office(root: Path) -> list[Path]:
    from tools.workspace_io import walk_tree

    found: list[Path] = []
    for dirpath, dirnames, filenames in walk_tree(root):
        dirnames[:] = [name for name in dirnames if name != "node_modules" and not name.startswith(".")]
        for name in filenames:
            path = Path(dirpath) / name
            if not is_office_path(path.name):
                continue
            try:
                if path.stat().st_size > _MAX_BYTES:
                    continue
            except OSError:
                continue
            found.append(path)
    return sorted(found)


def _local(tag: str) -> str:
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def _children(root: Any, local: str) -> list[Any]:
    return [node for node in root.iter() if _local(getattr(node, "tag", "")) == local]


_ZIP_MEMBER_MAX = 8_000_000


def _crc_small_members(archive: zipfile.ZipFile) -> str | None:
    """CRC-check members that are small enough to read. A large embedded file is skipped."""
    for info in archive.infolist():
        if info.file_size > _ZIP_MEMBER_MAX:
            continue
        try:
            with archive.open(info, "r") as handle:
                while handle.read(1 << 20):
                    pass
        except zipfile.BadZipFile:
            return info.filename
    return None


def _read_archive(path: Path, kind: str) -> dict[str, Any]:
    from defusedxml import ElementTree as DET

    errors: list[str] = []
    if not zipfile.is_zipfile(path):
        raise zipfile.BadZipFile("not a zip")
    with zipfile.ZipFile(path) as archive:
        bad = _crc_small_members(archive)
        if bad:
            raise ValueError(f"corrupt zip member {bad}")
        names = set(archive.namelist())
        if kind == "pptx":
            if "ppt/presentation.xml" not in names:
                errors.append("missing ppt/presentation.xml")
            slides = [name for name in names if _SLIDE_XML.match(name)]
            if not slides:
                errors.append("missing ppt/slides/slide*.xml")
            if "ppt/presentation.xml" in names and not errors:
                root = DET.fromstring(_zip_xml(archive, "ppt/presentation.xml"))
                if not _children(root, "sldId"):
                    errors.append("empty slide list")
        elif kind == "docx":
            if "word/document.xml" not in names:
                errors.append("missing word/document.xml")
            else:
                root = DET.fromstring(_zip_xml(archive, "word/document.xml"))
                body = next((node for node in root.iter() if _local(node.tag) == "body"), None)
                if body is None:
                    errors.append("empty document body")
        else:
            if "xl/workbook.xml" not in names:
                errors.append("missing xl/workbook.xml")
            sheets = [name for name in names if _SHEET_XML.match(name)]
            if not sheets:
                errors.append("missing a worksheet")
            if "xl/workbook.xml" in names and sheets:
                root = DET.fromstring(_zip_xml(archive, "xl/workbook.xml"))
                if not _children(root, "sheet"):
                    errors.append("workbook has no sheet")
    return {"errors": errors}


def _zip_xml(archive: zipfile.ZipFile, name: str) -> bytes:
    info = archive.getinfo(name)
    if info.file_size > 8_000_000:
        raise ValueError(f"{name} is too large to parse")
    return archive.read(name)


def _members_fit(path: Path) -> bool:
    """False when an uncompressed part is too large for python-docx, pptx, or openpyxl."""
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if int(info.file_size or 0) > _ZIP_MEMBER_MAX:
                    return False
    except (OSError, zipfile.BadZipFile):
        return False
    return True


def _extract_text(path: Path, kind: str) -> tuple[str, Optional[int]]:
    if not _members_fit(path):
        raise ValueError("a file inside the office document is too large")
    chunks: list[str] = []
    used = 0

    def push(text: str) -> bool:
        nonlocal used
        if used >= _TEXT_CAP:
            return True
        piece = text or ""
        if not piece:
            return False
        chunks.append(piece)
        used += len(piece) + 1
        return used >= _TEXT_CAP

    if kind == "pptx":
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        prs = Presentation(str(path))
        for slide in prs.slides:
            for shape in slide.shapes:
                if _pptx_shape_text(shape, push, MSO_SHAPE_TYPE.GROUP):
                    return "\n".join(chunks)[:_TEXT_CAP], len(prs.slides)
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                if push(slide.notes_slide.notes_text_frame.text or ""):
                    return "\n".join(chunks)[:_TEXT_CAP], len(prs.slides)
        return "\n".join(chunks)[:_TEXT_CAP], len(prs.slides)
    if kind == "docx":
        from docx import Document

        doc = Document(str(path))
        for paragraph in doc.paragraphs:
            if push(paragraph.text or ""):
                return "\n".join(chunks)[:_TEXT_CAP], None
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if push(cell.text or ""):
                        return "\n".join(chunks)[:_TEXT_CAP], None
        return "\n".join(chunks)[:_TEXT_CAP], None
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=False)
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is not None and push(str(cell.value)):
                        return "\n".join(chunks)[:_TEXT_CAP], None
        return "\n".join(chunks)[:_TEXT_CAP], None
    finally:
        wb.close()


def _pptx_shape_text(shape: Any, push, group_type: Any) -> bool:
    if getattr(shape, "has_text_frame", False):
        if push(shape.text_frame.text or ""):
            return True
    if getattr(shape, "has_table", False):
        for cell in shape.table.iter_cells():
            if push(cell.text or ""):
                return True
    if getattr(shape, "shape_type", None) == group_type:
        for child in shape.shapes:
            if _pptx_shape_text(child, push, group_type):
                return True
    return False


def _formula_text(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.startswith("="):
        return value
    text = getattr(value, "text", None)
    if isinstance(text, str) and text.strip():
        return text if text.startswith("=") else "=" + text
    return None


def _dangerous_formula_errors(path: Path) -> list[str]:
    """Refuse workbook formulas that can shell out or fetch the network."""
    errors: list[str] = []
    for title, _index, coord, formula in _formula_cells(path):
        if _DANGEROUS_FORMULA.search(formula or ""):
            errors.append(f"dangerous formula at {title}!{coord}")
    return errors


def _json_value(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        return value
    return str(value)


def _is_excel_error(value: Any) -> bool:
    return isinstance(value, str) and value.strip().startswith("#")


def _recalc_xlsx(path: Path) -> dict[str, Any]:
    formulas = _formula_cells(path)
    if not formulas:
        return {
            "recalc": OfficeCheckOutcome.SKIPPED.value,
            "reason": "workbook has no formulas",
            "errors": [],
            "cached_values": {},
        }
    soffice = soffice_executable()
    if not soffice:
        return {
            "recalc": OfficeCheckOutcome.FAILED.value,
            "reason": "soffice was not found; formulas were not recalculated",
            "errors": ["soffice was not found; formulas were not recalculated"],
            "cached_values": {},
        }
    with _SOFFICE_LOCK:
        with _soffice_output(path, "xlsx") as converted:
            if converted is None or not converted.is_file():
                return {
                    "recalc": OfficeCheckOutcome.FAILED.value,
                    "reason": "cached values cannot be read",
                    "errors": ["cached values cannot be read"],
                    "cached_values": {},
                }
            cache = _cached_cell_map(converted)
    cached: dict[str, Any] = {}
    errors: list[str] = []
    unread: list[str] = []
    for title, index, coord, _formula in formulas:
        value = _lookup_cached(cache, title, index, coord)
        key = f"{title}!{coord}"
        if value is None:
            unread.append(key)
            continue
        if _is_excel_error(value):
            errors.append(f"{key} recalculated to {value}")
            continue
        cached[key] = _json_value(value)
    if unread:
        errors.append("cached values cannot be read: " + ", ".join(unread))
    if errors:
        return {
            "recalc": OfficeCheckOutcome.FAILED.value,
            "reason": errors[0],
            "errors": errors,
            "cached_values": cached,
        }
    return {
        "recalc": OfficeCheckOutcome.PASSED.value,
        "reason": "",
        "errors": [],
        "cached_values": cached,
    }


def _formula_cells(path: Path) -> list[tuple[str, int, str, str]]:
    if not _members_fit(path):
        return []
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=False)
    try:
        found: list[tuple[str, int, str, str]] = []
        for index, ws in enumerate(wb.worksheets):
            for row in ws.iter_rows():
                for cell in row:
                    formula = _formula_text(cell.value)
                    if formula:
                        found.append((ws.title, index, cell.coordinate, formula))
        return found
    finally:
        wb.close()


def _cached_cell_map(path: Path) -> dict[tuple[str, int, str], Any]:
    if not _members_fit(path):
        return {}
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        out: dict[tuple[str, int, str], Any] = {}
        for index, ws in enumerate(wb.worksheets):
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        out[(ws.title, index, cell.coordinate)] = cell.value
        return out
    finally:
        wb.close()


def _lookup_cached(cache: dict[tuple[str, int, str], Any], title: str, index: int, coord: str) -> Any:
    if (title, index, coord) in cache:
        return cache[(title, index, coord)]
    for (cached_title, cached_index, cached_coord), value in cache.items():
        if cached_coord == coord and (cached_title == title or cached_index == index):
            return value
    return None


def _render_pdf(path: Path, kind: str, slides: Optional[int]) -> dict[str, Any]:
    soffice = soffice_executable()
    if not soffice:
        return {
            "render": OfficeCheckOutcome.SKIPPED.value,
            "reason": "soffice was not found",
            "errors": [],
            "pdf_pages": None,
        }
    with _SOFFICE_LOCK:
        with _soffice_output(path, "pdf") as pdf:
            if pdf is None or not pdf.is_file():
                return {
                    "render": OfficeCheckOutcome.FAILED.value,
                    "reason": "soffice did not produce a pdf",
                    "errors": ["soffice did not produce a pdf"],
                    "pdf_pages": None,
                }
            try:
                pages = _rasterize_pdf(pdf)
            except Exception as exc:
                return {
                    "render": OfficeCheckOutcome.FAILED.value,
                    "reason": f"PyMuPDF rasterize failed: {type(exc).__name__}: {exc}",
                    "errors": [f"PyMuPDF rasterize failed: {type(exc).__name__}: {exc}"],
                    "pdf_pages": None,
                }
    errors: list[str] = []
    if kind == "pptx":
        if slides is None or pages != slides:
            errors.append(f"pdf page count {pages} != slide count {slides}")
    elif pages < 1:
        errors.append("docx pdf has no pages")
    if errors:
        return {
            "render": OfficeCheckOutcome.FAILED.value,
            "reason": errors[0],
            "errors": errors,
            "pdf_pages": pages,
        }
    return {
        "render": OfficeCheckOutcome.PASSED.value,
        "reason": "",
        "errors": [],
        "pdf_pages": pages,
    }


def _rasterize_pdf(path: Path) -> int:
    import pymupdf

    doc = pymupdf.open(str(path))
    try:
        count = int(doc.page_count)
        if count < 1:
            raise ValueError("pdf has no pages")
        matrix = pymupdf.Matrix(0.4, 0.4)
        for index in range(min(count, _RASTER_PAGE_MAX)):
            pix = doc[index].get_pixmap(matrix=matrix, alpha=False)
            if pix.width < 1 or pix.height < 1:
                raise ValueError(f"page {index + 1} did not rasterize")
        return count
    finally:
        doc.close()


@contextmanager
def _soffice_output(src: Path, convert_to: str) -> Iterator[Optional[Path]]:
    """Headless convert. The exit code is ignored; only the output file counts."""
    soffice = soffice_executable()
    if not soffice:
        yield None
        return
    try:
        from agents.run_control import current_run_id, stop_reason

        rid = current_run_id()
        if rid and stop_reason(rid):
            yield None
            return
    except Exception:
        pass
    from tools.win_subprocess import run_hidden

    root = Path(tempfile.mkdtemp(prefix="prometheus-soffice-"))
    try:
        profile = root / "profile"
        outdir = root / "out"
        profile.mkdir()
        outdir.mkdir()
        work = root / f"input{src.suffix.lower()}"
        shutil.copyfile(src, work)
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--nologo",
            "--nofirststartwizard",
            f"-env:UserInstallation={profile.resolve().as_uri()}",
            "--convert-to",
            convert_to,
            "--outdir",
            str(outdir),
            str(work),
        ]
        produced: Optional[Path] = None
        try:
            run_hidden(
                cmd,
                cwd=str(root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_SOFFICE_TIMEOUT_SEC,
                check=False,
            )
            found = [item for item in outdir.glob(f"*.{convert_to}") if item.is_file()]
            produced = found[0] if found else None
        except Exception:
            produced = None
        yield produced
    finally:
        shutil.rmtree(root, ignore_errors=True)
