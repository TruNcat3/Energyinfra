"""Explicit file-lock helpers for campaign and hardware ownership."""

from __future__ import annotations

import fcntl
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Iterator


DEFAULT_HARDWARE_LOCK = Path("/run/energyinfra-v2-hardware.lock")


@contextmanager
def exclusive_flock(
    path: str | Path,
    *,
    non_blocking: bool = True,
    create_parent: bool = False,
) -> Iterator[IO[str]]:
    """Hold an exclusive advisory lock for the context lifetime."""

    lock_path = Path(path)
    if create_parent:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as handle:
        flags = fcntl.LOCK_EX
        if non_blocking:
            flags |= fcntl.LOCK_NB
        fcntl.flock(handle, flags)
        try:
            yield handle
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def campaign_hardware_locks(
    run_dir: str | Path,
    *,
    hardware_lock: str | Path = DEFAULT_HARDWARE_LOCK,
    non_blocking: bool = True,
) -> Iterator[tuple[IO[str], IO[str]]]:
    """Acquire a run-local campaign lock and the global hardware lock."""

    directory = Path(run_dir)
    directory.mkdir(parents=True, exist_ok=True)
    with exclusive_flock(directory / "campaign.lock", non_blocking=non_blocking) as campaign:
        with exclusive_flock(hardware_lock, non_blocking=non_blocking) as hardware:
            yield campaign, hardware

