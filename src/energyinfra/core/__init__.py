"""Small, dependency-light primitives shared by experiment runners."""

from .atomic import atomic_json, atomic_text
from .paths import PROJECT_ROOT, load_config, load_json, resolve

__all__ = [
    "PROJECT_ROOT",
    "atomic_json",
    "atomic_text",
    "load_config",
    "load_json",
    "resolve",
]

