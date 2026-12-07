"""Shared EnergyInfra building blocks.

The repository keeps experiment entry points under ``scripts/active`` for
backward compatibility.  New code should depend on this package for shared
path, persistence, locking, control, and metric primitives.
"""

__all__ = ["core", "control", "metrics"]

