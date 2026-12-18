"""Metadata-only audit for the supplied class-folder ChestXRay partitions.

It reports counts and path-set relationships, never sample names or image bytes.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


PARTITIONS = (
    "train_iid_3_clients",
    "train_iid_5_clients",
    "train_iid_5_clients_2",
    "train_non_iid_3_clients",
    "train_non_iid_5_clients",
)


def image_files(folder: Path) -> list[Path]:
    return sorted(
        path for path in folder.rglob("*")
        if path.is_file() and path.suffix.lower() in {".jpeg", ".jpg", ".png"}
        and "__MACOSX" not in path.parts
    )


def class_counts(folder: Path) -> dict[str, int]:
    return {
        child.name: len(image_files(child))
        for child in sorted(folder.iterdir())
        if child.is_dir() and child.name != "__MACOSX"
    }


def image_keys(folder: Path) -> set[str]:
    return {f"{path.parent.name}/{path.name}" for path in image_files(folder)}


def partition_report(root: Path, name: str, source_keys: set[str]) -> dict[str, Any]:
    folder = root / name
    manifest_path = folder / "split_summary.json"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        # Keep only non-sensitive experiment metadata. Do not copy source paths
        # or any filename lists from the manifest into results.
        for key in ("split_type", "strategy", "seed", "num_clients", "total_samples"):
            if key in raw:
                manifest[key] = raw[key]

    clients: list[dict[str, Any]] = []
    union: set[str] = set()
    duplicate_count = 0
    total = 0
    for client in sorted(path for path in folder.iterdir() if path.is_dir()):
        client_files = image_files(client)
        keys = {f"{path.parent.name}/{path.name}" for path in client_files}
        duplicate_count += len(client_files) - len(keys)
        union.update(keys)
        total += len(client_files)
        clients.append({
            "client": client.name,
            "total": len(client_files),
            "class_counts": class_counts(client),
        })

    intersection_count = len(union & source_keys)
    return {
        **manifest,
        "clients": clients,
        "partition_file_count": total,
        "unique_class_path_count": len(union),
        "duplicate_class_paths_within_partition": duplicate_count,
        "source_train_path_overlap": intersection_count,
        "source_train_missing": len(source_keys - union),
        "unexpected_paths": len(union - source_keys),
    }


def audit(root: Path) -> dict[str, Any]:
    root = root.resolve(strict=True)
    train = root / "train"
    test = root / "test"
    val = root / "val"
    for required in (train, test, val):
        if not required.is_dir():
            raise FileNotFoundError(f"Required split directory is missing: {required.name}")

    train_keys = image_keys(train)
    test_keys = image_keys(test)
    val_keys = image_keys(val)
    partitions = {
        name: partition_report(root, name, train_keys)
        for name in PARTITIONS if (root / name).is_dir()
    }
    missing_partitions = sorted(set(PARTITIONS) - set(partitions))
    return {
        "schema": "healchain-chestxray-partition-audit-v1",
        "dataset_root": str(root),
        "source_splits": {
            "train": {"count": len(train_keys), "class_counts": class_counts(train)},
            "test": {"count": len(test_keys), "class_counts": class_counts(test)},
            "val": {"count": len(val_keys), "class_counts": class_counts(val)},
        },
        "path_overlap": {
            "train_test": len(train_keys & test_keys),
            "train_val": len(train_keys & val_keys),
            "test_val": len(test_keys & val_keys),
        },
        "partitions": partitions,
        "missing_expected_partitions": missing_partitions,
        "note": "Path-level membership only; this does not detect byte-identical images renamed across splits.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.dataset_root)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output.resolve()),
        "source_splits": result["source_splits"],
        "path_overlap": result["path_overlap"],
        "partition_summary": {
            name: {
                "split_type": data.get("split_type"),
                "seed": data.get("seed"),
                "clients": len(data["clients"]),
                "paths_complete_and_unique": (
                    data["source_train_missing"] == 0
                    and data["unexpected_paths"] == 0
                    and data["duplicate_class_paths_within_partition"] == 0
                ),
            }
            for name, data in result["partitions"].items()
        },
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
