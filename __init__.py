"""Hermes plugin entry point: registers the planner middleware and ``/planner``.

The import is lazy on purpose: Hermes loads this file as a package (``from .system_one_planner...``
works), while a test runner may import it as a bare module to discover the directory. Importing
nothing at module level keeps both loaders happy.
"""

from __future__ import annotations

from typing import Any


def register(ctx: Any) -> None:
    from .system_one_planner.plugin import register as _register

    _register(ctx)


__all__ = ["register"]
