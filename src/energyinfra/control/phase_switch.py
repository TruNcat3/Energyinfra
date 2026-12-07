"""Measured hardware phase-switch boundary."""

from __future__ import annotations

import time
from typing import Any


class PhaseSwitchController:
    """Apply one hardware point and return a timed, validated record.

    The controller owns only the hardware transition.  Prompts, token streams,
    SLOs, and admission decisions remain in the serving layer so control-path
    latency can be measured independently.
    """

    def __init__(self, hardware: Any):
        self.hardware = hardware

    def apply(self, point: dict[str, Any], label: str) -> dict[str, Any]:
        started_ns = time.perf_counter_ns()
        result = self.hardware.apply(point)
        finished_ns = time.perf_counter_ns()
        if not isinstance(result, dict) or result.get("ok") is False or result.get("errors"):
            raise RuntimeError(f"hardware apply failed for {label}: {result}")
        return {
            "label": label,
            "started_ns": started_ns,
            "finished_ns": finished_ns,
            "latency_ms": (finished_ns - started_ns) / 1_000_000.0,
            "result": result,
        }

