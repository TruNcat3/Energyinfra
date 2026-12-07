"""Select hardware control settings from device, OS, and kernel identity."""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path
from typing import Any, Dict

import yaml


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "platform_profiles.yaml"


def _os_release() -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value.strip().strip('"')
    except OSError:
        pass
    return values


def _matches(profile: Dict[str, Any], model: str, os_release: Dict[str, str], kernel: str) -> bool:
    for key, value in (("model_regex", model), ("kernel_regex", kernel)):
        pattern = profile.get(key, "")
        if pattern and not re.search(pattern, value):
            return False
    os_id = profile.get("os_id", "")
    if os_id and os_release.get("ID", "") != os_id:
        return False
    version_pattern = profile.get("os_version_regex", "")
    version = os_release.get("VERSION_ID", "") + " " + os_release.get("PRETTY_NAME", "")
    return not version_pattern or bool(re.search(version_pattern, version))


def load_platform_config() -> Dict[str, Any]:
    model = ""
    try:
        model = Path("/proc/device-tree/model").read_text(errors="ignore").strip("\x00\n")
    except OSError:
        pass
    os_release = _os_release()
    kernel = platform.release()
    config_path = Path(os.environ.get("ENERGYINFRA_PLATFORM_CONFIG", DEFAULT_CONFIG_PATH))
    try:
        data = yaml.safe_load(config_path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    selected = next(
        (item for item in data.get("profiles", []) if _matches(item, model, os_release, kernel)),
        {"name": "fallback", "paths": {}, "emc_setpoints_mhz": []},
    )
    return {
        "name": selected.get("name", "fallback"),
        "model": model,
        "os_id": os_release.get("ID", ""),
        "os_version": os_release.get("VERSION_ID", ""),
        "kernel": kernel,
        "config_path": str(config_path),
        "settings": selected,
    }


def load_experiment_config() -> Dict[str, Any]:
    """Return hardware experiment defaults for the selected platform profile."""
    config = load_platform_config()
    return config["settings"].get("experiments", {})
