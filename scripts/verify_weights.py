#!/usr/bin/env python3
"""Verify every recorded model file before starting the inference server."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_dir", type=Path)
    parser.add_argument("--manifest", type=Path,
                        default=Path(__file__).resolve().parents[1] / "docs/weights-sha256.json")
    args = parser.parse_args()
    root = args.model_dir.resolve()
    files = json.loads(args.manifest.read_text(encoding="utf-8"))["files"]
    failed = []
    for entry in files:
        name = entry["path"]
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size != entry["bytes"]:
            failed.append(name)
            continue
        digest = hashlib.sha256()
        with path.open("rb") as model_file:
            for block in iter(lambda: model_file.read(8 * 1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != entry["sha256"]:
            failed.append(name)
    for name in failed:
        print(f"FAILED {name}", file=sys.stderr)
    print(f"Verified {len(files) - len(failed)}/{len(files)} model files")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
