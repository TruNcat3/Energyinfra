#!/usr/bin/env python3
"""Repeated validation of candidates from the Thor MoE/DVFS coarse screen."""

from __future__ import annotations

import argparse
from pathlib import Path

from run_thor_moe_joint_dvfs_screen_v1 import execute, restore, write_outputs
from run_thor_moe_runtime_gate_v1 import load, resolve


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("run", "report", "restore"))
    parser.add_argument("--model", default="models/moe_random_v1/Qwen3MoE-13B-A1.8B-random-v151936-Q4_K_M.gguf")
    parser.add_argument("--config", default="configs/experiments/thor_moe_joint_dvfs_validation_v1.json")
    parser.add_argument("--run-dir", default=None)
    args = parser.parse_args()
    config_path = resolve(args.config).resolve()
    config = load(config_path)
    preset = "validation"
    run_dir = resolve(args.run_dir or (Path(config["output_dir"]) / preset)).resolve()
    if args.stage == "run":
        execute(config_path, config, preset, resolve(args.model).resolve(), run_dir)
    elif args.stage == "report":
        write_outputs(config, preset, run_dir)
    else:
        restore(config, run_dir)


if __name__ == "__main__":
    main()
