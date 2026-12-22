#!/usr/bin/env python3
"""Safely archive and stage Thor model artifacts with SHA256 provenance."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "configs/models/thor_model_archive_v1.json"


def resolve(path):
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load(path):
    config = json.loads(resolve(path).read_text(encoding="utf-8"))
    config["archive_root"] = resolve(config["archive_root"])
    config["stage_root"] = resolve(config["stage_root"])
    config["manifest"] = resolve(config["manifest"])
    for entry in config["entries"]:
        entry["local_path"] = resolve(entry["local"])
        entry["archive_path"] = config["archive_root"] / entry["archive"]
    return config


def atomic_copy(source, destination, expected_hash):
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    os.close(fd)
    temporary = Path(temporary)
    try:
        shutil.copy2(source, temporary)
        if sha256(temporary) != expected_hash:
            raise RuntimeError(f"copy checksum mismatch: {destination}")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def entry(config, model_id):
    matches = [item for item in config["entries"] if item["id"] == model_id]
    if len(matches) != 1:
        raise SystemExit(f"unknown model id: {model_id}")
    return matches[0]


def plan(config):
    rows = []
    for item in config["entries"]:
        local = item["local_path"]
        archive = item["archive_path"]
        rows.append({
            "id": item["id"],
            "local": str(local),
            "archive": str(archive),
            "local_exists": local.is_file(),
            "archive_exists": archive.is_file(),
            "local_bytes": local.stat().st_size if local.is_file() else None,
            "archive_bytes": archive.stat().st_size if archive.is_file() else None,
        })
    print(json.dumps({"archive_root": str(config["archive_root"]), "stage_root": str(config["stage_root"]), "entries": rows}, ensure_ascii=False, indent=2))


def archive(config, model_id):
    item = entry(config, model_id)
    source = item["local_path"]
    destination = item["archive_path"]
    if not source.is_file():
        raise SystemExit(f"local model is missing: {source}")
    source_hash = sha256(source)
    if destination.is_file() and destination.stat().st_size == source.stat().st_size and sha256(destination) == source_hash:
        print(json.dumps({"id": model_id, "status": "already_verified", "sha256": source_hash}))
        return
    atomic_copy(source, destination, source_hash)
    print(json.dumps({"id": model_id, "status": "archived", "source": str(source), "destination": str(destination), "sha256": source_hash}))


def write_manifest(config):
    rows = []
    for item in config["entries"]:
        archive = item["archive_path"]
        if archive.is_file():
            rows.append({"id": item["id"], "archive": str(archive), "bytes": archive.stat().st_size, "sha256": sha256(archive)})
    config["manifest"].parent.mkdir(parents=True, exist_ok=True)
    temporary = config["manifest"].with_suffix(config["manifest"].suffix + ".tmp")
    temporary.write_text(json.dumps({"schema": "energyinfra-model-archive-manifest-v1", "entries": rows}, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, config["manifest"])
    print(json.dumps({"manifest": str(config["manifest"]), "entries": len(rows)}))


def archive_checksum(config, model_id, source):
    """Use the archive manifest to avoid a second full read across the network."""
    manifest = config["manifest"]
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if data.get("schema") != "energyinfra-model-archive-manifest-v1":
            raise RuntimeError(f"unsupported archive manifest: {manifest}")
        matches = [row for row in data["entries"] if row["id"] == model_id]
        if matches:
            row = matches[0]
            if (len(matches) != 1 or Path(row["archive"]) != source
                    or row["bytes"] != source.stat().st_size):
                raise RuntimeError(f"archive manifest mismatch for {model_id}: {manifest}")
            return row["sha256"]
    return sha256(source)


def check_stage_directory(directory):
    # A regular file can still live on a network mount via a parent directory.
    fs = subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "-T", str(directory)], text=True
    ).strip()
    if fs in {"nfs", "nfs4", "cifs", "smb3", "fuse.sshfs"}:
        raise RuntimeError(f"staging directory is on {fs}, choose local storage: {directory}")


def check_staged_model(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(
            f"Expected a staged regular model file at {path}. Run as the experiment user: "
            f".venv-thor/bin/python scripts/active/thor_model_storage_v1.py stage --model {path.parent.name}"
        )
    check_stage_directory(path.parent)


def stage(config, model_id):
    item = entry(config, model_id)
    source = item["archive_path"]
    if not source.is_file():
        raise SystemExit(f"archived model is missing: {source}")
    destination = config["stage_root"] / model_id / source.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    check_stage_directory(destination.parent)
    source_hash = archive_checksum(config, model_id, source)
    # is_file() follows symlinks and would otherwise accept the NAS archive itself.
    if (destination.is_symlink() or not destination.is_file()
            or destination.stat().st_size != source.stat().st_size
            or sha256(destination) != source_hash):
        atomic_copy(source, destination, source_hash)
    print(json.dumps({"id": model_id, "status": "staged", "path": str(destination), "sha256": source_hash}))


def remove_local(config, model_id):
    item = entry(config, model_id)
    source = item["local_path"]
    archive = item["archive_path"]
    if not source.is_file() or not archive.is_file():
        raise SystemExit("local and verified archive files are both required")
    if sha256(source) != sha256(archive):
        raise RuntimeError("refusing removal: local/archive checksum mismatch")
    source.unlink()
    print(json.dumps({"id": model_id, "status": "local_removed", "path": str(source)}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["plan", "archive", "manifest", "stage", "remove-local"])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--model", help="model id for archive, stage, or remove-local")
    parser.add_argument("--confirm", action="store_true", help="required for remove-local")
    args = parser.parse_args()
    config = load(args.config)
    if args.command == "plan":
        plan(config)
    elif args.command == "archive":
        if not args.model:
            parser.error("--model is required")
        archive(config, args.model)
    elif args.command == "manifest":
        write_manifest(config)
    elif args.command == "stage":
        if not args.model:
            parser.error("--model is required")
        stage(config, args.model)
    else:
        if not args.model or not args.confirm:
            parser.error("remove-local requires --model and --confirm")
        remove_local(config, args.model)


if __name__ == "__main__":
    main()
