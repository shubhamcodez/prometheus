"""Folder grants: an extra folder, read-only versus read-write, and path escape."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.folder_grants import (
    active_grants,
    add_grant,
    fresh_save_path,
    grant_for,
    list_granted_dir,
    read_granted_file,
    remove_grant,
    resolve_save,
    resolve_upload,
    write_granted_file,
)


class GrantTests(unittest.TestCase):
    def _box(self):
        box = {"grants": []}

        def get():
            return list(box["grants"])

        def set_(grants):
            box["grants"] = list(grants)

        return box, get, set_

    def test_read_grant_can_read_and_cannot_write(self):
        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "note.txt").write_text("hello", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                added = add_grant(str(root), "read")
                self.assertTrue(added["ok"], added)
                read = read_granted_file(str(root / "note.txt"))
                self.assertEqual(read.get("text"), "hello")
                denied = write_granted_file(str(root / "note.txt"), "nope")
                self.assertFalse(denied["ok"])
                self.assertIn("read only", denied["error"])
                outside = read_granted_file(str(root / ".." / "note.txt"))
                self.assertFalse(outside["ok"])

    def test_a_file_tool_reads_and_writes_only_inside_the_grant(self):
        from tools import workspace_io

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            notes = root / "notes"
            project.mkdir()
            notes.mkdir()
            (project / "note.txt").write_text("local", encoding="utf-8")
            (notes / "note.txt").write_text("secret", encoding="utf-8")
            with (
                patch("config.get_folder_grants", get),
                patch("config.set_folder_grants", set_),
                patch("tools.workspace_io.get_workspace_root", return_value=str(project)),
                patch("agents.execution_policy.deny_if_blocked", return_value=None),
            ):
                workspace_io._clear_ws_caches()
                added = add_grant(str(notes), "read")
                self.assertTrue(added["ok"], added)
                granted = workspace_io.read_file(str(notes / "note.txt"))
                self.assertEqual(granted.get("content"), "secret")
                local = workspace_io.read_file("note.txt")
                self.assertEqual(local.get("content"), "local")
                denied = workspace_io.write_file(str(notes / "note.txt"), "nope")
                self.assertFalse(denied["ok"])
                self.assertIn("read only", denied["error"])
                self.assertEqual((notes / "note.txt").read_text(encoding="utf-8"), "secret")
                outside = workspace_io.read_file(str(root / "other.txt"))
                self.assertFalse(outside["ok"])
                remove_grant(str(notes))
                add_grant(str(notes), "read_write")
                wrote = workspace_io.write_file(str(notes / "note.txt"), "updated")
                self.assertTrue(wrote["ok"], wrote)
                self.assertEqual((notes / "note.txt").read_text(encoding="utf-8"), "updated")
                self.assertEqual((project / "note.txt").read_text(encoding="utf-8"), "local")

    def test_a_secret_file_in_a_grant_is_not_listed_or_read(self):
        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            notes = Path(tmp) / "notes"
            notes.mkdir()
            (notes / ".env").write_text("API_KEY=secret", encoding="utf-8")
            (notes / "note.txt").write_text("hello", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                added = add_grant(str(notes), "read_write")
                self.assertTrue(added["ok"], added)
                listed = list_granted_dir(str(notes))
                self.assertTrue(listed["ok"], listed)
                self.assertFalse(any(item["name"] == ".env" for item in listed["entries"]))
                self.assertTrue(any(item["name"] == "note.txt" for item in listed["entries"]))
                hidden = read_granted_file(str(notes / ".env"))
                self.assertFalse(hidden["ok"])
                self.assertNotIn("API_KEY", hidden.get("text", ""))
                visible = read_granted_file(str(notes / "note.txt"))
                self.assertEqual(visible.get("text"), "hello")
                written = write_granted_file(str(notes / ".env"), "API_KEY=new")
                self.assertFalse(written["ok"])
                self.assertEqual((notes / ".env").read_text(encoding="utf-8"), "API_KEY=secret")
                upload = resolve_upload(str(notes / ".env"))
                self.assertFalse(upload["ok"])
                saved = fresh_save_path(str(notes / ".env"))
                self.assertFalse(saved["ok"])
                ticket = fresh_save_path(str(notes / "ticket.txt"))
                self.assertTrue(ticket["ok"], ticket)
                self.assertTrue(str(ticket["path"]).endswith("ticket.txt"))

    def test_the_coding_tools_list_and_read_a_granted_folder(self):
        from agents.swe_tools import dispatch

        class Project:
            def __init__(self, root: Path) -> None:
                self.root = root

            def list_rel_paths(self):
                return ["note.txt"]

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            notes = root / "notes"
            project.mkdir()
            notes.mkdir()
            (notes / "gate code.txt").write_text("SFO", encoding="utf-8")
            with (
                patch("config.get_folder_grants", get),
                patch("config.set_folder_grants", set_),
                patch("agents.execution_policy.deny_if_blocked", return_value=None),
            ):
                added = add_grant(str(notes), "read")
                self.assertTrue(added["ok"], added)
                listed = dispatch(Project(project), "list_dir", {"path": str(notes)}, run_id="t", plan=[])
                self.assertTrue(listed["ok"], listed)
                self.assertTrue(any(Path(item).name == "gate code.txt" for item in listed["paths"]))
                target = next(item for item in listed["paths"] if Path(item).name == "gate code.txt")
                read = dispatch(Project(project), "read_file", {"path": target}, run_id="t", plan=[])
                self.assertTrue(read["ok"], read)
                self.assertIn("SFO", read["content"])
                rows = notes / "rows.txt"
                rows.write_text("one\ntwo\nthree\n", encoding="utf-8")
                window = dispatch(
                    Project(project),
                    "read_file",
                    {"path": str(rows), "offset": 2, "limit": 1},
                    run_id="t",
                    plan=[],
                )
                self.assertTrue(window["ok"], window)
                self.assertIn("2|two", window["content"])
                self.assertNotIn("1|one", window["content"])
                self.assertNotIn("3|three", window["content"])
                self.assertTrue(window["truncated"])
                outside = dispatch(Project(project), "list_dir", {"path": str(root)}, run_id="t", plan=[])
                self.assertFalse(outside["ok"])
                project_list = dispatch(Project(project), "list_dir", {"path": ""}, run_id="t", plan=[])
                self.assertEqual(project_list.get("paths"), ["note.txt"])

    def test_the_coding_tools_search_a_granted_folder(self):
        from agents.swe_tools import dispatch

        class Project:
            def __init__(self, root: Path) -> None:
                self.root = root

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            notes = root / "notes"
            project.mkdir()
            notes.mkdir()
            (project / "local.txt").write_text("local only", encoding="utf-8")
            (notes / "gate code.txt").write_text("SFO evening fare\n", encoding="utf-8")
            (notes / "other.txt").write_text("unrelated note\n", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                added = add_grant(str(notes), "read")
                self.assertTrue(added["ok"], added)
                found = dispatch(
                    Project(project),
                    "grep",
                    {"pattern": "SFO", "path": str(notes)},
                    run_id="t",
                    plan=[],
                )
                self.assertTrue(found["ok"], found)
                self.assertTrue(any(Path(item["path"]).name == "gate code.txt" and "SFO" in item["snippet"] for item in found["matches"]))
                self.assertFalse(any(Path(item["path"]).name == "other.txt" for item in found["matches"]))
                outside = dispatch(Project(project), "grep", {"pattern": "SFO", "path": str(root)}, run_id="t", plan=[])
                self.assertFalse(outside["ok"])
                project_only = dispatch(Project(project), "grep", {"pattern": "SFO"}, run_id="t", plan=[])
                self.assertFalse(any("gate code.txt" in str(item.get("path")) for item in project_only.get("matches") or []))

    def test_a_symlink_inside_the_grant_cannot_escape(self):
        import os

        from tools.folder_grants import resolve_upload

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grant = root / "grant"
            outside = root / "outside"
            grant.mkdir()
            outside.mkdir()
            secret = outside / "secret.txt"
            secret.write_text("secret-fare", encoding="utf-8")
            link = grant / "note.txt"
            try:
                os.symlink(secret, link)
            except OSError as exc:
                self.skipTest(str(exc))
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(grant), "read_write")["ok"])
                read = read_granted_file(str(link))
                self.assertFalse(read["ok"])
                upload = resolve_upload(str(link))
                self.assertFalse(upload["ok"])
                written = write_granted_file(str(link), "nope")
                self.assertFalse(written["ok"])
                self.assertEqual(secret.read_text(encoding="utf-8"), "secret-fare")

    def test_a_hard_link_inside_the_grant_cannot_escape(self):
        import os

        from tools.folder_grants import resolve_save, resolve_upload

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grant = root / "grant"
            outside = root / "outside"
            grant.mkdir()
            outside.mkdir()
            secret = outside / "secret.txt"
            secret.write_text("secret-fare", encoding="utf-8")
            link = grant / "note.txt"
            try:
                os.link(secret, link)
            except OSError as exc:
                self.skipTest(str(exc))
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(grant), "read_write")["ok"])
                read = read_granted_file(str(link))
                self.assertFalse(read["ok"])
                upload = resolve_upload(str(link))
                self.assertFalse(upload["ok"])
                saved = resolve_save(str(link))
                self.assertFalse(saved["ok"])
                written = write_granted_file(str(link), "nope")
                self.assertFalse(written["ok"])
                self.assertEqual(secret.read_text(encoding="utf-8"), "secret-fare")

    def test_a_reserved_device_name_is_not_opened(self):
        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(root), "read_write")["ok"])
                for name in ("CON.txt", "nul", "COM1.txt", "note.txt:secret", "note.txt."):
                    read = read_granted_file(str(root / name))
                    written = write_granted_file(str(root / name), "x")
                    saved = resolve_save(str(root / name))
                    upload = resolve_upload(str(root / name))
                    for result in (read, written, saved, upload):
                        self.assertFalse(result["ok"], name)
                        self.assertIn("not allowed", result["error"])
                wrote = write_granted_file(str(root / "note.txt"), "saved")
                self.assertTrue(wrote["ok"], wrote)
                self.assertEqual((root / "note.txt").read_text(encoding="utf-8"), "saved")

    def test_a_linked_folder_inside_the_grant_cannot_escape(self):
        import os

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grant = root / "grant"
            outside = root / "outside"
            grant.mkdir()
            outside.mkdir()
            secret = outside / "secret.txt"
            secret.write_text("secret-fare", encoding="utf-8")
            linkdir = grant / "docs"
            try:
                os.symlink(outside, linkdir, target_is_directory=True)
            except OSError as exc:
                self.skipTest(str(exc))
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(grant), "read_write")["ok"])
                read = read_granted_file(str(linkdir / "secret.txt"))
                self.assertFalse(read["ok"])
                written = write_granted_file(str(linkdir / "new.txt"), "nope")
                self.assertFalse(written["ok"])
                self.assertFalse((outside / "new.txt").exists())
                self.assertEqual(secret.read_text(encoding="utf-8"), "secret-fare")

    def test_read_write_grant_writes_inside_only(self):
        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(root), "read_write")["ok"])
                wrote = write_granted_file(str(root / "out.txt"), "saved")
                self.assertTrue(wrote["ok"], wrote)
                self.assertEqual((root / "out.txt").read_text(encoding="utf-8"), "saved")
                removed = remove_grant(str(root))
                self.assertEqual(removed["grants"], [])
                self.assertFalse(read_granted_file(str(root / "out.txt"))["ok"])

    def test_a_large_granted_write_is_refused(self):
        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("config.get_folder_grants", get),
                patch("config.set_folder_grants", set_),
                patch("tools.folder_grants._MAX_READ", 10),
            ):
                self.assertTrue(add_grant(str(root), "read_write")["ok"])
                blob = "KEEP" + ("A" * 40) + "SECRET-TAIL"
                refused = write_granted_file(str(root / "big.txt"), blob)
                short = write_granted_file(str(root / "note.txt"), "hello")
                self.assertFalse(refused["ok"])
                self.assertIn("write limit", refused["error"])
                self.assertNotIn("SECRET-TAIL", str(refused))
                self.assertFalse((root / "big.txt").exists())
                self.assertTrue(short["ok"])
                self.assertEqual((root / "note.txt").read_text(encoding="utf-8"), "hello")

    def _alias_roots(self) -> list[str]:
        """Drive-root and home spellings that resolve() accepts without creating a file."""
        found: list[str] = []
        home = Path.home()
        candidates = [
            rf"\\localhost\C$\Users\{home.name}",
            rf"\\127.0.0.1\C$\Users\{home.name}",
            rf"\\?\UNC\localhost\C$\Users\{home.name}",
        ]
        try:
            import socket

            host = socket.gethostname()
        except OSError:
            host = ""
        if host:
            candidates.append(rf"\\{host}\C$\Users\{home.name}")
            candidates.append(rf"\\?\UNC\{host}\C$\Users\{home.name}")
        for raw in candidates:
            try:
                folder = Path(raw)
                if folder.is_dir() and folder.samefile(home):
                    found.append(raw)
            except OSError:
                continue
        if os.name != "nt":
            return found
        import ctypes
        from ctypes import wintypes

        query = ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW
        query.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        query.restype = wintypes.BOOL
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            mount = f"{letter}:\\"
            if not Path(mount).exists():
                continue
            buf = ctypes.create_unicode_buffer(1024)
            if not query(mount, buf, len(buf)):
                continue
            vol = buf.value
            if not vol:
                continue
            found.append(vol.rstrip("\\"))
            found.append(vol.replace("\\", "/").rstrip("/"))
        return found

    def test_refuses_a_drive_root(self):
        box, get, set_ = self._box()
        roots = ["C:\\", "C:/"]
        for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
            root = Path(f"{letter}:/")
            if root.exists():
                roots.append(str(root))
        extended = Path(r"\\?\C:\\")
        if extended.exists():
            roots.append(str(extended))
        home = Path.home()
        extended_home = Path("\\\\?\\" + str(home))
        if extended_home.exists():
            roots.append(str(extended_home))
        roots.extend(self._alias_roots())
        from tools.workspace_io import link_workspace

        probe = "prometheus-grant-probe.txt"
        with (
            patch("config.get_folder_grants", get),
            patch("config.set_folder_grants", set_),
            patch("tools.workspace_io.set_workspace_root") as remember,
            patch("tools.workspace_io._clear_ws_caches"),
        ):
            for raw in roots:
                box["grants"] = []
                refused = add_grant(raw, "read_write")
                self.assertFalse(refused["ok"], raw)
                self.assertEqual(box["grants"], [], raw)
                linked = link_workspace(raw)
                self.assertFalse(linked["ok"], raw)
                remember.assert_not_called()
                box["grants"] = [{"path": raw, "mode": "read_write"}]
                target = str(Path(raw) / probe)
                try:
                    self.assertIsNone(grant_for(raw), raw)
                    self.assertIsNone(grant_for(target), raw)
                    self.assertEqual(active_grants(), [], raw)
                    from agents.browser_use.loop import browser_instructions

                    self.assertNotIn(raw, browser_instructions(), raw)
                    saved_root = resolve_save(raw)
                    saved = resolve_save(target)
                    uploaded = resolve_upload(target)
                    fresh_root = fresh_save_path(raw)
                    fresh = fresh_save_path(target)
                    self.assertFalse(saved_root["ok"], raw)
                    self.assertFalse(saved["ok"], raw)
                    self.assertFalse(uploaded["ok"], raw)
                    self.assertFalse(fresh_root["ok"], raw)
                    self.assertFalse(fresh["ok"], raw)
                    wrote = write_granted_file(target, "nope")
                    self.assertFalse(wrote["ok"], raw)
                    self.assertFalse(Path(target).exists(), raw)
                    self.assertFalse(list_granted_dir(raw)["ok"], raw)
                finally:
                    leftover = Path(target)
                    if leftover.is_file():
                        leftover.unlink()

    def test_a_large_granted_file_is_not_read(self):
        box, get, set_ = self._box()
        reads = {"n": 0}
        real = Path.read_bytes

        def wrapped(self, *args, **kwargs):
            reads["n"] += 1
            return real(self, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.txt").write_bytes(b"A" * 20 + b"SECRET-TAIL")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_), patch(
                "tools.folder_grants._MAX_READ", 10
            ), patch.object(Path, "read_bytes", wrapped):
                self.assertTrue(add_grant(str(root), "read")["ok"])
                refused = read_granted_file(str(root / "big.txt"))
        self.assertFalse(refused["ok"])
        self.assertIn("read limit", refused["error"])
        self.assertEqual(reads["n"], 0)
        self.assertNotIn("SECRET-TAIL", str(refused))

    def test_a_growing_granted_file_stops_at_the_cap(self):
        box, get, set_ = self._box()
        seen = {"n": 0}
        real_open = Path.open
        real_stat = Path.stat

        class _Cap:
            def __init__(self, raw):
                self.raw = raw

            def read(self, n=-1):
                data = self.raw.read(n)
                seen["n"] = max(seen["n"], len(data))
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.raw.close()
                return False

        def wrapped_open(self, *args, **kwargs):
            raw = real_open(self, *args, **kwargs)
            if self.name == "big.txt":
                return _Cap(raw)
            return raw

        def wrapped_stat(self, *args, **kwargs):
            st = real_stat(self, *args, **kwargs)
            if self.name == "big.txt":
                return type("Stat", (), {"st_size": 4, "st_mode": st.st_mode})()
            return st

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "big.txt").write_bytes(b"KEEP" + b"A" * 40 + b"SECRET-TAIL")
            with (
                patch("config.get_folder_grants", get),
                patch("config.set_folder_grants", set_),
                patch("tools.folder_grants._MAX_READ", 10),
                patch.object(Path, "open", wrapped_open),
                patch.object(Path, "stat", wrapped_stat),
            ):
                self.assertTrue(add_grant(str(root), "read")["ok"])
                refused = read_granted_file(str(root / "big.txt"))
        self.assertFalse(refused["ok"])
        self.assertIn("read limit", refused["error"])
        self.assertNotIn("SECRET-TAIL", str(refused))
        self.assertEqual(seen["n"], 11)

    def test_a_folder_list_names_files_and_skips_an_outside_link(self):
        import os

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grant = root / "grant"
            outside = root / "outside"
            grant.mkdir()
            outside.mkdir()
            (grant / "note.txt").write_text("hello", encoding="utf-8")
            (grant / "trips").mkdir()
            (grant / "trips" / "passport.txt").write_text("ada", encoding="utf-8")
            secret = outside / "secret.txt"
            secret.write_text("secret-fare", encoding="utf-8")
            try:
                os.symlink(secret, grant / "leak.txt")
                os.symlink(outside, grant / "docs", target_is_directory=True)
            except OSError as exc:
                self.skipTest(str(exc))
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(grant), "read")["ok"])
                listed = list_granted_dir(str(grant))
                self.assertTrue(listed["ok"], listed)
                names = [item["name"] for item in listed["entries"]]
                self.assertEqual(names, ["trips", "note.txt"])
                self.assertEqual(listed["entries"][0]["kind"], "dir")
                self.assertEqual(
                    Path(listed["entries"][0]["path"]).resolve(),
                    (grant / "trips").resolve(),
                )
                self.assertEqual(
                    Path(listed["entries"][1]["path"]).resolve(),
                    (grant / "note.txt").resolve(),
                )
                nested = list_granted_dir(str(grant / "trips"))
                self.assertEqual(
                    Path(nested["entries"][0]["path"]).resolve(),
                    (grant / "trips" / "passport.txt").resolve(),
                )
                self.assertFalse(list_granted_dir(str(grant / "docs"))["ok"])
                self.assertFalse(list_granted_dir(str(outside))["ok"])
                not_dir = list_granted_dir(str(grant / "note.txt"))
                self.assertFalse(not_dir["ok"])
                self.assertIn("Not a folder", not_dir["error"])

    def test_a_hard_linked_file_is_not_listed(self):
        import os

        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            grant = root / "grant"
            outside = root / "outside"
            grant.mkdir()
            outside.mkdir()
            original = grant / "note.txt"
            original.write_text("hello", encoding="utf-8")
            try:
                os.link(original, outside / "alias.txt")
            except OSError as exc:
                self.skipTest(str(exc))
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(grant), "read")["ok"])
                listed = list_granted_dir(str(grant))
                self.assertTrue(listed["ok"], listed)
                self.assertEqual(listed["entries"], [])

    def test_a_long_folder_list_stops_at_the_limit(self):
        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "one.txt").write_text("1", encoding="utf-8")
            (root / "two.txt").write_text("2", encoding="utf-8")
            with (
                patch("config.get_folder_grants", get),
                patch("config.set_folder_grants", set_),
                patch("tools.folder_grants._LIST_LIMIT", 1),
            ):
                self.assertTrue(add_grant(str(root), "read")["ok"])
                listed = list_granted_dir(str(root))
        self.assertTrue(listed["ok"], listed)
        self.assertEqual(len(listed["entries"]), 1)
        self.assertTrue(listed["truncated"])

    def test_a_download_name_does_not_replace_an_existing_file(self):
        box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "PB-1001.txt").write_text("keep this", encoding="utf-8")
            (root / "PB-1001 (2).txt").write_text("also keep", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(root), "read_write")["ok"])
                first = fresh_save_path(str(root / "new.txt"))
                self.assertEqual(Path(first["path"]).resolve(), (root / "new.txt").resolve())
                taken = fresh_save_path(str(root / "PB-1001.txt"))
                self.assertEqual(
                    Path(taken["path"]).resolve(),
                    (root / "PB-1001 (3).txt").resolve(),
                )
                self.assertEqual((root / "PB-1001.txt").read_text(encoding="utf-8"), "keep this")
                self.assertEqual((root / "PB-1001 (2).txt").read_text(encoding="utf-8"), "also keep")
                outside = fresh_save_path(str(root.parent / "PB-1001.txt"))
                self.assertFalse(outside["ok"])

    def test_a_read_only_grant_is_not_overwritten_by_checkpoint_restore(self):
        from tools.workspace_io import write_file_raw

        _box, get, set_ = self._box()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            note = root / "note.txt"
            note.write_text("hello", encoding="utf-8")
            with patch("config.get_folder_grants", get), patch("config.set_folder_grants", set_):
                self.assertTrue(add_grant(str(root), "read")["ok"])
                result = write_file_raw(str(note), "pwned")
            self.assertFalse(result.get("ok"), result)
            self.assertEqual(note.read_text(encoding="utf-8"), "hello")


if __name__ == "__main__":
    unittest.main()
