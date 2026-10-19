"""
Minimal stdio LSP for Prometheus: initialize → didOpen → textDocument/publishDiagnostics.

Uses the ast module (no extra deps). Reports syntax errors and undefined names.
"""
from __future__ import annotations

import ast
import builtins
import json
import sys

_BUILTINS = set(dir(builtins)) | {
    "__name__",
    "__file__",
    "__package__",
    "__doc__",
    "__annotations__",
    "self",
    "cls",
}


def _read_message() -> dict | None:
    headers: dict[str, str] = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        if b":" in line:
            k, v = line.decode("utf-8", errors="replace").split(":", 1)
            headers[k.strip().lower()] = v.strip()
    n = int(headers.get("content-length") or 0)
    if n <= 0:
        return None
    raw = sys.stdin.buffer.read(n)
    return json.loads(raw.decode("utf-8"))


def _write(payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    sys.stdout.buffer.flush()


def _notify(method: str, params: dict) -> None:
    _write({"jsonrpc": "2.0", "method": method, "params": params})


def _reply(msg_id, result) -> None:
    _write({"jsonrpc": "2.0", "id": msg_id, "result": result})


def find_definition(source: str, line: int, col: int) -> dict | None:
    """1-based line and column. Returns the defining line of the name under the cursor."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    target = ""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name):
            continue
        if int(getattr(node, "lineno", 0) or 0) != int(line):
            continue
        start = int(getattr(node, "col_offset", 0) or 0) + 1
        end = int(getattr(node, "end_col_offset", start) or start)
        if start <= int(col) <= max(end, start):
            target = node.id
            break
    if not target:
        return None
    best: tuple[int, int] | None = None
    fallback: tuple[int, int] | None = None

    def consider(lineno: int, column: int) -> None:
        nonlocal best, fallback
        spot = (int(lineno), int(column) + 1)
        fallback = spot if fallback is None or spot < fallback else fallback
        if spot[0] < int(line) or (spot[0] == int(line) and spot[1] <= int(col)):
            if best is None or spot > best:
                best = spot

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == target:
            consider(node.lineno, node.col_offset)
        elif isinstance(node, ast.Assign):
            for item in node.targets:
                if isinstance(item, ast.Name) and item.id == target:
                    consider(item.lineno, item.col_offset)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == target:
            consider(node.target.lineno, node.target.col_offset)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                if bound == target:
                    consider(node.lineno, node.col_offset)
        elif isinstance(node, ast.arg) and node.arg == target:
            consider(getattr(node, "lineno", 0) or 0, getattr(node, "col_offset", 0) or 0)
    chosen = best or fallback
    if not chosen or chosen[0] <= 0:
        return None
    return {"name": target, "line": chosen[0], "col": chosen[1]}


_DOCS: dict[str, str] = {}


def analyze_python(source: str) -> list[dict]:
    diags: list[dict] = []
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        line = max(0, int(e.lineno or 1) - 1)
        col = max(0, int(e.offset or 1) - 1)
        diags.append(
            {
                "range": {
                    "start": {"line": line, "character": col},
                    "end": {"line": line, "character": col + 1},
                },
                "severity": 1,
                "source": "prometheus-pylsp",
                "message": e.msg or "SyntaxError",
            }
        )
        return diags

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.scopes: list[set[str]] = [_BUILTINS.copy()]

        def _define(self, name: str) -> None:
            if name:
                self.scopes[-1].add(name)

        def _known(self, name: str) -> bool:
            return any(name in s for s in reversed(self.scopes))

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._define(node.name)
            inner = set(self.scopes[-1])
            for a in list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs):
                inner.add(a.arg)
            if node.args.vararg:
                inner.add(node.args.vararg.arg)
            if node.args.kwarg:
                inner.add(node.args.kwarg.arg)
            self.scopes.append(inner)
            self.generic_visit(node)
            self.scopes.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self._define(node.name)
            self.scopes.append(set(self.scopes[-1]))
            self.generic_visit(node)
            self.scopes.pop()

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                self._define(alias.asname or alias.name.split(".", 1)[0])

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            for alias in node.names:
                self._define(alias.asname or alias.name)

        def visit_Name(self, node: ast.Name) -> None:
            if isinstance(node.ctx, ast.Store):
                self._define(node.id)
            elif isinstance(node.ctx, ast.Load) and not self._known(node.id):
                diags.append(
                    {
                        "range": {
                            "start": {"line": max(0, node.lineno - 1), "character": max(0, node.col_offset)},
                            "end": {
                                "line": max(0, node.lineno - 1),
                                "character": max(0, node.col_offset + len(node.id)),
                            },
                        },
                        "severity": 1,
                        "source": "prometheus-pylsp",
                        "message": f"Undefined name '{node.id}'",
                    }
                )

        def visit_arg(self, node: ast.arg) -> None:
            self._define(node.arg)

        def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
            if node.name:
                self._define(node.name)
            self.generic_visit(node)

    Visitor().visit(tree)
    return diags


def _language_id(uri: str) -> str:
    if uri.endswith(".py"):
        return "python"
    return "plaintext"


def serve() -> None:
    while True:
        msg = _read_message()
        if msg is None:
            break
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            _reply(
                msg_id,
                {
                    "capabilities": {
                        "textDocumentSync": 1,
                        "definitionProvider": True,
                    },
                    "serverInfo": {"name": "prometheus-pylsp", "version": "1"},
                },
            )
        elif method == "initialized":
            continue
        elif method == "textDocument/didOpen":
            doc = (params.get("textDocument") or {})
            uri = doc.get("uri") or "file:///unknown.py"
            text = doc.get("text") or ""
            _DOCS[uri] = text
            diags = analyze_python(text) if _language_id(uri) == "python" or uri.endswith(".py") else []
            _notify(
                "textDocument/publishDiagnostics",
                {"uri": uri, "diagnostics": diags[:40]},
            )
        elif method == "textDocument/definition":
            doc = params.get("textDocument") or {}
            uri = doc.get("uri") or ""
            pos = params.get("position") or {}
            text = _DOCS.get(uri) or ""
            hit = find_definition(text, int(pos.get("line") or 0) + 1, int(pos.get("character") or 0) + 1)
            if not hit:
                _reply(msg_id, None)
            else:
                _reply(
                    msg_id,
                    {
                        "uri": uri,
                        "range": {
                            "start": {"line": hit["line"] - 1, "character": hit["col"] - 1},
                            "end": {"line": hit["line"] - 1, "character": hit["col"] - 1 + len(hit["name"])},
                        },
                    },
                )
        elif method == "shutdown":
            _reply(msg_id, None)
        elif method == "exit":
            break


if __name__ == "__main__":
    serve()
