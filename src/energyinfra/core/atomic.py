"""Crash-safe small-file persistence used by experiment manifests/reports."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def atomic_text(path: str | Path, value: str) -> None:
    """Write text and replace the destination atomically."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
    temporary.write_text(value, encoding="utf-8")
    os.replace(temporary, destination)


def atomic_json(path: str | Path, value: Any) -> None:
    """Serialize JSON and replace the destination atomically."""

    atomic_text(
        path,
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )

