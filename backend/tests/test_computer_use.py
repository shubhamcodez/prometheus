"""Unit tests for computer-use helpers (no display / API)."""
from __future__ import annotations

import unittest

from agents.computer_use.budget import parse_duration, steps_for_budget
from agents.computer_use.perception import dpi_mouse_mapping
from agents.computer_use.chess import analyze_position
from agents.computer_use.chess_geom import square_center_screen, square_to_frac
from agents.computer_use.fen import (
    board_from_placement,
    format_grid,
    grid_to_placement,
    normalize_placement,
    piece_count,
)
from agents.computer_use.verify import (
    NO_CHANGE,
    PIXEL_CHANGE_ONLY,
    TASK_PROGRESS,
    TaskState,
    classify_verify,
    effect_happened,
    expects_visual_change,
)


class KeyNameTests(unittest.TestCase):
    def test_arrow_and_page_keys_use_desktop_names(self):
        from agents.computer_use.actions import _normalize_key

        self.assertEqual(_normalize_key("ArrowDown"), "down")
        self.assertEqual(_normalize_key("arrow down"), "down")
        self.assertEqual(_normalize_key("page down"), "pagedown")
        self.assertEqual(_normalize_key("PageUp"), "pageup")
        self.assertEqual(_normalize_key("Return"), "enter")
        self.assertEqual(_normalize_key("Control"), "ctrl")

    def test_a_hotkey_chord_uses_those_names(self):
        from agents.computer_use.actions import hotkey_names

        self.assertEqual(hotkey_names(["Control", "Arrow Down"]), ["ctrl", "down"])
        self.assertEqual(hotkey_names(["page down"]), ["pagedown"])
        self.assertEqual(hotkey_names(["", "  "]), [])


class BudgetTests(unittest.TestCase):
    def test_parse_duration(self):
        self.assertIsNone(parse_duration("open chrome"))
        self.assertEqual(parse_duration("keep going for 10 minutes"), 600.0)
        self.assertEqual(parse_duration("play for 1 hour"), 3600.0)
        self.assertGreaterEqual(steps_for_budget(600), 200)


class GeomTests(unittest.TestCase):
    def test_a1_white_bottom_left(self):
        fx, fy = square_to_frac("a1", True)
        self.assertAlmostEqual(fx, 0.5 / 8)
        self.assertAlmostEqual(fy, 7.5 / 8)

    def test_h8_white_top_right(self):
        fx, fy = square_to_frac("h8", True)
        self.assertAlmostEqual(fx, 7.5 / 8)
        self.assertAlmostEqual(fy, 0.5 / 8)

    def test_center_pixels(self):
        x, y = square_center_screen("e4", 0, 0, 800, 800, True)
        self.assertEqual(x, 450)
        self.assertEqual(y, 450)


class FenTests(unittest.TestCase):
    def test_start_placement(self):
        p = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
        self.assertEqual(normalize_placement(p), p)
        self.assertEqual(piece_count(p), 32)
        board = board_from_placement(p, "w")
        self.assertIsNotNone(board)
        self.assertTrue(board.turn)

    def test_rejects_bad(self):
        self.assertIsNone(normalize_placement("not-a-fen"))
        self.assertIsNone(board_from_placement("8/8/8/8/8/8/8/8", "w"))

    def test_grid_to_placement_start(self):
        ranks = [
            list("rnbqkbnr"),
            list("pppppppp"),
            [""] * 8,
            [""] * 8,
            [""] * 8,
            [""] * 8,
            list("PPPPPPPP"),
            list("RNBQKBNR"),
        ]
        p = grid_to_placement(ranks)
        self.assertEqual(p, "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR")
        self.assertIn("a b c d e f g h", format_grid(p))


class EngineToolTests(unittest.TestCase):
    def test_analyze_start(self):
        from agents.computer_use.engine import HAS_CHESS

        if not HAS_CHESS:
            self.skipTest("python-chess not installed")
        out = analyze_position(
            {
                "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR",
                "side_to_move": "w",
            }
        )
        self.assertIn("White to move", out)
        self.assertIn("Suggested:", out)


