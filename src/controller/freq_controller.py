#!/usr/bin/env python3
"""Exact-frequency controller for Jetson Orin and Jetson AGX Thor."""

from __future__ import annotations

import logging
import time
from typing import Dict

from src.controller.jetson_sysfs import JetsonPaths

logger = logging.getLogger(__name__)


class FrequencyController:
    """Set exact GPU/CPU/EMC frequencies when the kernel exposes the knob."""

    def __init__(self, config: Dict, control_method: str = "hybrid"):
        self.config = config
        self.control_method = control_method
        self.frequencies = config.get("frequencies", {})
        self.paths = JetsonPaths.discover()
        self.freq_paths = {
            "gpu": str(self.paths.gpu_devfreq) if self.paths.gpu_devfreq else None,
            "cpu": str(self.paths.cpu_policies[0]) if self.paths.cpu_policies else None,
            "emc": str(self.paths.emc_rate) if self.paths.emc_rate else None,
        }
        self.emc_debugfs = {
            "rate": str(self.paths.emc_rate) if self.paths.emc_rate else None,
            "min_rate": str(self.paths.emc_min) if self.paths.emc_min else None,
            "max_rate": str(self.paths.emc_max) if self.paths.emc_max else None,
            "cap": str(self.paths.emc_cap) if self.paths.emc_cap else None,
        }
        self.default_frequencies = {"gpu": None, "cpu": None, "emc": None}
        self.presets = {
            target: values.get("presets", {})
            for target, values in self.frequencies.items()
            if isinstance(values, dict)
        }

    def get_frequency(self, target: str) -> int:
        if target not in ("gpu", "cpu", "emc"):
            logger.error("Invalid target: %s", target)
            return -1
        return self._get_frequency_sysfs(target)

    def _get_frequency_sysfs(self, target: str) -> int:
        values = {
            "gpu": self.paths.gpu_current_mhz(),
            "cpu": self.paths.cpu_current_mhz(),
            "emc": self.paths.emc_current_mhz(),
        }
        value = values[target]
        return int(value) if value is not None else -1

    def set_frequency(self, target: str, frequency: int) -> bool:
        if target not in ("gpu", "cpu", "emc"):
            logger.error("Invalid target: %s", target)
            return False
        return self._set_frequency_sysfs(target, frequency)

    def _set_frequency_sysfs(self, target: str, frequency: int) -> bool:
        try:
            if self.default_frequencies[target] is None:
                self.default_frequencies[target] = self.get_frequency(target)

            if target == "gpu":
                path = self.paths.gpu_devfreq
                if path is None:
                    raise FileNotFoundError("GPU devfreq path not found")
                hz = self.paths.resolve_gpu_hz(frequency)
                governor = self.paths.gpu_governor_for_lock()
                if governor:
                    self._write(path / "governor", governor)
                self._write(path / "max_freq", str(hz))
                self._write(path / "min_freq", str(hz))
            elif target == "cpu":
                if not self.paths.cpu_policies:
                    raise FileNotFoundError("CPU cpufreq policy not found")
                hz = self.paths.resolve_cpu_hz(frequency)
                governor = self.paths.cpu_governor_for_lock()
                for policy in self.paths.cpu_policies:
                    if governor:
                        self._write(policy / "scaling_governor", governor)
                    self._write(policy / "scaling_max_freq", str(hz))
                    self._write(policy / "scaling_min_freq", str(hz))
            else:
                if not self.paths.has_exact_emc_control:
                    raise NotImplementedError(
                        "Thor exposes EMC cap only; exact EMC frequency is unavailable"
                    )
                hz = int(frequency * 1_000_000)
                self._write(self.paths.emc_max, str(self.paths.emc_default_max_hz))
                self._write(self.paths.emc_min, str(204 * 1_000_000))
                self._write(self.paths.emc_min, str(hz))
                self._write(self.paths.emc_max, str(hz))

            time.sleep(0.1)
            actual = self.get_frequency(target)
            tolerance = (
                self.config.get("frequency_control", {})
                .get("tolerance_mhz", {})
                .get(target, 10)
            )
            if target == "emc" and actual == -1:
                return True
            if actual == -1 or abs(actual - frequency) > tolerance:
                logger.warning(
                    "%s requested=%sMHz actual=%sMHz",
                    target, frequency, actual,
                )
                return False
            return True
        except (OSError, NotImplementedError, ValueError) as exc:
            logger.error("Failed to set %s=%sMHz: %s", target, frequency, exc)
            return False

    def set_frequency_preset(self, target: str, preset: str) -> bool:
        frequency = self.presets.get(target, {}).get(preset)
        if frequency is None:
            logger.error("Preset %s not found for %s", preset, target)
            return False
        return self.set_frequency(target, int(frequency))

    def set_all_frequencies(self, gpu_freq: int, cpu_freq: int, emc_freq: int) -> bool:
        results = [
            self.set_frequency("gpu", gpu_freq),
            self.set_frequency("cpu", cpu_freq),
            self.set_frequency("emc", emc_freq),
        ]
        return all(results)

    def set_all_frequencies_preset(
        self, gpu_preset: str, cpu_preset: str, emc_preset: str
    ) -> bool:
        values = [
            self.presets.get("gpu", {}).get(gpu_preset),
            self.presets.get("cpu", {}).get(cpu_preset),
            self.presets.get("emc", {}).get(emc_preset),
        ]
        if any(value is None for value in values):
            return False
        return self.set_all_frequencies(*[int(value) for value in values])

    def save_defaults(self) -> bool:
        success = True
        for target in ("gpu", "cpu", "emc"):
            value = self.get_frequency(target)
            self.default_frequencies[target] = value
            success = success and value != -1
        return success

    def restore_defaults(self) -> bool:
        success = True
        for target, value in self.default_frequencies.items():
            if value is not None and value != -1:
                success = self.set_frequency(target, value) and success
        return success

    def get_all_frequencies(self) -> Dict[str, int]:
        return {target: self.get_frequency(target) for target in ("gpu", "cpu", "emc")}

    def verify_frequency_support(self) -> Dict[str, bool]:
        return {
            target: self.get_frequency(target) != -1
            for target in ("gpu", "cpu", "emc")
        }

    def get_available_frequencies(self, target: str) -> list:
        dynamic = {
            "gpu": [value // 1_000_000 for value in self.paths.gpu_available_hz()],
            "cpu": [value // 1_000 for value in self.paths.cpu_available_hz()],
            "emc": [],
        }
        if dynamic.get(target):
            return dynamic[target]
        return self.frequencies.get(target, {}).get("available", [])

    @staticmethod
    def _write(path, value: str):
        with open(path, "w") as stream:
            stream.write(value)
