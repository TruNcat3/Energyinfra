#!/usr/bin/env python3
"""Build a deterministic random Qwen2 dense model at a configured scale."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

import gguf
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.active.prepare_thor_qwen14b_random import (  # noqa: E402
    gguf_file_type_f16,
    quantize_worker,
    tensor_specs,
)


def resolve(value):
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic(path, value):
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def build_f16(filename, config, reference, specs, progress):
    arch = config["architecture"]
    reader = gguf.GGUFReader(str(reference))
    tokens = reader.fields.get("tokenizer.ggml.tokens")
    if tokens is None or len(tokens.data) != arch["vocab_size"]:
        raise RuntimeError("The tokenizer reference must contain the configured vocabulary")
    writer = gguf.GGUFWriter(str(filename), "qwen2")
    writer.add_string("general.name", config.get("name", "EnergyInfra random Qwen2 scale"))
    writer.add_uint32("general.file_type", int(gguf_file_type_f16()))
    for key, value in {
        "qwen2.context_length": arch["max_position_embeddings"],
        "qwen2.embedding_length": arch["hidden_size"],
        "qwen2.block_count": arch["num_hidden_layers"],
        "qwen2.feed_forward_length": arch["intermediate_size"],
        "qwen2.attention.head_count": arch["num_attention_heads"],
        "qwen2.attention.head_count_kv": arch["num_key_value_heads"],
        "qwen2.rope.dimension_count": arch["hidden_size"] // arch["num_attention_heads"],
    }.items():
        writer.add_uint32(key, value)
    writer.add_float32("qwen2.attention.layer_norm_rms_epsilon", arch["rms_norm_eps"])
    writer.add_float32("qwen2.rope.freq_base", arch["rope_theta"])
    tokenizer = {}
    for key, field in reader.fields.items():
        if key.startswith("tokenizer."):
            value = field.contents()
            subtype = field.types[-1] if field.types[0] == gguf.GGUFValueType.ARRAY else None
            writer.add_key_value(key, value, field.types[0], subtype)
            tokenizer[key] = value
    tokenizer_hash = hashlib.sha256(
        json.dumps(tokenizer, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    for name, shape, dtype, _ in specs:
        writer.add_tensor_info(name, shape, np.dtype(dtype), math.prod(shape) * np.dtype(dtype).itemsize)
    started = time.monotonic()
    try:
        writer.write_header_to_file()
        writer.write_kv_data_to_file()
        writer.write_ti_data_to_file()
        for index, (name, shape, dtype, initialization) in enumerate(specs, 1):
            print(f"tensor {index}/{len(specs)}: {name} {shape}", flush=True)
            atomic(progress, {"stage": "generate_f16", "tensor": name, "completed": index - 1,
                              "total": len(specs), "elapsed_s": time.monotonic() - started})
            if initialization == "ones":
                array = np.ones(shape, dtype=dtype)
            elif initialization == "zeros":
                array = np.zeros(shape, dtype=dtype)
            else:
                tensor_seed = int.from_bytes(
                    hashlib.sha256(f"{config['seed']}:{name}".encode("ascii")).digest()[:8], "little"
                )
                rng = np.random.default_rng(tensor_seed)
                array = np.empty(shape, dtype=dtype)
                for first in range(0, shape[0], 256):
                    count = min(256, shape[0] - first)
                    block = rng.standard_normal((count, *shape[1:]), dtype=np.float32)
                    block *= arch["initializer_range"]
                    array[first:first + count] = block
            writer.write_tensor_data(array)
            del array
    finally:
        writer.close()
    return tokenizer_hash


def interrupted(signum, frame):
    raise KeyboardInterrupt(f"received signal {signum}")


def prepare(args):
    import llama_cpp

    config_path = resolve(args.config)
    config = json.loads(config_path.read_text())
    arch = config["architecture"]
    if config.get("quantization") != "Q4_K_M":
        raise RuntimeError("This scale pilot uses Q4_K_M only")
    if arch.get("model_type") != "qwen2" or arch.get("vocab_size") != 152064:
        raise RuntimeError("The scale pilot requires Qwen2 dense architecture with 152064 tokens")
    reference = resolve(config["tokenizer_reference"])
    output = resolve(args.output) if args.output else resolve(config["output"])
    if not reference.is_file():
        raise FileNotFoundError(f"Tokenizer reference is missing: {reference}")
    if output == reference:
        raise RuntimeError("Refusing to overwrite the tokenizer reference")
    output.parent.mkdir(parents=True, exist_ok=True)
    with (output.parent / ".random_scale_prepare.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        manifest_path = output.with_suffix(".json")
        progress = output.parent / f"{output.stem}_progress.json"
        f16 = output.with_name(output.stem + "-F16.gguf")
        temporary_f16 = f16.with_name(f16.name + ".partial")
        temporary_q4 = output.with_name(output.name + ".partial")
        specs = tensor_specs(arch)
        f16_bytes = sum(math.prod(shape) * np.dtype(dtype).itemsize for _, shape, dtype, _ in specs)
        plan = {
            "config": config,
            "builder_sha256": sha256(Path(__file__).resolve()),
            "tokenizer_reference_sha256": sha256(reference),
            "numpy_version": np.__version__,
            "llama_cpp_version": llama_cpp.__version__,
            "threads": args.threads,
            "output_override": str(output) if args.output else None,
            "rng": "PCG64, SHA256(seed:name) little-endian first 8 bytes, 256-row float32 chunks",
        }
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
        if manifest is not None and manifest["plan"] != plan:
            stage = manifest.get("stage")
            if stage not in ("building", "f16_ready"):
                raise RuntimeError("Scale provenance changed; use a new output path")
            preserved = {key: value for key, value in manifest.items() if key not in ("plan", "stage")}
            manifest = {"plan": plan, "stage": stage, **preserved}
            atomic(manifest_path, manifest)
        if output.exists():
            if manifest is None or manifest.get("stage") != "ready" or output.stat().st_size != manifest.get("output_bytes"):
                raise RuntimeError("An uncommitted/different scale model exists")
            print(f"Reusing committed model: {output}", flush=True)
            return
        if manifest is None:
            manifest = {"plan": plan, "stage": "building"}
            atomic(manifest_path, manifest)
        if f16.exists() and manifest.get("stage") not in ("f16_ready", "ready"):
            raise RuntimeError(f"Uncommitted F16 intermediate exists: {f16}")
        required = (0 if f16.exists() else f16_bytes) + int(f16_bytes * 0.45) + 2 * 1024**3
        free = shutil.disk_usage(output.parent).free
        print(f"Scale={config.get('name')}; parameters={sum(math.prod(shape) for _, shape, _, _ in specs)}; "
              f"free={free / 1024**3:.1f} GiB; required={required / 1024**3:.1f} GiB", flush=True)
        if free < required:
            raise RuntimeError("Insufficient free disk for this random model")
        temporary_f16.unlink(missing_ok=True)
        temporary_q4.unlink(missing_ok=True)
        if not f16.exists():
            tokenizer_hash = build_f16(temporary_f16, config, reference, specs, progress)
            os.replace(temporary_f16, f16)
            manifest.update(stage="f16_ready", tokenizer_metadata_sha256=tokenizer_hash,
                            parameter_count=sum(math.prod(shape) for _, shape, _, _ in specs),
                            tensor_count=len(specs), f16_bytes=f16.stat().st_size)
            atomic(manifest_path, manifest)
        command = [sys.executable, "-u", str(Path(__file__).resolve()),
                   "--config", str(config_path),
                   "--quantize-input", str(f16), "--quantize-output", str(temporary_q4),
                   "--threads", str(args.threads)]
        child = subprocess.Popen(command)
        try:
            if child.wait():
                raise RuntimeError("Quantizer failed")
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=15)
        if not temporary_q4.is_file() or temporary_q4.stat().st_size == 0:
            raise RuntimeError("Quantizer did not produce a model")
        output_hash = sha256(temporary_q4)
        os.replace(temporary_q4, output)
        manifest.update(stage="ready", output_sha256=output_hash, output_bytes=output.stat().st_size,
                        f16_retained=args.keep_f16, completed_unix_s=time.time())
        atomic(manifest_path, manifest)
        atomic(progress, {"stage": "ready", "output": str(output),
                          "parameter_count": manifest["parameter_count"]})
        if not args.keep_f16:
            f16.unlink(missing_ok=True)
        print(json.dumps({"model": str(output), "manifest": str(manifest_path),
                          "parameter_count": manifest["parameter_count"],
                          "quantization": "Q4_K_M", "inference_tested": False}, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", help="Override the configured output path; useful for NAS model builds")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--keep-f16", action="store_true")
    parser.add_argument("--quantize-input", help=argparse.SUPPRESS)
    parser.add_argument("--quantize-output", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    if args.quantize_input or args.quantize_output:
        if not (args.quantize_input and args.quantize_output):
            parser.error("Both internal quantizer paths are required")
        quantize_worker(args.quantize_input, args.quantize_output, args.threads, "Q4_K_M")
        return
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    try:
        prepare(args)
    except KeyboardInterrupt:
        print("Preparation interrupted; no hardware controls were changed.", flush=True)
        raise SystemExit(130)


if __name__ == "__main__":
    main()