class DpiTests(unittest.TestCase):
    def test_scaled_primary(self):
        sx, sy, ox, oy = dpi_mouse_mapping(2560, 1440, 0, 0, 1920, 1080)
        self.assertAlmostEqual(sx, 1920 / 2560, places=5)
        self.assertAlmostEqual(sy, 1080 / 1440, places=5)
        self.assertEqual((ox, oy), (0, 0))


class VerifyTests(unittest.TestCase):
    def test_click_expects_change(self):
        self.assertTrue(expects_visual_change("click"))
        self.assertFalse(expects_visual_change("wait"))
        self.assertFalse(expects_visual_change("analyze_chess"))

    def test_screenshot_only_change_is_not_verified_progress(self):
        """F14 / TC-0281: hash delta alone must not mark success."""
        same = TaskState(focus_key="win:1:pid=9:Notepad")
        verdict = classify_verify(
            before_hash="aaaaaaaaaaaaaaaa",
            after_hash="bbbbbbbbbbbbbbbb",
            before_state=same,
            after_state=same,
            expect_change=True,
        )
        self.assertEqual(verdict.kind, PIXEL_CHANGE_ONLY)
        self.assertTrue(verdict.pixel_changed)
        self.assertFalse(verdict.task_changed)
        self.assertFalse(verdict.verified_progress)
        self.assertFalse(verdict.is_miss)
        self.assertFalse(
            effect_happened(
                "aaaaaaaaaaaaaaaa",
                "bbbbbbbbbbbbbbbb",
                expect_change=True,
                before_state=same,
                after_state=same,
            )
        )

    def test_screenshot_only_change_without_task_state_is_not_progress(self):
        verdict = classify_verify(
            before_hash="hash-before-xxxx",
            after_hash="hash-after-yyyyy",
            before_state=TaskState(),
            after_state=TaskState(),
            expect_change=True,
        )
        self.assertEqual(verdict.kind, PIXEL_CHANGE_ONLY)
        self.assertFalse(verdict.verified_progress)
        self.assertFalse(
            effect_happened(
                "hash-before-xxxx",
                "hash-after-yyyyy",
                expect_change=True,
            )
        )

    def test_task_relevant_state_change_is_verified_progress(self):
        before = TaskState(focus_key="win:1:pid=9:Desktop")
        after = TaskState(focus_key="win:2:pid=11:Notepad")
        verdict = classify_verify(
            before_hash="aaaaaaaaaaaaaaaa",
            after_hash="bbbbbbbbbbbbbbbb",
            before_state=before,
            after_state=after,
            expect_change=True,
        )
        self.assertEqual(verdict.kind, TASK_PROGRESS)
        self.assertTrue(verdict.verified_progress)
        self.assertTrue(
            effect_happened(
                "aaaaaaaaaaaaaaaa",
                "bbbbbbbbbbbbbbbb",
                expect_change=True,
                before_state=before,
                after_state=after,
            )
        )

    def test_marker_change_counts_as_task_progress_even_if_pixels_match(self):
        before = TaskState(focus_key="win:1:pid=9:Chess", markers=("fen=start",))
        after = TaskState(focus_key="win:1:pid=9:Chess", markers=("fen=moved",))
        verdict = classify_verify(
            before_hash="samehashsamehash",
            after_hash="samehashsamehash",
            before_state=before,
            after_state=after,
            expect_change=True,
        )
        self.assertEqual(verdict.kind, TASK_PROGRESS)
        self.assertTrue(verdict.verified_progress)
        self.assertFalse(verdict.pixel_changed)

    def test_no_change_is_a_miss_for_zoom(self):
        state = TaskState(focus_key="win:1:pid=9:Settings")
        verdict = classify_verify(
            before_hash="samehashsamehash",
            after_hash="samehashsamehash",
            before_state=state,
            after_state=state,
            expect_change=True,
        )
        self.assertEqual(verdict.kind, NO_CHANGE)
        self.assertTrue(verdict.is_miss)
        self.assertFalse(verdict.verified_progress)

    def test_pixel_only_does_not_advance_plan_index(self):
        """Regression: loop must not treat hash-only deltas as plan progress."""
        from agents.computer_use.memory import WorkingMemory
        from agents.computer_use.verify import PIXEL_CHANGE_ONLY as kind

        mem = WorkingMemory()
        plan_index = 0
        plan_len = 3
        verdict = classify_verify(
            before_hash="aaaaaaaaaaaaaaaa",
            after_hash="bbbbbbbbbbbbbbbb",
            before_state=TaskState(focus_key="win:1:pid=1:App"),
            after_state=TaskState(focus_key="win:1:pid=1:App"),
            expect_change=True,
        )
        self.assertEqual(verdict.kind, kind)
        # Mirror loop.py F14 branching for progress.
        if verdict.is_miss:
            mem.stuck += 1
            advanced = False
        elif verdict.verified_progress:
            mem.stuck = 0
            plan_index = min(plan_index + 1, plan_len - 1)
            advanced = True
        else:
            mem.stuck = 0
            advanced = False
        self.assertFalse(advanced)
        self.assertEqual(plan_index, 0)
        self.assertFalse(verdict.verified_progress)


