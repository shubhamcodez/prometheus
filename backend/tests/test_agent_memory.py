"""Each custom agent keeps an open list of what it remembers to do."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class StandingMemoryTests(unittest.TestCase):
    def test_turn_adds_and_then_closes_an_item(self):
        from custom_agents.memory_log import update_standing_memory
        from custom_agents.store import get_agent

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("custom_agents.store.data_root", return_value=root),
                patch("custom_agents.store.agents_root", return_value=root / "custom_agents"),
                patch("memory.chat_log.create_new_chat", return_value="chat-1"),
                patch("memory.chat_log.rename_chat"),
            ):
                from custom_agents.store import create_agent

                agent = create_agent(name="Inbox", brief="Watch mail")
                update_standing_memory(
                    agent["id"],
                    "Remember to check the inbox every morning",
                    "I'll check the inbox every morning before you sit down.",
                )
                saved = get_agent(agent["id"])
                self.assertIn("check the inbox every morning", saved["memory"])
                self.assertIn("Open:", saved["memory"])
                update_standing_memory(agent["id"], "The morning inbox check is done")
                saved = get_agent(agent["id"])
                self.assertIn("Done:", saved["memory"])
                self.assertNotIn("- check the inbox every morning", saved["memory"].split("Done:")[0])


if __name__ == "__main__":
    unittest.main()
