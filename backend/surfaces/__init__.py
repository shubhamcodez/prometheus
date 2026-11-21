"""Callable-surface attestation for Gate G0 (owner / policy / test linkage)."""
from __future__ import annotations

from surfaces.registry import (
    UNKNOWN,
    coverage_report,
    list_surfaces,
    load_inventory_yaml,
    validate_registry,
)

__all__ = [
    "UNKNOWN",
    "coverage_report",
    "diff_introspection",
    "list_surfaces",
    "load_inventory_yaml",
    "validate_introspection",
    "validate_registry",
]


def __getattr__(name: str):
    # Lazy: clean-clone fixtures may ship registry/attestation without introspection.
    if name in ("diff_introspection", "validate_introspection"):
        from surfaces.introspection import diff_introspection, validate_introspection

        return {
            "diff_introspection": diff_introspection,
            "validate_introspection": validate_introspection,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
