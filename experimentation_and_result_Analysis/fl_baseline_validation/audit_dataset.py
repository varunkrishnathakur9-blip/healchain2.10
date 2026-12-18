"""Content-level integrity audit for the supplied ChestXRay dataset tree.

The JSON output contains aggregate counts and hashes of whole source files,
but never sample filenames or image pixels. Existing split definitions are
read only and are not regenerated.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image


IMAGE_SUFFIXES = {".jpeg", ".jpg", ".png"}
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
        if path.is_file()
        and path.suffix.lower() in IMAGE_SUFFIXES
        and "__MACOSX" not in path.parts
    )


def _digest_and_validate(path: Path) -> tuple[str | None, str | None]:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            if image.width <= 0 or image.height <= 0:
                return None, "invalid_dimensions"
        return digest.hexdigest(), None
    except Exception as exc:
        return None, type(exc).__name__


def _scan(folder: Path) -> dict[str, Any]:
    files = image_files(folder)
    digests: list[str] = []
    digest_classes: dict[str, set[str]] = {}
    invalid_reasons: Counter[str] = Counter()
    class_counts: Counter[str] = Counter()
    for path in files:
        relative = path.relative_to(folder)
        if relative.parts:
            class_counts[relative.parts[0]] += 1
        digest, error = _digest_and_validate(path)
        if digest:
            digests.append(digest)
            label = relative.parts[0] if relative.parts else "unknown"
            digest_classes.setdefault(digest, set()).add(label)
        elif error:
            invalid_reasons[error] += 1
    digest_counts = Counter(digests)
    return {
        "image_count": len(files),
        "valid_image_count": len(digests),
        "invalid_image_count": len(files) - len(digests),
        "invalid_reasons": dict(sorted(invalid_reasons.items())),
        "class_counts": dict(sorted(class_counts.items())),
        "unique_content_count": len(digest_counts),
        "duplicate_image_excess_count": len(digests) - len(digest_counts),
        "duplicate_content_groups": sum(count > 1 for count in digest_counts.values()),
        "duplicate_content_with_conflicting_class_count": sum(
            len(labels) > 1 for labels in digest_classes.values()
        ),
        "digests": set(digests),
    }


def _safe_summary(scan: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in scan.items() if key != "digests"}


def _partition(root: Path, name: str, source_hashes: set[str]) -> dict[str, Any]:
    folder = root / name
    client_reports = []
    all_hashes: set[str] = set()
    total = invalid = 0
    duplicates_within_client = 0
    for client in sorted(path for path in folder.iterdir() if path.is_dir() and path.name != "__MACOSX"):
        print(f"[dataset-audit] hashing {name}/{client.name}", flush=True)
        scanned = _scan(client)
        hashes = scanned["digests"]
        all_hashes.update(hashes)
        total += scanned["image_count"]
        invalid += scanned["invalid_image_count"]
        duplicates_within_client += scanned["duplicate_image_excess_count"]
        client_reports.append({
            "client": client.name,
            **_safe_summary(scanned),
        })
    return {
        "client_count": len(client_reports),
        "clients": client_reports,
        "partition_image_count": total,
        "partition_unique_content_count": len(all_hashes),
        "invalid_image_count": invalid,
        "duplicate_excess_within_clients": duplicates_within_client,
        "duplicate_excess_across_clients": total - invalid - len(all_hashes) - duplicates_within_client,
        "source_train_missing_content_count": len(source_hashes - all_hashes),
        "unexpected_content_count": len(all_hashes - source_hashes),
        "digests": all_hashes,
    }


def audit(root: Path, *, source_only: bool = False, include_nested: bool = False) -> dict[str, Any]:
    root = root.resolve(strict=True)
    source_names = ("train", "val", "test")
    sources = {}
    for name in source_names:
        print(f"[dataset-audit] hashing and validating source {name}", flush=True)
        sources[name] = _scan(root / name)
    partitions = {}
    if not source_only:
        for name in PARTITIONS:
            if (root / name).is_dir():
                print(f"[dataset-audit] hashing and validating partition {name}", flush=True)
                partitions[name] = _partition(root, name, sources["train"]["digests"])

    nested = root / "chest_xray"
    nested_sources = {}
    if nested.is_dir() and include_nested:
        for name in source_names:
            if (nested / name).is_dir():
                print(f"[dataset-audit] hashing nested copy {name}", flush=True)
                nested_sources[name] = _scan(nested / name)

    overlap = {}
    for left, right in (("train", "val"), ("train", "test"), ("val", "test")):
        overlap[f"{left}_{right}_content_count"] = len(sources[left]["digests"] & sources[right]["digests"])

    public_partitions = {
        name: {key: value for key, value in report.items() if key != "digests"}
        for name, report in partitions.items()
    }
    return {
        "schema": "healchain-chestxray-content-audit-v1",
        "source_splits": {name: _safe_summary(scan) for name, scan in sources.items()},
        "source_split_content_overlap": overlap,
        "partitions": public_partitions,
        "nested_chest_xray_copy": {
            name: _safe_summary(scan) for name, scan in nested_sources.items()
        },
        "nested_copy_overlap_with_outer": {
            name: len(nested_sources[name]["digests"] & sources[name]["digests"])
            for name in nested_sources
        },
        "note": (
            "Content-level SHA-256 membership and Pillow decode validation; split files are not modified."
            if not source_only else
            "Source train/validation/test content hashed; partition copy content hashing was skipped and path-level partition audit is separate."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-only", action="store_true")
    parser.add_argument("--include-nested", action="store_true")
    args = parser.parse_args()
    report = audit(args.dataset_root, source_only=args.source_only, include_nested=args.include_nested)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(args.output.resolve()),
        "source_splits": report["source_splits"],
        "source_split_content_overlap": report["source_split_content_overlap"],
        "partition_summary": {
            name: {
                "clients": item["client_count"],
                "images": item["partition_image_count"],
                "missing_from_source_train": item["source_train_missing_content_count"],
                "unexpected_vs_source_train": item["unexpected_content_count"],
                "invalid": item["invalid_image_count"],
                "duplicates_across_clients": item["duplicate_excess_across_clients"],
            }
            for name, item in report["partitions"].items()
        },
        "nested_copy_overlap_with_outer": report["nested_copy_overlap_with_outer"],
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
