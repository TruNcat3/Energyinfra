"""Backward-compatible import path for the phase-switch controller.

New code should import from :mod:`src.energyinfra.control.phase_switch`.
Historical experiment scripts continue to work without modification.
"""

from src.energyinfra.control.phase_switch import PhaseSwitchController

__all__ = ["PhaseSwitchController"]