class ZoomTests(unittest.TestCase):
    def test_zoom_keeps_the_target_and_maps_back(self):
        from PIL import Image

        from agents.computer_use.perception import encode_png, vision_to_shot, zoom_around

        img = Image.new("RGB", (800, 600), (10, 10, 10))
        img.putpixel((700, 500), (255, 0, 0))
        png, left, top = zoom_around(encode_png(img), 700, 500, side=200)
        crop = Image.open(__import__("io").BytesIO(png))
        self.assertLessEqual(crop.size[0], 200)
        local = crop.getpixel((700 - left, 500 - top))
        self.assertEqual(local, (255, 0, 0))
        self.assertEqual(vision_to_shot(15, 8, 2, 2, (left, top)), (30 + left, 16 + top))

    def test_zoom_stays_inside_a_tiny_screenshot(self):
        from io import BytesIO

        from PIL import Image

        from agents.computer_use.perception import encode_png, zoom_around

        img = Image.new("RGB", (40, 30), (0, 0, 0))
        img.putpixel((10, 10), (255, 0, 0))
        png, left, top = zoom_around(encode_png(img), 10, 10, side=520)
        crop = Image.open(BytesIO(png))
        self.assertLessEqual(crop.size[0], 40)
        self.assertLessEqual(crop.size[1], 30)
        self.assertGreaterEqual(10 - left, 0)
        self.assertGreaterEqual(10 - top, 0)
        self.assertEqual(crop.getpixel((10 - left, 10 - top)), (255, 0, 0))

    def test_zoom_view_does_not_decode_a_png(self):
        from unittest.mock import patch

        from PIL import Image

        from agents.computer_use.perception import ScreenShot
        import agents.computer_use.perception as perception

        image = Image.new("RGB", (800, 600), (10, 10, 10))
        image.putpixel((700, 500), (255, 0, 0))
        shot = ScreenShot(png=b"", width=800, height=600, image=image)
        calls = {"n": 0}
        real = perception.decode_png

        def wrapped(data):
            calls["n"] += 1
            return real(data)

        with patch.object(perception, "decode_png", wrapped):
            crop, left, top = perception.zoom_view(shot, 700, 500, side=200)
            vis, width, height, sx, sy, _digest = perception.vision_from_image(crop, max_side=1280)
        self.assertEqual(calls["n"], 0)
        self.assertEqual(crop.getpixel((700 - left, 500 - top)), (255, 0, 0))
        self.assertEqual((width, height), crop.size)
        self.assertEqual((sx, sy), (1.0, 1.0))
        self.assertTrue(vis.startswith(b"\x89PNG"))
        self.assertEqual(shot.png, b"")

    def test_board_grid_uses_the_raw_crop(self):
        from unittest.mock import patch

        from PIL import Image

        from agents.computer_use.perception import ScreenShot
        import agents.computer_use.perception as perception

        image = Image.new("RGB", (400, 300), (240, 240, 240))
        shot = ScreenShot(png=b"", width=400, height=300, image=image)
        calls = {"n": 0}
        real = perception.decode_png

        def wrapped(data):
            calls["n"] += 1
            return real(data)

        with patch.object(perception, "decode_png", wrapped):
            crop = perception.crop_image(shot, 40, 20, 160, 160)
            labeled = perception.draw_board_grid(crop, True)
            vis, width, height, _sx, _sy, _digest = perception.vision_from_image(labeled, max_side=768)
        self.assertEqual(calls["n"], 0)
        self.assertEqual(crop.size, (160, 160))
        self.assertEqual(labeled.size, (160, 160))
        self.assertEqual(crop.getpixel((80, 80)), (240, 240, 240))
        self.assertEqual(labeled.getpixel((0, 80)), (20, 20, 20))
        self.assertEqual((width, height), (160, 160))
        self.assertTrue(vis.startswith(b"\x89PNG"))
        self.assertEqual(shot.png, b"")


