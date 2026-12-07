#!/usr/bin/env python3
"""Create deterministic low-load, burst, saturation and recovery traces."""

import argparse
import hashlib
import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "data/protocol_v2/thor_queue_guard_pressure_traces_v1"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def file_hash(path):
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def atomic(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    os.replace(temporary, path)


def build_trace(repeat):
    if repeat == 0:
        burst_count, burst_interval = 6, 0.80
        sustained_count, sustained_interval = 12, 1.80
    elif repeat == 1:
        burst_count, burst_interval = 8, 0.70
        sustained_count, sustained_interval = 16, 1.72
    else:
        burst_count, burst_interval = 10, 0.60
        sustained_count, sustained_interval = 20, 1.65

    phases = []
    for scheduled in (0.0, 5.0, 10.0, 15.0):
        phases.append((scheduled, "low_load"))
    for index in range(burst_count):
        phases.append((25.0 + index * burst_interval, "burst"))
    for index in range(sustained_count):
        phases.append((55.0 + index * sustained_interval, "sustained"))
    for scheduled in (100.0, 105.0, 110.0, 115.0):
        phases.append((scheduled, "recovery"))
    phases.sort()
    return [
        {
            "request_id": index,
            "scheduled_time": round(scheduled, 6),
            "prompt_length": 64,
            "output_length": 64,
            "phase": phase,
        }
        for index, (scheduled, phase) in enumerate(phases)
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.mkdir(parents=True, exist_ok=True)

    traces = [build_trace(repeat) for repeat in range(3)]
    statistics = []
    for repeat, trace in enumerate(traces):
        counts = {}
        for request in trace:
            counts[request["phase"]] = counts.get(request["phase"], 0) + 1
        statistics.append({
            "repeat": repeat,
            "requests": len(trace),
            "phase_counts": counts,
            "first_request_s": trace[0]["scheduled_time"],
            "last_request_s": trace[-1]["scheduled_time"],
        })

    protocol = {
        "schema": "energyinfra-queue-guard-pressure-trace-v1",
        "duration_s": 120,
        "repeats": len(traces),
        "workload": [64, 64],
        "trace_hashes": [digest(trace) for trace in traces],
        "statistics": statistics,
        "sources": {
            str(Path(__file__).resolve().relative_to(ROOT)): file_hash(Path(__file__).resolve()),
        },
        "transformation": "synthetic_phase_controlled_arrivals",
    }
    protocol_path = output / "protocol.json"
    if protocol_path.exists() and json.loads(protocol_path.read_text()) != protocol:
        raise RuntimeError("Pressure trace provenance changed; use a new output directory")
    atomic(protocol_path, protocol)
    for repeat, trace in enumerate(traces):
        path = output / f"trace_{repeat}.json"
        if path.exists() and json.loads(path.read_text()) != trace:
            raise RuntimeError(f"Frozen trace changed: {path}")
        atomic(path, trace)

    lines = [
        "# Queue-guard pressure traces",
        "",
        "Synthetic but deterministic arrivals; request workload is fixed at 64x64.",
        "The trace contains low-load, burst, sustained and recovery phases.",
        "",
        "| Repeat | Requests | Low load | Burst | Sustained | Recovery | Last request s |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in statistics:
        counts = row["phase_counts"]
        lines.append(
            f"| {row['repeat']} | {row['requests']} | {counts['low_load']} | "
            f"{counts['burst']} | {counts['sustained']} | {counts['recovery']} | "
            f"{row['last_request_s']:.3f} |"
        )
    (output / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print(json.dumps({"trace_protocol": str(protocol_path), "trace_hashes": protocol["trace_hashes"]}, sort_keys=True))


if __name__ == "__main__":
    main()
