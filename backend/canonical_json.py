"""Stable JSON for text that is sent back to a model.

The same observation has to be the same bytes or a prefix cache misses
(Manus KV-cache hygiene). Sorted keys and compact separators also spend
fewer tokens than indented JSON. Files on disk and wire protocols keep
their own dumps.
"""
from __future__ import annotations

import json
from typing import Any


def canonical_json(obj: Any) -> str:
    try:
        return json.dumps(
            obj,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    except (TypeError, ValueError):
        try:
            return json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":"))
        except (TypeError, ValueError):
            return str(obj)