class TypeAimTests(unittest.TestCase):
    def test_typing_clicks_the_aimed_point_first(self):
        from unittest.mock import patch

        import agents.computer_use.actions as actions

        calls: list[tuple] = []

        class _Mouse:
            def click(self, x, y):
                calls.append(("click", x, y))

            def moveTo(self, x, y, duration=0):
                calls.append(("move", x, y))

            def scroll(self, amount):
                calls.append(("scroll", amount))

            def hotkey(self, *keys):
                calls.append(("hotkey", keys))

            def write(self, text, interval=0):
                calls.append(("write", text))

            def press(self, key):
                calls.append(("press", key))

        previous = actions.pyautogui
        previous_flag = actions.HAS_PYAUTOGUI
        actions.pyautogui = _Mouse()
        actions.HAS_PYAUTOGUI = True
        try:
            with (
                patch("agents.execution_policy.assert_allowed", return_value=None),
                patch("agents.hitl.is_desktop_armed", return_value=True),
                patch("agents.hitl.needs_approval", return_value=False),
            ):
                typed = actions.execute_action({"action": "type", "x": 12, "y": 34, "text": "SFO"})
                plain = actions.execute_action({"action": "type", "text": "JFK"})
                pressed = actions.execute_action({"action": "press", "x": 3, "y": 4, "key": "enter"})
                partial = actions.execute_action({"action": "type", "x": 12, "text": "LAX"})
                aimed = actions.execute_action({"action": "hotkey", "x": 8, "y": 9, "keys": ["ctrl", "t"]})
                plain_keys = actions.execute_action({"action": "hotkey", "keys": ["ctrl", "l"]})
                aimed_scroll = actions.execute_action({"action": "scroll", "x": 15, "y": 25, "scroll_amount": 2})
                plain_scroll = actions.execute_action({"action": "scroll", "scroll_amount": 1})
                upward = actions.execute_action({"action": "scroll", "scroll_amount": -2})
                huge = actions.execute_action({"action": "scroll", "scroll_amount": 100})
                blank = actions.execute_action({"action": "hotkey", "x": 1, "y": 2, "keys": ["", " "]})
                empty = actions.execute_action({"action": "type", "x": 9, "y": 9, "text": ""})
                spaces = actions.execute_action({"action": "type", "x": 9, "y": 9, "text": "   "})
                padded = actions.execute_action({"action": "type", "text": " SFO "})
        finally:
            actions.pyautogui = previous
            actions.HAS_PYAUTOGUI = previous_flag
        select_all = ("command", "a") if __import__("sys").platform == "darwin" else ("ctrl", "a")
        self.assertEqual(calls[0], ("click", 12, 34))
        self.assertEqual(calls[1], ("hotkey", select_all))
        self.assertEqual(calls[2], ("write", "SFO"))
        self.assertIn("SFO", typed)
        self.assertEqual(calls[3], ("write", "JFK"))
        self.assertIn("JFK", plain)
        self.assertEqual(calls[4], ("click", 3, 4))
        self.assertEqual(calls[5], ("press", "enter"))
        self.assertIn("enter", pressed.lower())
        self.assertEqual(calls[6], ("write", "LAX"))
        self.assertNotIn(("click", 12, None), calls)
        self.assertEqual(calls[7], ("click", 8, 9))
        self.assertEqual(calls[8], ("hotkey", ("ctrl", "t")))
        self.assertIn("ctrl+t", aimed.lower())
        self.assertEqual(calls[9], ("hotkey", ("ctrl", "l")))
        self.assertIn("ctrl+l", plain_keys.lower())
        self.assertEqual(calls[10], ("move", 15, 25))
        self.assertEqual(calls[11], ("scroll", -2))
        self.assertIn("2", aimed_scroll)
        self.assertEqual(calls[12], ("scroll", -1))
        self.assertEqual(calls[13], ("scroll", 2))
        self.assertIn("2", upward)
        self.assertEqual(calls[14], ("scroll", -20))
        self.assertIn("20", huge)
        self.assertIn("non-empty", blank)
        self.assertIn("requires text", empty)
        self.assertIn("requires text", spaces)
        self.assertIn(("write", "SFO"), calls)
        self.assertNotIn(("write", " SFO "), calls)
        self.assertIn("SFO", padded)

    def test_a_long_string_is_pasted_and_the_clipboard_is_restored(self):
        from unittest.mock import patch

        import agents.computer_use.actions as actions

        calls: list[tuple] = []
        clip = {"value": "previous note"}

        class _Mouse:
            def click(self, x, y):
                calls.append(("click", x, y))

            def hotkey(self, *keys):
                calls.append(("hotkey", keys))

            def write(self, text, interval=0):
                calls.append(("write", text))

        class _Clip:
            @staticmethod
            def paste():
                return clip["value"]

            @staticmethod
            def copy(text):
                calls.append(("copy", text))
                clip["value"] = text

        previous = actions.pyautogui
        previous_flag = actions.HAS_PYAUTOGUI
        actions.pyautogui = _Mouse()
        actions.HAS_PYAUTOGUI = True
        text = "San Francisco to New York evening"
        try:
            with (
                patch("agents.execution_policy.assert_allowed", return_value=None),
                patch("agents.hitl.is_desktop_armed", return_value=True),
                patch("agents.hitl.needs_approval", return_value=False),
                patch.dict("sys.modules", {"pyperclip": _Clip}),
            ):
                result = actions.execute_action({"action": "type", "x": 4, "y": 5, "text": text})
        finally:
            actions.pyautogui = previous
            actions.HAS_PYAUTOGUI = previous_flag
        paste_key = ("command", "v") if __import__("sys").platform == "darwin" else ("ctrl", "v")
        self.assertTrue(result.startswith("Pasted:"))
        self.assertEqual(calls[0], ("click", 4, 5))
        self.assertIn(("copy", text), calls)
        self.assertIn(("hotkey", paste_key), calls)
        self.assertNotIn(("write", text), calls)
        self.assertEqual(clip["value"], "previous note")
        self.assertEqual(calls[-1], ("copy", "previous note"))


