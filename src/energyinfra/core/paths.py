"""Repository path and configuration loading conventions.

Paths in experiment manifests are repository-relative unless explicitly
absolute.  ``load_config`` supports the existing one-level ``base_config``
inheritance convention and intentionally preserves its shallow-merge
semantics so old experiment identities do not change during migration.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[3]


def resolve(value: str | Path, *, root: Path = PROJECT_ROOT) -> Path:
    """Resolve a repository-relative or absolute path."""

    path = Path(value).expanduser()
    return path if path.is_absolute() else root / path


def load_json(path: str | Path, *, root: Path = PROJECT_ROOT) -> Any:
    """Load JSON using the repository path convention."""

    resolved = resolve(path, root=root)
    return json.loads(resolved.read_text(encoding="utf-8"))


def load_config(path: str | Path, *, root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Load a JSON config and its optional ``base_config``.

    The historical runners merge the inherited document with a shallow
    ``dict.update``.  Retaining that behavior is important while configs are
    being migrated; a future schema version can opt into deep merges without
    silently changing existing experiment protocols.
    """

    raw = dict(load_json(path, root=root))
    base_path = raw.pop("base_config", None)
    if base_path is None:
        return raw
    inherited = load_config(resolve(base_path, root=root), root=root)
    inherited.update(raw)
    return inherited

