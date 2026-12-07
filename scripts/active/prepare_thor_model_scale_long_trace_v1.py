#!/usr/bin/env python3
"""Prepare deterministic frozen traces for the four-model long-trace check."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.active import run_cpu_floor_v1 as floor


WORKLOADS = ((64, 64), (512, 512), (2048, 128))


def build_trace(repeat, requests, duration):
    trace = []
    step = duration / requests
    for index in range(requests):
        prompt, output = WORKLOADS[(index + repeat) % len(WORKLOADS)]
        trace.append({
            "prompt_length": prompt,
            "output_length": output,
            "workload_name": f"p{prompt}_o{output}",
            "is_burst": False,
            "scheduled_time": round(index * step, 9),
        })
    return trace


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "data/protocol_v2/thor_model_scale_long_trace_v1")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--requests", type=int, default=60)
    parser.add_argument("--duration-s", type=float, default=600.0)
    args = parser.parse_args()
    output = args.output if args.output.is_absolute() else ROOT / args.output
    if args.repeats < 1 or args.requests < len(WORKLOADS) or args.duration_s <= 0:
        raise SystemExit("invalid trace dimensions")
    output.mkdir(parents=True, exist_ok=True)
    traces = [build_trace(repeat, args.requests, args.duration_s) for repeat in range(args.repeats)]
    hashes = []
    for repeat, trace in enumerate(traces):
        path = output / f"trace_{repeat}.json"
        floor.v2.atomic(path, trace)
        hashes.append(floor.v2.digest(trace))
    protocol = {
        "schema": "energyinfra-model-scale-long-trace-v1",
        "duration_s": args.duration_s,
        "requests_per_repeat": args.requests,
        "workloads": [list(item) for item in WORKLOADS],
        "trace_hashes": hashes,
    }
    floor.v2.atomic(output / "protocol.json", protocol)
    print(json.dumps({"trace_protocol": str(output / "protocol.json"), "trace_hashes": hashes}, ensure_ascii=False))


if __name__ == "__main__":
    main()
