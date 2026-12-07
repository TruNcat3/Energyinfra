#!/usr/bin/env python3
"""Prepare model-specific, low-concurrency traces for interactive TTFT checks."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.active import run_cpu_floor_v1 as floor


WORKLOADS = {
    "1p5b": ((64, 64), (512, 512), (2048, 128)),
    "3b": ((64, 64), (512, 512), (2048, 128)),
    "7b": ((64, 64), (512, 512)),
    "14b": ((64, 64), (512, 512)),
}


def build_trace(workloads, repeat, requests, duration):
    step = duration / requests
    return [
        {
            "prompt_length": workloads[(index + repeat) % len(workloads)][0],
            "output_length": workloads[(index + repeat) % len(workloads)][1],
            "workload_name": f"p{workloads[(index + repeat) % len(workloads)][0]}_o{workloads[(index + repeat) % len(workloads)][1]}",
            "is_burst": False,
            "scheduled_time": round(index * step, 9),
        }
        for index in range(requests)
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "data/protocol_v2/thor_model_scale_ttft_trace_v1")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--duration-s", type=float, default=600.0)
    args = parser.parse_args()
    if args.repeats < 1 or args.requests < 2 or args.duration_s <= 0:
        raise SystemExit("invalid trace dimensions")
    output = args.output if args.output.is_absolute() else ROOT / args.output
    protocols = {}
    for model, workloads in WORKLOADS.items():
        model_output = output / model
        model_output.mkdir(parents=True, exist_ok=True)
        hashes = []
        for repeat in range(args.repeats):
            trace = build_trace(workloads, repeat, args.requests, args.duration_s)
            floor.v2.atomic(model_output / f"trace_{repeat}.json", trace)
            hashes.append(floor.v2.digest(trace))
        protocol = {
            "schema": "energyinfra-model-scale-ttft-trace-v1",
            "model": model,
            "duration_s": args.duration_s,
            "requests_per_repeat": args.requests,
            "workloads": [list(item) for item in workloads],
            "trace_hashes": hashes,
        }
        floor.v2.atomic(model_output / "protocol.json", protocol)
        protocols[model] = protocol
    print(json.dumps({"output": str(output), "protocols": protocols}, ensure_ascii=False))


if __name__ == "__main__":
    main()
