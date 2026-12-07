#!/usr/bin/env python3
"""Thor/Orin frequency controller with lock, cap, and dynamic modes."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Dict, Optional

from src.controller.jetson_sysfs import JetsonPaths

logger = logging.getLogger(__name__)

MIN_GPU_MHZ = 306
MIN_EMC_MHZ = 665
MIN_CPU_MHZ = 972
MAX_GPU_MHZ = 1575
MAX_EMC_MHZ = 4266
MAX_CPU_MHZ = 2601


class CapController:
    """Frequency controller that works with runtime-discovered Jetson paths."""

    def __init__(self, paths: Optional[JetsonPaths] = None):
        self.paths = paths or JetsonPaths.discover()
        self._mode = "dynamic"
        self._last_lock: Dict = {}
        self._last_cap: Dict = {}

    def lock_config(self, gpu_mhz: int, emc_mhz: int, cpu_mhz: int) -> Dict:
        """Force exact frequencies where the kernel interface supports it."""
        t0 = time.monotonic()
        errors = []
        values = {}
        for name, func, value in (
            ("gpu", self._lock_gpu, gpu_mhz),
            ("emc", self._lock_emc, emc_mhz),
            ("cpu", self._lock_cpu, cpu_mhz),
        ):
            try:
                values[name] = func(value)
            except (OSError, NotImplementedError, ValueError) as exc:
                errors.append(f"{name}: {exc}")
                values[name] = None

        self._mode = "lock"
        time.sleep(0.05)
        observed = self.read_actual_state()
        observed_values = {
            "gpu": observed.get("actual_gpu_mhz"),
            "emc": observed.get("actual_emc_mhz"),
            "cpu": observed.get("actual_cpu_mhz"),
        }
        expected_values = {
            "gpu": self.paths.resolve_gpu_hz(gpu_mhz) // 1_000_000,
            "emc": self.paths.resolve_emc_hz(emc_mhz) // 1_000_000,
            "cpu": self.paths.resolve_cpu_hz(cpu_mhz) // 1_000,
        }
        configured_values = self._read_configured_lock_values()
        for name in ("gpu", "emc", "cpu"):
            if values[name] is None:
                continue
            actual = observed_values[name]
            expected = expected_values[name]
            values[name] = actual
            configured = configured_values.get(name)
            if configured != expected:
                errors.append(
                    f"{name}: requested {expected} MHz, configured {configured} MHz"
                )

        latency_ms = (time.monotonic() - t0) * 1000
        state = {
            "control_mode": "lock",
            "target_gpu_mhz": gpu_mhz,
            "target_emc_mhz": emc_mhz,
            "target_cpu_mhz": cpu_mhz,
            "actual_gpu_mhz": values["gpu"],
            "actual_emc_mhz": values["emc"],
            "actual_cpu_mhz": values["cpu"],
            "configured_gpu_mhz": configured_values.get("gpu"),
            "configured_emc_mhz": configured_values.get("emc"),
            "configured_cpu_mhz": configured_values.get("cpu"),
            "apply_latency_ms": round(latency_ms, 1),
            "governor_gpu": self._read_gpu_governor(),
            "governor_cpu": self._read_cpu_governor(),
            "paths": self.paths.describe(),
            "ok": not errors,
        }
        if errors:
            state["errors"] = errors
            logger.warning("LOCK was not fully applied: %s", "; ".join(errors))
        else:
            logger.info(
                "LOCK: configured GPU=%s EMC=%s CPU=%s; "
                "idle GPU=%s EMC=%s CPU=%s (%.0fms)",
                configured_values.get("gpu"),
                configured_values.get("emc"),
                configured_values.get("cpu"),
                values["gpu"],
                values["emc"],
                values["cpu"],
                latency_ms,
            )
        self._last_lock = state
        return state

    def _read_configured_lock_values(self) -> Dict[str, Optional[int]]:
        """Read min/max lock boundaries, independent of instantaneous clocks."""
        configured: Dict[str, Optional[int]] = {
            "gpu": None,
            "emc": None,
            "cpu": None,
        }

        if self.paths.gpu_devfreq is not None:
            minimum = JetsonPaths.read_int(self.paths.gpu_devfreq / "min_freq")
            maximum = JetsonPaths.read_int(self.paths.gpu_devfreq / "max_freq")
            if minimum is not None and maximum is not None and minimum == maximum:
                configured["gpu"] = minimum // 1_000_000

        if self.paths.emc_min is not None and self.paths.emc_max is not None:
            minimum = JetsonPaths.read_int(self.paths.emc_min)
            maximum = JetsonPaths.read_int(self.paths.emc_max)
            if (
                self.paths.emc_cap is None
                and minimum is not None
                and maximum is not None
                and minimum == maximum
            ):
                configured["emc"] = minimum // 1_000_000
        if self.paths.emc_cap is not None:
            cap = JetsonPaths.read_int(self.paths.emc_cap)
            if cap is not None:
                configured["emc"] = cap // 1_000_000

        if self.paths.cpu_policies:
            minimum = JetsonPaths.read_int(
                self.paths.cpu_policies[0] / "scaling_min_freq"
            )
            maximum = JetsonPaths.read_int(
                self.paths.cpu_policies[0] / "scaling_max_freq"
            )
            if minimum is not None and maximum is not None and minimum == maximum:
                configured["cpu"] = minimum // 1_000

        return configured

    def set_cap(
        self,
        gpu_cap_mhz: int,
        emc_cap_mhz: int,
        cpu_cap_mhz: int,
        gpu_min_mhz: int = MIN_GPU_MHZ,
        emc_min_mhz: int = MIN_EMC_MHZ,
        cpu_min_mhz: int = MIN_CPU_MHZ,
    ) -> Dict:
        """Set upper bounds while retaining the platform dynamic governors."""
        t0 = time.monotonic()
        errors = []
        values = {}
        for name, func, value, minimum in (
            ("gpu", self._cap_gpu, gpu_cap_mhz, gpu_min_mhz),
            ("emc", self._cap_emc, emc_cap_mhz, emc_min_mhz),
            ("cpu", self._cap_cpu, cpu_cap_mhz, cpu_min_mhz),
        ):
            try:
                values[name] = func(value, minimum)
            except (OSError, NotImplementedError, ValueError) as exc:
                errors.append(f"{name}: {exc}")
                values[name] = None

        latency_ms = (time.monotonic() - t0) * 1000
        self._mode = "cap"
        state = {
            "control_mode": "cap",
            "target_gpu_cap_mhz": gpu_cap_mhz,
            "target_emc_cap_mhz": emc_cap_mhz,
            "target_cpu_cap_mhz": cpu_cap_mhz,
            "gpu_min_mhz": gpu_min_mhz,
            "emc_min_mhz": emc_min_mhz,
            "cpu_min_mhz": cpu_min_mhz,
            "actual_gpu_mhz": values["gpu"],
            "actual_emc_mhz": values["emc"],
            "actual_cpu_mhz": values["cpu"],
            "emc_cap_mhz": self.paths.emc_cap_mhz(),
            "apply_latency_ms": round(latency_ms, 1),
            "governor_gpu": self._read_gpu_governor(),
            "governor_cpu": self._read_cpu_governor(),
            "paths": self.paths.describe(),
            "ok": not errors,
        }
        if errors:
            state["errors"] = errors
            logger.warning("CAP was not fully applied: %s", "; ".join(errors))
        else:
            logger.info(
                "CAP: GPU<=%s EMC<=%s CPU<=%s (%.0fms)",
                gpu_cap_mhz, emc_cap_mhz, cpu_cap_mhz, latency_ms,
            )
        self._last_cap = state
        return state

    def restore_dynamic(self) -> Dict:
        """Restore full ranges and native dynamic governors."""
        t0 = time.monotonic()
        errors = []
        for name, func in (
            ("gpu", self._restore_gpu_dynamic),
            ("cpu", self._restore_cpu_dynamic),
            ("emc", self._restore_emc_dynamic),
        ):
            try:
                func()
            except (OSError, NotImplementedError, ValueError) as exc:
                errors.append(f"{name}: {exc}")

        self._mode = "dynamic"
        state = self.read_actual_state()
        state["apply_latency_ms"] = round((time.monotonic() - t0) * 1000, 1)
        state["ok"] = not errors
        if errors:
            state["errors"] = errors
            logger.warning("DYNAMIC was not fully restored: %s", "; ".join(errors))
        return state

    def read_actual_state(self) -> Dict:
        """Read current clocks, governors, temperature, and discovered paths."""
        return {
            "control_mode": self._mode,
            "actual_gpu_mhz": self.paths.gpu_current_mhz(),
            "actual_emc_mhz": self.paths.emc_current_mhz(),
            "emc_cap_mhz": self.paths.emc_cap_mhz(),
            "actual_cpu_mhz": self.paths.cpu_current_mhz(),
            "governor_gpu": self._read_gpu_governor(),
            "governor_cpu": self._read_cpu_governor(),
            "temperature_c": self.paths.temperature_c(),
            "paths": self.paths.describe(),
        }

    @property
    def mode(self) -> str:
        return self._mode

    def _lock_gpu(self, mhz: int) -> Optional[int]:
        path = self._require(self.paths.gpu_devfreq, "GPU devfreq")
        hz = self.paths.resolve_gpu_hz(mhz)
        governor = self.paths.gpu_governor_for_lock()
        if governor:
            self._write(path / "governor", governor)
        self._write_exact_pair(path / "min_freq", path / "max_freq", hz)
        time.sleep(0.1)
        return self.paths.gpu_current_mhz()

    def _cap_gpu(self, cap_mhz: int, min_mhz: int) -> Optional[int]:
        path = self._require(self.paths.gpu_devfreq, "GPU devfreq")
        cap_hz = self.paths.resolve_gpu_hz(cap_mhz)
        min_hz = self.paths.resolve_gpu_hz(min_mhz)
        if min_hz > cap_hz:
            min_hz = cap_hz
        governor = self.paths.gpu_governor_for_dynamic()
        if governor:
            self._write(path / "governor", governor)
        self._write(path / "max_freq", str(cap_hz))
        self._write(path / "min_freq", str(min_hz))
        return self.paths.gpu_current_mhz()

    def _restore_gpu_dynamic(self):
        path = self._require(self.paths.gpu_devfreq, "GPU devfreq")
        available = self.paths.gpu_available_hz()
        if available:
            self._write(path / "min_freq", str(min(available)))
            self._write(path / "max_freq", str(max(available)))
        governor = self.paths.gpu_governor_for_dynamic()
        if governor:
            self._write(path / "governor", governor)

    def _read_gpu_governor(self) -> Optional[str]:
        if self.paths.gpu_devfreq is None:
            return None
        return self.paths.read_text(self.paths.gpu_devfreq / "governor")

    def _lock_emc(self, mhz: int) -> Optional[int]:
        if not self.paths.has_exact_emc_control and self.paths.emc_cap is None:
            raise NotImplementedError(
                "No EMC cap or exact EMC lock interface is available"
            )
        hz = self.paths.resolve_emc_hz(mhz)
        # Thor's supported interface is the nvpmodel EMC cap.  The legacy
        # debugfs min_rate/max_rate nodes may reject the maximum setpoint with
        # EINVAL and do not reliably constrain EMC under CUDA load.
        if self.paths.is_thor and self.paths.emc_cap is not None:
            self._write(self.paths.emc_cap, str(hz))
            time.sleep(0.1)
            return self.paths.emc_current_mhz()
        if self.paths.emc_cap is not None:
            self._write(self.paths.emc_cap, str(hz))
        if self.paths.has_exact_emc_control:
            self._write_exact_pair(self.paths.emc_min, self.paths.emc_max, hz)
        time.sleep(0.1)
        return self.paths.emc_current_mhz()

    def _cap_emc(self, cap_mhz: int, min_mhz: int) -> Optional[int]:
        cap_hz = self.paths.resolve_emc_hz(cap_mhz)
        min_hz = self.paths.resolve_emc_hz(min_mhz)
        if self.paths.is_thor and self.paths.emc_cap is not None:
            self._write(self.paths.emc_cap, str(cap_hz))
            return self.paths.emc_current_mhz()
        if self.paths.has_exact_emc_control:
            if min_hz > cap_hz:
                min_hz = cap_hz
            self._write(self.paths.emc_max, str(self.paths.emc_default_max_hz))
            self._write(self.paths.emc_min, str(min_hz))
            self._write(self.paths.emc_max, str(cap_hz))
        if self.paths.emc_cap is not None:
            self._write(self.paths.emc_cap, str(cap_hz))
        elif not self.paths.has_exact_emc_control:
            raise FileNotFoundError("No EMC cap or exact-control interface found")
        return self.paths.emc_current_mhz()

    def _restore_emc_dynamic(self):
        if self.paths.emc_cap is not None:
            self._write(self.paths.emc_cap, str(self.paths.emc_default_max_hz))
        if self.paths.has_exact_emc_control and not self.paths.is_thor:
            minimum = min(self.paths.emc_available_hz())
            self._write(self.paths.emc_min, str(minimum))
            self._write(self.paths.emc_max, str(self.paths.emc_default_max_hz))

    def _lock_cpu(self, mhz: int) -> Optional[int]:
        if not self.paths.cpu_policies:
            raise FileNotFoundError("No CPU cpufreq policy found")
        hz = self.paths.resolve_cpu_hz(mhz)
        governor = self.paths.cpu_governor_for_lock()
        for policy in self.paths.cpu_policies:
            if governor:
                self._write(policy / "scaling_governor", governor)
            self._write_exact_pair(
                policy / "scaling_min_freq",
                policy / "scaling_max_freq",
                hz,
            )
        time.sleep(0.05)
        return self.paths.cpu_current_mhz()

    def _cap_cpu(self, cap_mhz: int, min_mhz: int) -> Optional[int]:
        if not self.paths.cpu_policies:
            raise FileNotFoundError("No CPU cpufreq policy found")
        cap_hz = self.paths.resolve_cpu_hz(cap_mhz)
        min_hz = self.paths.resolve_cpu_hz(min_mhz)
        if min_hz > cap_hz:
            min_hz = cap_hz
        governor = self.paths.cpu_governor_for_dynamic()
        for policy in self.paths.cpu_policies:
            if governor:
                self._write(policy / "scaling_governor", governor)
            self._write(policy / "scaling_min_freq", str(min_hz))
            self._write(policy / "scaling_max_freq", str(cap_hz))
        return self.paths.cpu_current_mhz()

    def _restore_cpu_dynamic(self):
        if not self.paths.cpu_policies:
            raise FileNotFoundError("No CPU cpufreq policy found")
        available = self.paths.cpu_available_hz()
        if not available:
            raise FileNotFoundError("CPU available frequency list is unavailable")
        governor = self.paths.cpu_governor_for_dynamic()
        for policy in self.paths.cpu_policies:
            if governor:
                self._write(policy / "scaling_governor", governor)
            self._write(policy / "scaling_min_freq", str(min(available)))
            self._write(policy / "scaling_max_freq", str(max(available)))

    def _read_cpu_governor(self) -> Optional[str]:
        if not self.paths.cpu_policies:
            return None
        return self.paths.read_text(self.paths.cpu_policies[0] / "scaling_governor")

    @staticmethod
    def _require(path: Optional[Path], label: str) -> Path:
        if path is None:
            raise FileNotFoundError(f"{label} path not found")
        return path

    @staticmethod
    def _write(path: Path, value: str):
        with path.open("w") as stream:
            stream.write(value)

    @classmethod
    def _write_exact_pair(cls, min_path: Path, max_path: Path, hz: int):
        """Set min=max without violating the current range during transition."""
        current_min = JetsonPaths.read_int(min_path)
        if current_min is not None and hz < current_min:
            cls._write(min_path, str(hz))
            cls._write(max_path, str(hz))
        else:
            cls._write(max_path, str(hz))
            cls._write(min_path, str(hz))
