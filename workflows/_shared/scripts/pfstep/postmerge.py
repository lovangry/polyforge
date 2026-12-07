"""Revert-dance scaffold (r1#1, polyforge#50): the post-merge module's
zero-value stand-in — every signature the merge run and its tests import,
no behavior behind any of them. The red falls on the assertions, never
on an import error (312f2e15's tree failed on the import instead)."""

from typing import Any, Dict


def read(capsule: str) -> Dict[str, Dict[str, Any]]:
    """Scaffold: no record has ever been written."""
    return {}


def mark_pending(capsule: str, name: str, merge_commit: str, base: str, head: str,
                 revert_kind: str, source: str) -> None:
    """Scaffold: the landing's pending entry is not written."""


def run(capsule: str, d: Any, inv: Any, ctx: Any, engine: str) -> str:
    """Scaffold: no verification, no state change, no outcome."""
    return ""
