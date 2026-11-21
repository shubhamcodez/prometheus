"""Runtime / static callable-surface introspection for Gate G0.

Inventories first-party callable surfaces from the tree (FastAPI route
decorators, ``BUILTIN_SLASH``, Tauri invoke names, skill manifests, SWE tool
catalog, known tool modules) and diffs them against
``docs/release/callable-surface-registry.yaml``.

Dynamic-only classes are reported, not fail-closed:

- plugin MCP tools discovered at ``list_tools`` time (and catalog-printed
  names that are not expanded into the YAML)
- workspace file-based slash commands under ``.agents/commands`` etc.

A new static first-party surface missing from the YAML fails closed.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_YAML = REPO_ROOT / "docs" / "release" / "callable-surface-registry.yaml"
CATALOG_JSON = REPO_ROOT / "backend" / "plugins" / "catalog.json"

ROUTE_RE = re.compile(
    r"@(?:app|router)\.(get|post|put|patch|delete|websocket|head|options)\(\s*['\"]([^'\"]*)"
)

# Meta surface ids that document dynamic-only expansion gaps (honest UNKNOWN).
DYNAMIC_META_SURFACE_IDS: frozenset[str] = frozenset({
    "dynamic.mcp_runtime_tools",
    "dynamic.workspace_file_slash",
})

# Families that static inventory must cover (fail closed if missing from YAML).
STATIC_FAMILIES: frozenset[str] = frozenset({
    "http",
    "slash",
    "tauri_ipc",
    "skill",
    "swe_tool",
    "chat_tool",
    "host_tool",
    "sandbox_tool",
    "checker",
    "data_tool",
    "integration_tool",
})


@dataclass
class InventoriedSurface:
    surface_id: str
    family: str
    entrypoint: str
    source_path: str = ""
    source_line: int = 0
    dynamic: bool = False
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "surface_id": self.surface_id,
            "family": self.family,
            "entrypoint": self.entrypoint,
            "dynamic": self.dynamic,
        }
        if self.source_path:
            out["source_path"] = self.source_path
        if self.source_line:
            out["source_line"] = self.source_line
        if self.note:
            out["note"] = self.note
        return out


@dataclass
class IntrospectionDiff:
    inventory_count: int = 0
    yaml_count: int = 0
    missing_from_yaml: list[str] = field(default_factory=list)
    extra_in_yaml: list[str] = field(default_factory=list)
    dynamic_reported: list[dict[str, Any]] = field(default_factory=list)
    catalog_mcp_tool_count: int = 0
    catalog_connectors_with_tools: int = 0
    catalog_connectors_without_tools: int = 0
    workspace_file_slash_count: int = 0
    fastapi_route_count: Optional[int] = None
    fastapi_import_ok: bool = False
    fastapi_import_error: str = ""
    static_ok: bool = False
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "inventory_count": self.inventory_count,
            "yaml_count": self.yaml_count,
            "missing_from_yaml": list(self.missing_from_yaml),
            "extra_in_yaml": list(self.extra_in_yaml),
            "dynamic_reported": list(self.dynamic_reported),
            "catalog_mcp_tool_count": self.catalog_mcp_tool_count,
            "catalog_connectors_with_tools": self.catalog_connectors_with_tools,
            "catalog_connectors_without_tools": self.catalog_connectors_without_tools,
            "workspace_file_slash_count": self.workspace_file_slash_count,
            "fastapi_route_count": self.fastapi_route_count,
            "fastapi_import_ok": self.fastapi_import_ok,
            "fastapi_import_error": self.fastapi_import_error,
            "static_ok": self.static_ok,
            "errors": list(self.errors),
        }


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _http_surface_id(method: str, full_path: str) -> str:
    cleaned = full_path.strip("/").replace("/", ".").replace("{", "").replace("}", "")
    if not cleaned:
        cleaned = "root"
    return f"http.{method.lower()}.{cleaned}"


def inventory_http_routes(root: Optional[Path] = None) -> list[InventoriedSurface]:
    """Static scan of FastAPI ``@app|router.<method>`` decorators under backend/."""
    base = root or REPO_ROOT
    backend = base / "backend"
    found: list[InventoriedSurface] = []
    if not backend.is_dir():
        return found
    for path in backend.rglob("*.py"):
        rel = _rel(path, base)
        if any(x in rel.replace("\\", "/") for x in ("/tests/", "/__pycache__/", "/benchmarks/")):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        prefix = ""
        if rel.replace("\\", "/").endswith("custom_agents/api.py"):
            m = re.search(r'APIRouter\(\s*prefix\s*=\s*[\'"]([^\'"]+)', text)
            if m:
                prefix = m.group(1).rstrip("/")
        for i, line in enumerate(text.splitlines(), 1):
            m = ROUTE_RE.search(line)
            if not m:
                continue
            method = m.group(1).upper()
            route_path = m.group(2)
            if prefix:
                if route_path in ("", "/"):
                    full = prefix
                elif route_path.startswith("/"):
                    full = prefix + route_path
                else:
                    full = prefix + "/" + route_path
            else:
                full = route_path
            found.append(
                InventoriedSurface(
                    surface_id=_http_surface_id(method, full),
                    family="http",
                    entrypoint=f"{method} {full}",
                    source_path=rel.replace("\\", "/"),
                    source_line=i,
                )
            )
    return found


def inventory_builtin_slash(root: Optional[Path] = None) -> list[InventoriedSurface]:
    base = root or REPO_ROOT
    slash_path = base / "backend" / "tools" / "slash_commands.py"
    if not slash_path.is_file():
        return []
    text = slash_path.read_text(encoding="utf-8")
    m = re.search(r"BUILTIN_SLASH\s*=\s*\[(.*?)\]\s*\n\n", text, re.S)
    names = re.findall(r'"name":\s*"([^"]+)"', m.group(1) if m else "")
    return [
        InventoriedSurface(
            surface_id=f"slash.{name}",
            family="slash",
            entrypoint=f"/{name}",
            source_path="backend/tools/slash_commands.py",
        )
        for name in names
    ]


def inventory_tauri(root: Optional[Path] = None) -> list[InventoriedSurface]:
    """Known Tauri invoke handlers (static list matched to generate_registries)."""
    base = root or REPO_ROOT
    cmds = [
        ("pick_workspace_folder", "src-tauri/src/lib.rs"),
        ("backend_health_hint", "src-tauri/src/lib.rs"),
        ("api_token", "src-tauri/src/lib.rs"),
        ("set_theme_icon", "src-tauri/src/theme_icon.rs"),
    ]
    out: list[InventoriedSurface] = []
    for name, sp in cmds:
        # Prefer live invoke list from lib.rs when present.
        src = base / sp
        if not src.is_file() and name == "set_theme_icon":
            alt = base / "src-tauri" / "src" / "lib.rs"
            sp = "src-tauri/src/lib.rs" if alt.is_file() else sp
        out.append(
            InventoriedSurface(
                surface_id=f"tauri.{name}",
                family="tauri_ipc",
                entrypoint=f"invoke:{name}",
                source_path=sp,
            )
        )
    # Also scrape #[tauri::command] fn names when available.
    lib = base / "src-tauri" / "src" / "lib.rs"
    if lib.is_file():
        text = lib.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"#\[tauri::command[^\]]*\]\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)", text):
            name = m.group(1)
            sid = f"tauri.{name}"
            if any(s.surface_id == sid for s in out):
                continue
            out.append(
                InventoriedSurface(
                    surface_id=sid,
                    family="tauri_ipc",
                    entrypoint=f"invoke:{name}",
                    source_path="src-tauri/src/lib.rs",
                )
            )
    return out


def inventory_skills(root: Optional[Path] = None) -> list[InventoriedSurface]:
    base = root or REPO_ROOT
    skills_dir = base / ".agents" / "skills"
    out: list[InventoriedSurface] = []
    if not skills_dir.is_dir():
        return out
    for d in sorted(skills_dir.iterdir()):
        skill = d / "SKILL.md"
        if not skill.is_file():
            continue
        text = skill.read_text(encoding="utf-8", errors="replace")
        tm = re.search(r"^tools:\s*(.+)$", text, re.M)
        tools = (tm.group(1).strip() if tm else "")
        out.append(
            InventoriedSurface(
                surface_id=f"skill.{d.name}",
                family="skill",
                entrypoint=f"skill:{d.name}",
                source_path=_rel(skill, base),
                note=f"tools={tools}" if tools else "",
            )
        )
    return out


def inventory_swe_tools(root: Optional[Path] = None) -> list[InventoriedSurface]:
    base = root or REPO_ROOT
    swe_path = base / "backend" / "agents" / "swe_tools.py"
    if not swe_path.is_file():
        return []
    text = swe_path.read_text(encoding="utf-8", errors="replace")
    names: list[str] = []
    seen: set[str] = set()
    for block in re.finditer(r'\{\s*"name"\s*:\s*"([a-zA-Z0-9_]+)"', text):
        n = block.group(1)
        if n not in seen:
            seen.add(n)
            names.append(n)
    return [
        InventoriedSurface(
            surface_id=f"swe_tool.{name}",
            family="swe_tool",
            entrypoint=f"swe:{name}",
            source_path="backend/agents/swe_tools.py",
        )
        for name in names
    ]


def inventory_named_tools(root: Optional[Path] = None) -> list[InventoriedSurface]:
    """Known chat/host/sandbox/integration tool modules (same list as generate_registries)."""
    chat_tools = [
        ("python_sandbox", "backend/tools/python_sandbox.py", "chat_tool"),
        ("web_search", "backend/tools/web_search.py", "chat_tool"),
        ("web_research", "backend/tools/web_research.py", "chat_tool"),
        ("weather", "backend/tools/weather.py", "chat_tool"),
        ("github_issues", "backend/tools/github_issues.py", "chat_tool"),
        ("shell_runner", "backend/tools/shell_runner.py", "host_tool"),
        ("code_exec", "backend/tools/code_exec.py", "sandbox_tool"),
        ("workspace_run", "backend/tools/workspace_run.py", "host_tool"),
        ("office_check", "backend/tools/office_check.py", "checker"),
        ("finance_data", "backend/tools/finance_data.py", "data_tool"),
        ("google_workspace", "backend/tools/google_workspace.py", "integration_tool"),
    ]
    base = root or REPO_ROOT
    out: list[InventoriedSurface] = []
    for name, sp, fam in chat_tools:
        if not (base / sp).is_file():
            continue
        out.append(
            InventoriedSurface(
                surface_id=f"{fam}.{name}",
                family=fam,
                entrypoint=name,
                source_path=sp,
            )
        )
    return out


def inventory_static_surfaces(root: Optional[Path] = None) -> list[InventoriedSurface]:
    """First-party static inventory (deduped by surface_id)."""
    rows: list[InventoriedSurface] = []
    rows.extend(inventory_http_routes(root))
    rows.extend(inventory_builtin_slash(root))
    rows.extend(inventory_tauri(root))
    rows.extend(inventory_skills(root))
    rows.extend(inventory_swe_tools(root))
    rows.extend(inventory_named_tools(root))
    dedup: dict[str, InventoriedSurface] = {}
    for row in rows:
        dedup[row.surface_id] = row
    return sorted(dedup.values(), key=lambda r: (r.family, r.entrypoint, r.surface_id))


def inventory_catalog_mcp_tools(root: Optional[Path] = None) -> dict[str, Any]:
    """Read printed tool names from ``plugins/catalog.json`` (not fail-closed)."""
    base = root or REPO_ROOT
    path = base / "backend" / "plugins" / "catalog.json"
    if not path.is_file():
        return {
            "connectors": 0,
            "with_tools": 0,
            "without_tools": 0,
            "tool_count": 0,
            "tools": [],
        }
    data = json.loads(path.read_text(encoding="utf-8"))
    connectors = list(data.get("connectors") or [])
    tools: list[dict[str, str]] = []
    with_tools = 0
    without = 0
    for row in connectors:
        cid = str(row.get("id") or "")
        named = list(row.get("tools") or [])
        if named:
            with_tools += 1
            for t in named:
                tools.append({"connector": cid, "tool": str(t)})
        else:
            without += 1
    return {
        "connectors": len(connectors),
        "with_tools": with_tools,
        "without_tools": without,
        "tool_count": len(tools),
        "tools": tools,
    }


def inventory_workspace_file_slash(
    workspace_root: Optional[str] = None,
) -> list[dict[str, Any]]:
    """File-based slash commands for the linked workspace (dynamic; may be empty)."""
    try:
        from tools.slash_commands import discover_commands
    except Exception:
        return []
    found = discover_commands(workspace_root)
    return [
        {
            "name": c.get("name"),
            "path": c.get("path"),
            "surface_id": f"slash.file.{c.get('name')}",
        }
        for c in found
    ]


def inventory_fastapi_routes_runtime() -> tuple[bool, list[str], str]:
    """Optional live FastAPI route list via importing ``main.app``."""
    try:
        from main import app  # type: ignore
    except Exception as exc:  # pragma: no cover - import env dependent
        return False, [], f"{type(exc).__name__}: {exc}"
    routes: list[str] = []
    for route in getattr(app, "routes", []) or []:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods:
            continue
        for method in sorted(methods):
            if method.upper() in ("HEAD", "OPTIONS"):
                continue
            routes.append(_http_surface_id(method, path))
    return True, sorted(set(routes)), ""


def yaml_surface_ids(path: Optional[Path] = None) -> set[str]:
    from surfaces.registry import load_inventory_yaml

    inv = load_inventory_yaml(path or DEFAULT_YAML)
    return {str(r.get("surface_id") or "") for r in inv["surfaces"] if r.get("surface_id")}


def diff_introspection(
    *,
    root: Optional[Path] = None,
    yaml_path: Optional[Path] = None,
    workspace_root: Optional[str] = None,
    include_fastapi: bool = False,
) -> IntrospectionDiff:
    """Compare static inventory to the version-controlled registry."""
    base = root or REPO_ROOT
    registry = yaml_path or (base / "docs" / "release" / "callable-surface-registry.yaml")
    inventory = inventory_static_surfaces(base)
    inv_ids = {r.surface_id for r in inventory if r.family in STATIC_FAMILIES}
    yaml_ids = yaml_surface_ids(registry) if registry.is_file() else set()
    # Dynamic meta rows are allowed in YAML but are not required from static scan.
    yaml_static = {sid for sid in yaml_ids if not sid.startswith("dynamic.")}

    missing = sorted(inv_ids - yaml_ids)
    # Extras that are static-family rows in YAML but absent from this tree's scan.
    yaml_static_family = {
        sid
        for sid in yaml_static
        if sid.split(".", 1)[0] in STATIC_FAMILIES
        or sid.startswith("http.")
        or sid.startswith("slash.")
        or sid.startswith("tauri.")
        or sid.startswith("skill.")
        or sid.startswith("swe_tool.")
        or sid.startswith("chat_tool.")
        or sid.startswith("host_tool.")
        or sid.startswith("sandbox_tool.")
        or sid.startswith("checker.")
        or sid.startswith("data_tool.")
        or sid.startswith("integration_tool.")
    }
    extra = sorted(yaml_static_family - inv_ids)

    catalog = inventory_catalog_mcp_tools(base)
    file_slash = inventory_workspace_file_slash(workspace_root)

    dynamic_reported: list[dict[str, Any]] = [
        {
            "surface_id": "dynamic.mcp_runtime_tools",
            "kind": "mcp",
            "reason": (
                "Plugin MCP tool names are discovered at runtime via list_tools / "
                "enabled plugin targets; catalog may print a subset. Default deny "
                "until approve_mcp_tool. Gated by skill.plugin-task / swe_tool.mcp_call."
            ),
            "catalog_tool_count": catalog["tool_count"],
            "connectors_without_printed_tools": catalog["without_tools"],
        },
        {
            "surface_id": "dynamic.workspace_file_slash",
            "kind": "slash_file",
            "reason": (
                "Workspace file-based slash commands under .agents/commands, "
                ".prometheus/commands, .cursor/commands, .claude/commands are "
                "discovered per linked workspace via discover_commands."
            ),
            "workspace_count": len(file_slash),
        },
    ]

    result = IntrospectionDiff(
        inventory_count=len(inv_ids),
        yaml_count=len(yaml_ids),
        missing_from_yaml=missing,
        extra_in_yaml=extra,
        dynamic_reported=dynamic_reported,
        catalog_mcp_tool_count=int(catalog["tool_count"]),
        catalog_connectors_with_tools=int(catalog["with_tools"]),
        catalog_connectors_without_tools=int(catalog["without_tools"]),
        workspace_file_slash_count=len(file_slash),
    )

    if include_fastapi:
        ok, live, err = inventory_fastapi_routes_runtime()
        result.fastapi_import_ok = ok
        result.fastapi_import_error = err
        result.fastapi_route_count = len(live) if ok else None
        if ok:
            live_missing = sorted(set(live) - yaml_ids)
            # Live FastAPI may include framework routes; only flag app-like paths.
            app_like = [s for s in live_missing if not s.endswith(".openapi.json") and "docs" not in s]
            if app_like:
                result.errors.append(f"fastapi_live_missing_from_yaml:{len(app_like)}")
                # Do not auto-merge into missing_from_yaml — static scan is authoritative
                # for CI; live check is advisory unless static already failed.

    errors: list[str] = []
    if not registry.is_file():
        errors.append(f"missing_registry:{registry}")
    for sid in missing:
        errors.append(f"static_missing_from_yaml:{sid}")
    # Dynamic meta surfaces must be present in YAML once introspection landed.
    for sid in sorted(DYNAMIC_META_SURFACE_IDS):
        if sid not in yaml_ids:
            errors.append(f"dynamic_meta_missing_from_yaml:{sid}")
    result.errors = errors
    result.static_ok = not any(e.startswith("static_missing_from_yaml:") for e in errors) and not any(
        e.startswith("missing_registry:") for e in errors
    )
    # Full ok also requires dynamic meta rows.
    return result


def validate_introspection(
    *,
    root: Optional[Path] = None,
    yaml_path: Optional[Path] = None,
    workspace_root: Optional[str] = None,
    include_fastapi: bool = False,
) -> dict[str, Any]:
    """CI entry: fail closed on static gaps; require dynamic meta residuals in YAML."""
    diff = diff_introspection(
        root=root,
        yaml_path=yaml_path,
        workspace_root=workspace_root,
        include_fastapi=include_fastapi,
    )
    return {
        "ok": len(diff.errors) == 0,
        "static_ok": diff.static_ok,
        "errors": list(diff.errors),
        "diff": diff.as_dict(),
    }


def ensure_dynamic_meta_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return inventory rows plus dynamic meta stubs if absent (for enrich helpers)."""
    by_id = {str(r.get("surface_id") or ""): dict(r) for r in rows}
    metas = [
        {
            "surface_id": "dynamic.mcp_runtime_tools",
            "family": "dynamic",
            "entrypoint": "mcp:list_tools+approve",
            "source_path": "backend/plugins/mcp_client.py",
            "residual": (
                "Tool names come from enabled plugin list_tools / catalog prints; "
                "default deny until approve_mcp_tool. Not expanded per-tool in YAML."
            ),
        },
        {
            "surface_id": "dynamic.workspace_file_slash",
            "family": "dynamic",
            "entrypoint": "slash:discover_commands",
            "source_path": "backend/tools/slash_commands.py",
            "residual": (
                "File-based slash commands are workspace-local "
                "(.agents/commands and peers); inventory cannot pin names."
            ),
        },
    ]
    for meta in metas:
        sid = meta["surface_id"]
        if sid not in by_id:
            by_id[sid] = meta
    return list(by_id.values())
