"""S1 default checkpointed product router graph (feature-flag foundations).

Covers:

1. Flag default off (env unset → False)
2. Env opt-in / opt-out
3. Uncheckpointed product path still uses create_router_graph()
4. Flag on → get_product_router_graph compiles with checkpointer + get_state
5. ainvoke_with_config persists across reopen when flag on
6. Bare create_router_graph() stays uncheckpointed even when flag on
7. main._get_router_graph respects the flag
8. Schedule / peer surfaces call get_product_router_graph

Does **not** claim S1 Go (auto-replan execution, full JSON→SQLite migration,
leap, Actions still open). Flag default remains off (safe dual-path).
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, TypedDict
from unittest.mock import MagicMock, patch


ENV = "PROMETHEUS_GRAPH_CHECKPOINT"


class FlagResolutionTests(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop(ENV, None)
        from agents.graph_checkpoint import close_all_for_tests

        close_all_for_tests()

    def test_flag_default_off(self) -> None:
        os.environ.pop(ENV, None)
        from agents.graph_checkpoint import graph_checkpoint_enabled

        with patch(
            "config._merged_config",
            return_value={"graph_checkpoint": False},
        ):
            self.assertFalse(graph_checkpoint_enabled())

    def test_settings_opt_in_when_env_unset(self) -> None:
        os.environ.pop(ENV, None)
        from agents.graph_checkpoint import graph_checkpoint_enabled

        with patch(
            "config._merged_config",
            return_value={"graph_checkpoint": True},
        ):
            self.assertTrue(graph_checkpoint_enabled())

    def test_env_opt_in_and_out(self) -> None:
        from agents.graph_checkpoint import graph_checkpoint_enabled

        os.environ[ENV] = "1"
        self.assertTrue(graph_checkpoint_enabled())
        os.environ[ENV] = "0"
        self.assertFalse(graph_checkpoint_enabled())
        os.environ[ENV] = "true"
        self.assertTrue(graph_checkpoint_enabled())
        os.environ[ENV] = "off"
        self.assertFalse(graph_checkpoint_enabled())


class ProductGraphDualPathTests(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop(ENV, None)
        from agents.graph_checkpoint import close_all_for_tests

        close_all_for_tests()
        try:
            import main as main_mod

            main_mod._router_graph = None
        except Exception:
            pass

    def test_flag_off_uses_plain_create_router_graph(self) -> None:
        from agents.graph_checkpoint import get_product_router_graph

        os.environ[ENV] = "0"
        sentinel = MagicMock(name="plain-graph")
        with patch("agents.router.create_router_graph", return_value=sentinel) as created:
            graph = get_product_router_graph()
            self.assertIs(graph, sentinel)
            created.assert_called_once_with()

    def test_flag_on_compiles_with_checkpointer(self) -> None:
        from agents.graph_checkpoint import (
            close_all_for_tests,
            get_product_router_graph,
            invoke_config,
            product_router_is_checkpointed,
            reset_product_router_graph_for_tests,
        )

        os.environ[ENV] = "1"
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cp.sqlite"
            reset_product_router_graph_for_tests()
            try:
                graph = get_product_router_graph(db)
                self.assertTrue(product_router_is_checkpointed())
                snap = graph.get_state(invoke_config(task_id="flag-on-1"))
                self.assertEqual(snap.values, {})
                # Singleton reuse
                graph2 = get_product_router_graph(db)
                self.assertIs(graph, graph2)
            finally:
                close_all_for_tests()

    def test_bare_create_router_graph_stays_uncheckpointed_when_flag_on(self) -> None:
        from agents.router import create_router_graph

        os.environ[ENV] = "1"
        # Direct factory must ignore the product flag (dual-path safety).
        graph = create_router_graph()
        self.assertTrue(callable(getattr(graph, "ainvoke", None)))
        # Uncheckpointed graphs reject get_state without a checkpointer.
        with self.assertRaises(Exception):
            graph.get_state({"configurable": {"thread_id": "x"}})

    def test_flag_on_ainvoke_persists_across_reopen(self) -> None:
        from agents.graph_checkpoint import (
            ainvoke_with_config,
            close_all_for_tests,
            invoke_config,
            reset_product_router_graph_for_tests,
        )
        from agents.router import create_router_graph
        from langgraph.graph import END, StateGraph
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        class S(TypedDict, total=False):
            n: int
            run_id: str

        def bump(state: S) -> S:
            return {"n": int(state.get("n") or 0) + 1}

        os.environ[ENV] = "1"

        async def _run() -> int:
            with tempfile.TemporaryDirectory() as td:
                db = Path(td) / "persist.sqlite"
                reset_product_router_graph_for_tests()
                close_all_for_tests()
                cp = SqliteWalCheckpointer(db)
                try:
                    builder = StateGraph(S)
                    builder.add_node("bump", bump)
                    builder.set_entry_point("bump")
                    builder.add_edge("bump", END)
                    graph = builder.compile(checkpointer=cp)
                    result = await ainvoke_with_config(
                        graph, {"n": 0, "run_id": "persist-1"}
                    )
                    self.assertEqual(result["n"], 1)
                finally:
                    cp.close()
                close_all_for_tests()
                cp2 = SqliteWalCheckpointer(db)
                try:
                    builder = StateGraph(S)
                    builder.add_node("bump", bump)
                    builder.set_entry_point("bump")
                    builder.add_edge("bump", END)
                    graph2 = builder.compile(checkpointer=cp2)
                    snap = graph2.get_state(invoke_config(run_id="persist-1"))
                    return int(snap.values.get("n") or 0)
                finally:
                    cp2.close()

        self.assertEqual(asyncio.run(_run()), 1)
        # Product factory still available when flag on.
        with tempfile.TemporaryDirectory() as td:
            reset_product_router_graph_for_tests()
            from agents.graph_checkpoint import get_product_router_graph

            try:
                g = get_product_router_graph(Path(td) / "router.sqlite")
                snap = g.get_state(invoke_config(task_id="router-empty"))
                self.assertEqual(snap.values, {})
                # Bare factory remains independent.
                self.assertIsNotNone(create_router_graph())
            finally:
                close_all_for_tests()


class MainRouterGraphFlagTests(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop(ENV, None)
        from agents.graph_checkpoint import close_all_for_tests

        close_all_for_tests()
        try:
            import main as main_mod

            main_mod._router_graph = None
        except Exception:
            pass

    def test_get_router_graph_flag_off_caches_plain(self) -> None:
        import main as main_mod

        os.environ[ENV] = "0"
        main_mod._router_graph = None
        sentinel = MagicMock(name="main-plain")
        with patch("agents.router.create_router_graph", return_value=sentinel):
            a = main_mod._get_router_graph()
            b = main_mod._get_router_graph()
            self.assertIs(a, sentinel)
            self.assertIs(b, sentinel)

    def test_get_router_graph_flag_on_uses_product_checkpointed(self) -> None:
        import main as main_mod
        from agents.graph_checkpoint import (
            close_all_for_tests,
            invoke_config,
            reset_product_router_graph_for_tests,
        )

        os.environ[ENV] = "1"
        main_mod._router_graph = None
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "main-cp.sqlite"
            reset_product_router_graph_for_tests()
            try:
                with patch(
                    "agents.graph_checkpoint.default_db_path",
                    return_value=db,
                ), patch(
                    "runtime.graph_checkpointer.default_db_path",
                    return_value=db,
                ):
                    graph = main_mod._get_router_graph()
                    snap = graph.get_state(invoke_config(run_id="main-flag-on"))
                    self.assertEqual(snap.values, {})
            finally:
                close_all_for_tests()
                main_mod._router_graph = None


class SurfaceUsesProductGraphTests(unittest.TestCase):
    def tearDown(self) -> None:
        os.environ.pop(ENV, None)
        from agents.graph_checkpoint import close_all_for_tests

        close_all_for_tests()

    def test_schedule_fire_uses_get_product_router_graph(self) -> None:
        # Source-level / call-path: _fire_one must resolve product graph helper.
        import inspect

        from agents import orchestrator_schedule as orch

        src = inspect.getsource(orch._fire_one)
        self.assertIn("get_product_router_graph", src)
        self.assertNotIn("create_router_graph()", src)

    def test_peer_and_routine_use_get_product_router_graph(self) -> None:
        import inspect

        from custom_agents import dialogue, scheduler

        peer_src = inspect.getsource(dialogue._typed_peer_reply)
        self.assertIn("get_product_router_graph", peer_src)
        routine_src = inspect.getsource(scheduler._invoke)
        self.assertIn("get_product_router_graph", routine_src)


if __name__ == "__main__":
    unittest.main()
