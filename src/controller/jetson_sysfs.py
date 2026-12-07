#!/usr/bin/env python3
"""Discover Jetson frequency and thermal interfaces at runtime.

Jetson Orin and Jetson AGX Thor expose different devfreq and EMC paths.
This module keeps platform-specific path discovery in one place so the
controllers can support both generations without hard-coded assumptions.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

from src.controller.platform_config import load_platform_config


DEFAULT_EMC_MAX_HZ = 4_266_000_000
THOR_EMC_SETPOINTS_HZ = [
    665_600_000,
    2_750_000_000,
    3_200_000_000,
    4_266_000_000,
]


def _env_path(name: str) -> Optional[Path]:
    value = os.environ.get(name)
    return Path(value) if value else None


def _first_existing(paths: Iterable[Optional[Path]]) -> Optional[Path]:
    for path in paths:
        if path is None:
            continue
        try:
            if path.exists():
                return path
        except OSError:
            continue
    return None


@dataclass
class JetsonPaths:
    """Runtime-discovered sysfs/debugfs paths for the current Jetson."""

    gpu_devfreq: Optional[Path]
    cpu_policies: List[Path]
    emc_rate: Optional[Path]
    emc_min: Optional[Path]
    emc_max: Optional[Path]
    emc_cap: Optional[Path]
    thermal_zones: List[Path]
    platform_config: dict

    @classmethod
    def discover(cls) -> "JetsonPaths":
        platform_config = load_platform_config()
        configured_paths = platform_config["settings"].get("paths", {})
        gpu_candidates = [
            _env_path("ENERGYINFRA_GPU_DEVFREQ"),
            *[Path(path) for path in configured_paths.get("gpu_devfreq", [])],
            Path("/sys/class/devfreq/gpu-gpc-0"),
            Path("/sys/class/devfreq/17000000.gpu"),
        ]
        gpu_path = _first_existing(path for path in gpu_candidates if path is not None)

        if gpu_path is None:
            devfreq_root = Path("/sys/class/devfreq")
            candidates = []
            if devfreq_root.exists():
                candidates = sorted(devfreq_root.glob("*"))
            preferred = [
                path for path in candidates
                if "gpu" in path.name.lower()
                and "nvd" not in path.name.lower()
                and (path / "cur_freq").exists()
                and (path / "max_freq").exists()
            ]
            gpu_path = preferred[0] if preferred else None

        cpu_root = Path("/sys/devices/system/cpu/cpufreq")
        cpu_policies = sorted(cpu_root.glob("policy[0-9]*")) if cpu_root.exists() else []
        if not cpu_policies:
            legacy_cpu = Path("/sys/devices/system/cpu/cpu0/cpufreq")
            if legacy_cpu.exists():
                cpu_policies = [legacy_cpu]

        emc_rate = _first_existing([
            _env_path("ENERGYINFRA_EMC_RATE"),
            *[Path(path) for path in configured_paths.get("emc_rate", [])],
            Path("/sys/kernel/debug/clk/emc/clk_rate"),
            Path("/sys/kernel/debug/bpmp/debug/emc_rate"),
        ])
        emc_min = _first_existing([
            _env_path("ENERGYINFRA_EMC_MIN"),
            *[Path(path) for path in configured_paths.get("emc_min", [])],
            Path("/sys/class/devfreq/bwmgr/min_freq"),
            Path("/sys/kernel/debug/emc/min_rate"),
        ])
        emc_max = _first_existing([
            _env_path("ENERGYINFRA_EMC_MAX"),
            *[Path(path) for path in configured_paths.get("emc_max", [])],
            Path("/sys/class/devfreq/bwmgr/max_freq"),
            Path("/sys/kernel/debug/emc/max_rate"),
        ])
        emc_cap = _first_existing([
            _env_path("ENERGYINFRA_EMC_CAP"),
            *[Path(path) for path in configured_paths.get("emc_cap", [])],
            Path("/sys/kernel/nvpmodel_clk_cap/emc"),
        ])

        thermal_root = Path("/sys/class/thermal")
        thermal_zones = []
        if thermal_root.exists():
            thermal_zones = sorted(
                path for path in thermal_root.glob("thermal_zone*")
                if (path / "temp").exists()
            )

        return cls(
            gpu_devfreq=gpu_path,
            cpu_policies=cpu_policies,
            emc_rate=emc_rate,
            emc_min=emc_min,
            emc_max=emc_max,
            emc_cap=emc_cap,
            thermal_zones=thermal_zones,
            platform_config=platform_config,
        )

    @staticmethod
    def read_text(path: Optional[Path]) -> Optional[str]:
        if path is None:
            return None
        try:
            return path.read_text().strip()
        except (OSError, ValueError):
            return None

    @classmethod
    def read_int(cls, path: Optional[Path]) -> Optional[int]:
        value = cls.read_text(path)
        if value is None:
            return None
        try:
            return int(value.split()[0])
        except (IndexError, ValueError):
            return None

    @classmethod
    def _available_values(cls, path: Optional[Path]) -> List[int]:
        value = cls.read_text(path)
        if not value:
            return []
        result = []
        for item in value.split():
            try:
                result.append(int(item))
            except ValueError:
                continue
        return result

    @classmethod
    def _available_values_as_text(cls, path: Optional[Path]) -> List[str]:
        value = cls.read_text(path)
        return value.split() if value else []

    def gpu_available_hz(self) -> List[int]:
        if self.gpu_devfreq is None:
            return []
        values = self._available_values(self.gpu_devfreq / "available_frequencies")
        if values:
            return values
        values = [
            value for value in (
                self.read_int(self.gpu_devfreq / "min_freq"),
                self.read_int(self.gpu_devfreq / "max_freq"),
            )
            if value is not None
        ]
        return sorted(set(values))

    def cpu_available_hz(self) -> List[int]:
        if not self.cpu_policies:
            return []
        values = self._available_values(
            self.cpu_policies[0] / "scaling_available_frequencies"
        )
        if values:
            return values
        values = [
            value for value in (
                self.read_int(self.cpu_policies[0] / "scaling_min_freq"),
                self.read_int(self.cpu_policies[0] / "scaling_max_freq"),
            )
            if value is not None
        ]
        return sorted(set(values))

    @staticmethod
    def resolve_hz(requested_mhz: int, available_hz: List[int], unit_hz: int) -> int:
        requested_hz = int(requested_mhz * unit_hz)
        if not available_hz:
            return requested_hz
        lower = [value for value in available_hz if value <= requested_hz]
        return max(lower) if lower else min(available_hz)

    def resolve_gpu_hz(self, requested_mhz: int) -> int:
        return self.resolve_hz(requested_mhz, self.gpu_available_hz(), 1_000_000)

    def resolve_cpu_hz(self, requested_mhz: int) -> int:
        return self.resolve_hz(requested_mhz, self.cpu_available_hz(), 1_000)

    def gpu_current_mhz(self) -> Optional[int]:
        if self.gpu_devfreq is None:
            return None
        value = self.read_int(self.gpu_devfreq / "cur_freq")
        return value // 1_000_000 if value is not None else None

    def cpu_current_mhz(self) -> Optional[int]:
        if not self.cpu_policies:
            return None
        value = self.read_int(self.cpu_policies[0] / "scaling_cur_freq")
        return value // 1_000 if value is not None else None

    def emc_current_mhz(self) -> Optional[int]:
        value = self.read_int(self.emc_rate)
        return value // 1_000_000 if value is not None else None

    def emc_cap_mhz(self) -> Optional[int]:
        value = self.read_int(self.emc_max)
        if value is None:
            value = self.read_int(self.emc_cap)
        return value // 1_000_000 if value is not None else None

    def emc_available_hz(self) -> List[int]:
        """Return valid EMC setpoints for the current platform."""
        configured = self.platform_config["settings"].get("emc_setpoints_mhz", [])
        if configured:
            return [int(value) * 1_000_000 for value in configured]
        if self.is_thor:
            return list(THOR_EMC_SETPOINTS_HZ)
        values = [
            value for value in (
                self.read_int(self.emc_min),
                self.read_int(self.emc_max),
            )
            if value is not None
        ]
        return sorted(set(values))

    def resolve_emc_hz(self, requested_mhz: int) -> int:
        """Resolve an EMC request to a valid setpoint at or below the request."""
        requested_hz = int(requested_mhz * 1_000_000)
        available = self.emc_available_hz()
        if not available:
            return requested_hz
        lower = [value for value in available if value <= requested_hz]
        return max(lower) if lower else min(available)

    @property
    def platform_model(self) -> str:
        return self.read_text(Path("/proc/device-tree/model")) or ""

    @property
    def is_thor(self) -> bool:
        return "thor" in self.platform_model.lower()

    def gpu_governors(self) -> List[str]:
        if self.gpu_devfreq is None:
            return []
        return self._available_values_as_text(
            self.gpu_devfreq / "available_governors"
        )

    def cpu_governors(self) -> List[str]:
        if not self.cpu_policies:
            return []
        return self._available_values_as_text(
            self.cpu_policies[0] / "scaling_available_governors"
        )

    def gpu_governor_for_lock(self) -> Optional[str]:
        available = self.gpu_governors()
        # Thor's userspace governor can fall back to the minimum clock under
        # CUDA load.  Performance plus min_freq=max_freq is the reliable
        # exact-lock combination on this platform.
        preferred = self.platform_config["settings"].get(
            "lock_gpu_governors", ["performance", "userspace"]
        )
        for name in preferred:
            if name in available:
                return name
        return available[0] if available else None

    def gpu_governor_for_dynamic(self) -> Optional[str]:
        available = self.gpu_governors()
        preferred = self.platform_config["settings"].get(
            "dynamic_gpu_governors", ["nvhost_podgov", "simple_ondemand", "schedutil", "ondemand"]
        )
        for name in preferred:
            if name in available:
                return name
        return available[0] if available else None

    def cpu_governor_for_lock(self) -> Optional[str]:
        available = self.cpu_governors()
        for name in self.platform_config["settings"].get(
            "lock_cpu_governors", ["userspace", "performance"]
        ):
            if name in available:
                return name
        return available[0] if available else None

    def cpu_governor_for_dynamic(self) -> Optional[str]:
        available = self.cpu_governors()
        for name in ("schedutil", "ondemand", "simple_ondemand", "performance"):
            if name in available:
                return name
        return available[0] if available else None

    def temperature_c(self) -> Optional[float]:
        preferred = []
        for zone in self.thermal_zones:
            zone_type = (self.read_text(zone / "type") or "").lower()
            if any(key in zone_type for key in ("tj", "cpu", "soc")):
                preferred.append(zone)
        candidates = preferred or self.thermal_zones
        values = []
        for zone in candidates:
            raw = self.read_int(zone / "temp")
            if raw is not None:
                values.append(raw / 1000.0)
        return max(values) if values else None

    def describe(self) -> dict:
        return {
            "platform_profile": self.platform_config["name"],
            "platform_model": self.platform_config["model"],
            "os_id": self.platform_config["os_id"],
            "os_version": self.platform_config["os_version"],
            "kernel": self.platform_config["kernel"],
            "platform_config": self.platform_config["config_path"],
            "gpu_devfreq": str(self.gpu_devfreq) if self.gpu_devfreq else None,
            "cpu_policies": [str(path) for path in self.cpu_policies],
            "emc_rate": str(self.emc_rate) if self.emc_rate else None,
            "emc_min": str(self.emc_min) if self.emc_min else None,
            "emc_max": str(self.emc_max) if self.emc_max else None,
            "emc_cap": str(self.emc_cap) if self.emc_cap else None,
            "thermal_zones": [str(path) for path in self.thermal_zones],
        }

    @property
    def has_exact_emc_control(self) -> bool:
        return self.emc_min is not None and self.emc_max is not None

    @property
    def emc_default_max_hz(self) -> int:
        return DEFAULT_EMC_MAX_HZ