class CoordGateTests(unittest.TestCase):
    def test_a_drag_needs_both_corners(self):
        from agents.computer_use.loop import has_coords

        self.assertTrue(has_coords({"x": 1, "y": 2}, "x", "y"))
        self.assertFalse(has_coords({"x": 1}, "x", "y"))
        self.assertFalse(has_coords({"x": 1, "y": 2, "x2": 3}, "x", "y", "x2", "y2"))
        self.assertTrue(has_coords({"x": 1, "y": 2, "x2": 3, "y2": 4}, "x", "y", "x2", "y2"))


class WorkingMemoryTests(unittest.TestCase):
    def test_notes_stay_short(self):
        from agents.computer_use.memory import WorkingMemory

        mem = WorkingMemory()
        for i in range(20):
            mem.add_note(f"note-{i}-" + ("x" * 400))
        self.assertEqual(len(mem.notes), 12)
        self.assertTrue(mem.notes[0].startswith("note-8-"))
        self.assertTrue(mem.notes[-1].startswith("note-19-"))
        self.assertLessEqual(len(mem.notes[-1]), 200)
        block = mem.prompt_block()
        self.assertIn("note-19-", block)
        self.assertNotIn("note-8-", block)
        mem.add_note("   ")
        self.assertEqual(len(mem.notes), 12)

    def test_timeline_preview_is_downscaled(self):
        import base64
        import io

        from agents.computer_use.perception import HAS_PIL, decode_png, ui_preview_b64

        if not HAS_PIL:
            self.skipTest("PIL is not installed")
        from PIL import Image

        image = Image.new("RGB", (2000, 1000), (10, 20, 30))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        png = buf.getvalue()
        full = base64.b64encode(png).decode("ascii")
        preview = ui_preview_b64(png)
        self.assertLess(len(preview), len(full))
        self.assertLessEqual(max(decode_png(base64.b64decode(preview)).size), 1280)
        small = Image.new("RGB", (40, 20), (1, 2, 3))
        sbuf = io.BytesIO()
        small.save(sbuf, format="PNG")
        spng = sbuf.getvalue()
        self.assertEqual(ui_preview_b64(spng), base64.b64encode(spng).decode("ascii"))

    def test_vision_and_hash_decodes_the_screenshot_once(self):
        import io
        from unittest.mock import patch

        from agents.computer_use.perception import HAS_PIL

        if not HAS_PIL:
            self.skipTest("PIL is not installed")
        from PIL import Image

        import agents.computer_use.perception as perception

        image = Image.new("RGB", (2000, 1000), (10, 20, 30))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        png = buf.getvalue()
        calls = {"n": 0}
        real = perception.decode_png

        def wrapped(data):
            calls["n"] += 1
            return real(data)

        with patch.object(perception, "decode_png", wrapped):
            vis, width, height, sx, sy, digest = perception.vision_and_hash(png)
        self.assertEqual(calls["n"], 1)
        self.assertEqual((width, height), (1280, 640))
        self.assertGreater(sx, 1.0)
        self.assertGreater(sy, 1.0)
        self.assertEqual(len(digest), 16)
        again, aw, ah, asx, asy = perception.resize_for_vision(png)
        self.assertEqual(vis, again)
        self.assertEqual((width, height, sx, sy), (aw, ah, asx, asy))
        self.assertEqual(digest, perception.pixel_hash(png))

    def test_raw_capture_is_shrunk_without_a_full_png(self):
        from unittest.mock import patch

        from agents.computer_use.perception import HAS_PIL, ScreenShot

        if not HAS_PIL:
            self.skipTest("PIL is not installed")
        from PIL import Image

        import agents.computer_use.perception as perception

        image = Image.new("RGB", (2000, 1000), (8, 9, 10))
        shot = ScreenShot(png=b"", width=2000, height=1000, image=image)
        sizes = []
        real = perception.encode_png

        def wrapped(img):
            sizes.append(img.size)
            return real(img)

        with patch.object(perception, "encode_png", wrapped):
            vis, width, height, sx, sy, digest = perception.vision_from_shot(shot)
        self.assertEqual(sizes, [(1280, 640)])
        self.assertEqual(shot.png, b"")
        self.assertEqual((width, height), (1280, 640))
        self.assertGreater(sx, 1.0)
        self.assertEqual(digest, perception._hash_image(image))
        self.assertTrue(vis.startswith(b"\x89PNG"))
        encoded = shot.b64
        self.assertTrue(encoded)
        self.assertGreater(len(shot.png), len(vis))

    def test_screen_grabber_stays_open_across_captures(self):
        import types

        import agents.computer_use.perception as perception

        class _Shot:
            rgb = bytes([1, 2, 3]) * 4
            size = (2, 2)

        class _Grabber:
            monitors = [{}, {"left": 0, "top": 0, "width": 2, "height": 2}]

            def grab(self, _mon):
                return _Shot()

            def close(self):
                return None

        opened = {"n": 0}

        def factory():
            opened["n"] += 1
            return _Grabber()

        previous = perception._GRABBER
        had_mss = perception.HAS_MSS
        old_mss = getattr(perception, "mss", None)
        perception._GRABBER = None
        perception.HAS_MSS = True
        perception.mss = types.SimpleNamespace(mss=factory)
        try:
            first = perception.capture_screen()
            second = perception.capture_screen()
            self.assertEqual(opened["n"], 1)
            self.assertEqual(first.image.size, (2, 2))
            self.assertEqual(second.image.size, (2, 2))
            self.assertIsNot(first.image, second.image)
            self.assertEqual(first.png, b"")
        finally:
            perception._close_grabber()
            perception._GRABBER = previous
            perception.HAS_MSS = had_mss
            if old_mss is None:
                if hasattr(perception, "mss"):
                    delattr(perception, "mss")
            else:
                perception.mss = old_mss

    def test_after_action_preview_decodes_once(self):
        import base64
        import io
        from unittest.mock import patch

        from agents.computer_use.perception import HAS_PIL, ScreenShot

        if not HAS_PIL:
            self.skipTest("PIL is not installed")
        from PIL import Image

        import agents.computer_use.perception as perception
        import agents.computer_use.verify as verify

        image = Image.new("RGB", (2000, 1000), (4, 5, 6))
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        png = buf.getvalue()
        shot = ScreenShot(png=png, width=2000, height=1000)
        calls = {"n": 0}
        real = perception.decode_png

        def wrapped(data):
            calls["n"] += 1
            return real(data)

        with patch.object(perception, "decode_png", wrapped), patch.object(
            verify, "capture_screen", return_value=shot
        ), patch.object(verify.time, "sleep"):
            digest, returned, preview = verify.after_action_hash(settle_sec=0.05)
        self.assertIs(returned, shot)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(len(digest), 16)
        self.assertLess(len(preview), len(shot.b64))
        seen = perception.decode_png(base64.b64decode(preview))
        self.assertLessEqual(max(seen.size), 1280)

    def test_desktop_trace_clips_a_long_thought(self):
        from agents.computer_use.loop import desktop_trace_result, desktop_trace_step

        line = desktop_trace_step(3, "T" * 2000 + "\nSECRET-TAIL", "click the button " + "D" * 500)
        self.assertIn("Step 3 —", line)
        self.assertNotIn("SECRET-TAIL", line)
        self.assertLess(len(line.split("\n", 1)[0]), 420)
        self.assertLess(len(line), 700)
        result = desktop_trace_result("R" * 1000 + "TAIL")
        self.assertNotIn("TAIL", result)
        self.assertLess(len(result), 320)
        secret = desktop_trace_step(
            4,
            "open https://user:secret@book.example/fare",
            "type https://:secret@book.example/fare",
        )
        self.assertNotIn("secret", secret)
        self.assertIn("https://book.example/fare", secret)
        cleaned = desktop_trace_result("Opened https://user:secret@book.example/fare")
        self.assertNotIn("secret", cleaned)
        self.assertIn("https://book.example/fare", cleaned)
        from agents.computer_use.loop import clean_desktop_note

        thought, desc = clean_desktop_note(
            "open https://user:secret@book.example/fare",
            "type https://:secret@book.example/fare",
        )
        self.assertNotIn("secret", thought)
        self.assertNotIn("secret", desc)
        self.assertIn("https://book.example/fare", thought)
        self.assertIn("https://book.example/fare", desc)
        from observability.guards import action_fingerprint

        fingerprint = action_fingerprint({"action": "type", "text": "https://user:secret@book.example/fare"})
        self.assertNotIn("secret", fingerprint)
        self.assertIn("book.example/fare", fingerprint)


