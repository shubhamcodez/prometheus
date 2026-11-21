"""S1 LangGraph SQLite WAL checkpointer foundations.

Covers:

1. WAL + schema_version
2. put → get_tuple round-trip
3. Close / reopen durability
4. put_writes pending survive reopen
5. delete_thread clears rows
6. Mini StateGraph invoke + get_state across reopen
7. Router compiles with checkpointer; default stays uncheckpointed
8. thread_id / invoke_config helpers

Does **not** claim S1 Go (default checkpointed product graph, auto-replan
execution, leap, Actions still open). Product ainvoke wiring is covered by
``tests.test_s1_ainvoke_wiring``.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import TypedDict


class GraphCheckpointerStoreTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.graph_checkpointer import close_all_for_tests

        close_all_for_tests()

    def test_wal_mode_and_schema(self) -> None:
        from runtime.graph_checkpointer import SCHEMA_VERSION, SqliteWalCheckpointer

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "graph-checkpoints.sqlite"
            cp = SqliteWalCheckpointer(db)
            try:
                self.assertEqual(cp.journal_mode(), "wal")
                self.assertEqual(cp.schema_version(), SCHEMA_VERSION)
            finally:
                cp.close()

    def test_put_get_roundtrip(self) -> None:
        from langgraph.checkpoint.base import empty_checkpoint
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        with tempfile.TemporaryDirectory() as td:
            cp = SqliteWalCheckpointer(Path(td) / "cp.sqlite")
            try:
                cfg = {"configurable": {"thread_id": "t1", "checkpoint_ns": ""}}
                checkpoint = empty_checkpoint()
                checkpoint["channel_values"] = {"n": 3}
                checkpoint["channel_versions"] = {"n": "0001"}
                saved = cp.put(cfg, checkpoint, {"source": "input", "step": 0, "writes": {}}, {"n": "0001"})
                self.assertEqual(saved["configurable"]["checkpoint_id"], checkpoint["id"])
                got = cp.get_tuple({"configurable": {"thread_id": "t1"}})
                self.assertIsNotNone(got)
                assert got is not None
                self.assertEqual(got.checkpoint["channel_values"]["n"], 3)
                self.assertEqual(got.config["configurable"]["checkpoint_id"], checkpoint["id"])
            finally:
                cp.close()

    def test_reopen_durability(self) -> None:
        from langgraph.checkpoint.base import empty_checkpoint
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cp.sqlite"
            cp = SqliteWalCheckpointer(db)
            try:
                cfg = {"configurable": {"thread_id": "persist", "checkpoint_ns": ""}}
                checkpoint = empty_checkpoint()
                checkpoint["channel_values"] = {"note": "survive"}
                cp.put(cfg, checkpoint, {"source": "loop", "step": 1, "writes": {}}, {})
            finally:
                cp.close()

            cp2 = SqliteWalCheckpointer(db)
            try:
                got = cp2.get_tuple({"configurable": {"thread_id": "persist"}})
                self.assertIsNotNone(got)
                assert got is not None
                self.assertEqual(got.checkpoint["channel_values"]["note"], "survive")
            finally:
                cp2.close()

    def test_put_writes_survive_reopen(self) -> None:
        from langgraph.checkpoint.base import empty_checkpoint
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cp.sqlite"
            cp = SqliteWalCheckpointer(db)
            try:
                cfg = {"configurable": {"thread_id": "w1", "checkpoint_ns": ""}}
                checkpoint = empty_checkpoint()
                saved = cp.put(cfg, checkpoint, {"source": "input", "step": 0, "writes": {}}, {})
                write_cfg = {
                    "configurable": {
                        "thread_id": "w1",
                        "checkpoint_ns": "",
                        "checkpoint_id": saved["configurable"]["checkpoint_id"],
                    }
                }
                cp.put_writes(write_cfg, [("channel_a", {"x": 1})], task_id="task-1")
            finally:
                cp.close()

            cp2 = SqliteWalCheckpointer(db)
            try:
                got = cp2.get_tuple({"configurable": {"thread_id": "w1"}})
                self.assertIsNotNone(got)
                assert got is not None
                self.assertEqual(len(got.pending_writes), 1)
                self.assertEqual(got.pending_writes[0][0], "task-1")
                self.assertEqual(got.pending_writes[0][1], "channel_a")
                self.assertEqual(got.pending_writes[0][2], {"x": 1})
            finally:
                cp2.close()

    def test_delete_thread(self) -> None:
        from langgraph.checkpoint.base import empty_checkpoint
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        with tempfile.TemporaryDirectory() as td:
            cp = SqliteWalCheckpointer(Path(td) / "cp.sqlite")
            try:
                cfg = {"configurable": {"thread_id": "gone", "checkpoint_ns": ""}}
                checkpoint = empty_checkpoint()
                cp.put(cfg, checkpoint, {"source": "input", "step": 0, "writes": {}}, {})
                self.assertIsNotNone(cp.get_tuple(cfg))
                cp.delete_thread("gone")
                self.assertIsNone(cp.get_tuple(cfg))
            finally:
                cp.close()


class MiniGraphResumeTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.graph_checkpointer import close_all_for_tests

        close_all_for_tests()

    def test_stategraph_resume_across_reopen(self) -> None:
        from langgraph.graph import END, StateGraph
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        class S(TypedDict, total=False):
            n: int
            note: str

        def bump(state: S) -> S:
            return {"n": int(state.get("n") or 0) + 1, "note": "ok"}

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cp.sqlite"
            cp = SqliteWalCheckpointer(db)
            try:
                builder = StateGraph(S)
                builder.add_node("bump", bump)
                builder.set_entry_point("bump")
                builder.add_edge("bump", END)
                graph = builder.compile(checkpointer=cp)
                cfg = {"configurable": {"thread_id": "mini-1"}}
                result = graph.invoke({"n": 0}, cfg)
                self.assertEqual(result["n"], 1)
                snap = graph.get_state(cfg)
                self.assertEqual(snap.values.get("n"), 1)
            finally:
                cp.close()

            cp2 = SqliteWalCheckpointer(db)
            try:
                builder = StateGraph(S)
                builder.add_node("bump", bump)
                builder.set_entry_point("bump")
                builder.add_edge("bump", END)
                graph2 = builder.compile(checkpointer=cp2)
                cfg = {"configurable": {"thread_id": "mini-1"}}
                snap2 = graph2.get_state(cfg)
                self.assertEqual(snap2.values.get("n"), 1)
                self.assertEqual(snap2.values.get("note"), "ok")
                # Continue the same thread: bump again from prior channel state.
                result2 = graph2.invoke({"n": snap2.values["n"]}, cfg)
                self.assertEqual(result2["n"], 2)
            finally:
                cp2.close()


class RouterCheckpointerWireTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.graph_checkpointer import close_all_for_tests

        close_all_for_tests()

    def test_default_router_uncheckpointed(self) -> None:
        from agents.router import create_router_graph

        graph = create_router_graph()
        # Uncheckpointed compile has no checkpointer attribute requirement;
        # invoke without thread_id must still be accepted by the API surface.
        self.assertTrue(callable(getattr(graph, "ainvoke", None)))
        self.assertTrue(callable(getattr(graph, "invoke", None)))

    def test_router_compiles_with_sqlite_checkpointer(self) -> None:
        from agents.router import create_router_graph
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        with tempfile.TemporaryDirectory() as td:
            cp = SqliteWalCheckpointer(Path(td) / "cp.sqlite")
            try:
                graph = create_router_graph(checkpointer=cp)
                cfg = {"configurable": {"thread_id": "router-1"}}
                # Empty state before first run.
                snap = graph.get_state(cfg)
                self.assertEqual(snap.values, {})
            finally:
                cp.close()

    def test_checkpointed_router_factory_and_helpers(self) -> None:
        from agents.graph_checkpoint import (
            create_checkpointed_router_graph,
            invoke_config,
            invoke_config_from_state,
            thread_id_for,
        )

        self.assertEqual(thread_id_for(task_id="tsk_1"), "tsk_1")
        self.assertEqual(thread_id_for(run_id="run_9", chat_id="c"), "run_9")
        cfg = invoke_config(task_id="tsk_abc")
        self.assertEqual(cfg["configurable"]["thread_id"], "tsk_abc")
        cfg2 = invoke_config_from_state({"task_id": "tsk_x", "run_id": "r"})
        self.assertEqual(cfg2["configurable"]["thread_id"], "tsk_x")
        with self.assertRaises(ValueError):
            thread_id_for()

        with tempfile.TemporaryDirectory() as td:
            try:
                graph = create_checkpointed_router_graph(Path(td) / "cp.sqlite")
                snap = graph.get_state(invoke_config(task_id="tsk_factory"))
                self.assertEqual(snap.values, {})
            finally:
                from runtime.graph_checkpointer import close_all_for_tests

                close_all_for_tests()


class AsyncInvokeCheckpointerTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.graph_checkpointer import close_all_for_tests

        close_all_for_tests()

    def test_ainvoke_persists_with_thread_id(self) -> None:
        import asyncio

        from langgraph.graph import END, StateGraph
        from runtime.graph_checkpointer import SqliteWalCheckpointer

        class S(TypedDict, total=False):
            n: int

        def bump(state: S) -> S:
            return {"n": int(state.get("n") or 0) + 5}

        async def _run() -> int:
            with tempfile.TemporaryDirectory() as td:
                db = Path(td) / "cp.sqlite"
                cp = SqliteWalCheckpointer(db)
                try:
                    builder = StateGraph(S)
                    builder.add_node("bump", bump)
                    builder.set_entry_point("bump")
                    builder.add_edge("bump", END)
                    graph = builder.compile(checkpointer=cp)
                    cfg = {"configurable": {"thread_id": "async-1"}}
                    result = await graph.ainvoke({"n": 1}, cfg)
                    self.assertEqual(result["n"], 6)
                finally:
                    cp.close()
                cp2 = SqliteWalCheckpointer(db)
                try:
                    builder = StateGraph(S)
                    builder.add_node("bump", bump)
                    builder.set_entry_point("bump")
                    builder.add_edge("bump", END)
                    graph2 = builder.compile(checkpointer=cp2)
                    snap = graph2.get_state({"configurable": {"thread_id": "async-1"}})
                    return int(snap.values.get("n") or 0)
                finally:
                    cp2.close()

        self.assertEqual(asyncio.run(_run()), 6)


class OpenStoreReuseTests(unittest.TestCase):
    def tearDown(self) -> None:
        from runtime.graph_checkpointer import close_all_for_tests

        close_all_for_tests()

    def test_open_checkpointer_reuses_handle(self) -> None:
        import time

        from runtime.graph_checkpointer import close_all_for_tests, open_checkpointer

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "shared.sqlite"
            a = open_checkpointer(db)
            b = open_checkpointer(db)
            self.assertIs(a, b)
            close_all_for_tests()
            # Windows WAL can keep the file locked briefly after close.
            c = None
            last_err: BaseException | None = None
            for _ in range(40):
                try:
                    c = open_checkpointer(db, reuse=False)
                    break
                except PermissionError as exc:
                    last_err = exc
                    time.sleep(0.05)
            self.assertIsNotNone(c, last_err)
            self.assertIsNot(c, a)
            c.close()


if __name__ == "__main__":
    unittest.main()
