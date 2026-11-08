"""Launch a saved custom agent from the command line.

    python -m custom_agents.launch --agent Analyst

The next chat turn uses that agent until you pass --clear. The server does not restart.
"""
from __future__ import annotations

import argparse

from config import data_root
from custom_agents.store import list_agents


def _pointer():
    return data_root() / "cli-agent.txt"


_LAUNCH_ID_MAX = 80


def launch_named(name: str) -> dict:
    from custom_agents.launch_lifecycle import set_launch_pin

    wanted = (name or "").strip().lower()
    for agent in list_agents():
        if wanted in {str(agent.get("id") or "").lower(), str(agent.get("name") or "").lower()}:
            _phase, agent_id = set_launch_pin(launched_agent_id(), str(agent["id"]))
            if agent_id:
                _pointer().write_text(agent_id, encoding="utf-8")
            return agent
    raise SystemExit(f"No custom agent named {name!r}")


def clear_launch() -> None:
    from custom_agents.launch_lifecycle import set_launch_pin

    set_launch_pin(launched_agent_id(), None)
    path = _pointer()
    if path.is_file():
        path.unlink()


def launched_agent_id() -> str:
    path = _pointer()
    try:
        if not path.is_file() or path.stat().st_size > _LAUNCH_ID_MAX:
            return ""
        with path.open("r", encoding="utf-8") as handle:
            text = handle.read(_LAUNCH_ID_MAX)
            if handle.read(1):
                return ""
        return text.strip()
    except OSError:
        return ""


def main() -> None:
    parser = argparse.ArgumentParser(description="Point Prometheus at a saved custom agent")
    parser.add_argument("--agent", default="")
    parser.add_argument("--clear", action="store_true")
    args = parser.parse_args()
    if args.clear:
        clear_launch()
        print("cleared")
        return
    if not args.agent:
        parser.error("pass --agent NAME or --clear")
    agent = launch_named(args.agent)
    print(f"{agent.get('name')} ({agent.get('id')})")


if __name__ == "__main__":
    main()