class ModifierClickTests(unittest.TestCase):
    def test_a_modified_click_holds_the_key_and_releases_it_if_the_click_fails(self):
        from unittest.mock import patch

        import agents.computer_use.actions as actions

        calls: list[tuple] = []

        class _Mouse:
            def keyDown(self, key):
                calls.append(("down", key))

            def keyUp(self, key):
                calls.append(("up", key))

            def click(self, x, y):
                calls.append(("click", x, y))

            def doubleClick(self, x, y):
                calls.append(("double", x, y))
                raise RuntimeError("miss")

            def rightClick(self, x, y):
                calls.append(("right", x, y))

        previous = actions.pyautogui
        previous_flag = actions.HAS_PYAUTOGUI
        actions.pyautogui = _Mouse()
        actions.HAS_PYAUTOGUI = True
        try:
            with (
                patch("agents.execution_policy.assert_allowed", return_value=None),
                patch("agents.hitl.is_desktop_armed", return_value=True),
                patch("agents.hitl.needs_approval", return_value=False),
            ):
                plain = actions.execute_action({"action": "click", "x": 4, "y": 5})
                held = actions.execute_action(
                    {"action": "click", "x": 8, "y": 9, "modifiers": ["ctrl", "shift"]}
                )
                right = actions.execute_action(
                    {"action": "right_click", "x": 1, "y": 2, "modifiers": ["alt"]}
                )
                with self.assertRaises(RuntimeError):
                    actions.execute_action(
                        {"action": "double_click", "x": 3, "y": 4, "modifiers": ["ctrl"]}
                    )
        finally:
            actions.pyautogui = previous
            actions.HAS_PYAUTOGUI = previous_flag
        self.assertEqual(plain, "Clicked at (4, 5)")
        self.assertEqual(calls[0], ("click", 4, 5))
        self.assertEqual(calls[1:6], [("down", "ctrl"), ("down", "shift"), ("click", 8, 9), ("up", "shift"), ("up", "ctrl")])
        self.assertIn("ctrl+shift", held)
        self.assertEqual(calls[6:9], [("down", "alt"), ("right", 1, 2), ("up", "alt")])
        self.assertIn("Right-clicked", right)
        self.assertEqual(calls[9:12], [("down", "ctrl"), ("double", 3, 4), ("up", "ctrl")])

    def test_a_click_above_or_left_of_the_screen_is_refused(self):
        import agents.computer_use.actions as actions

        calls: list[tuple] = []

        class _Mouse:
            def click(self, x, y):
                calls.append((x, y))

        previous = actions.pyautogui
        previous_flag = actions.HAS_PYAUTOGUI
        actions.pyautogui = _Mouse()
        actions.HAS_PYAUTOGUI = True
        try:
            refused = actions.execute_action({"action": "click", "x": -5, "y": 10})
            dragged = actions.execute_action(
                {"action": "drag", "x": 4, "y": 5, "x2": 6, "y2": -1}
            )
            nonsense = actions.execute_action({"action": "click", "x": "no", "y": 10})
        finally:
            actions.pyautogui = previous
            actions.HAS_PYAUTOGUI = previous_flag
        self.assertEqual(refused, "That point is off the screen")
        self.assertEqual(dragged, "That point is off the screen")
        self.assertEqual(nonsense, "That point is not a coordinate")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
