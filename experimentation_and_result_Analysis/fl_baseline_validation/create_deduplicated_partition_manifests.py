"""Create separate, content-deduplicated ChestXRay partition manifests.

Existing partition directories are never modified and image files are not
copied. Manifests reference source-train paths and preserve the project split
algorithms/seeds while treating byte-identical images as one sample.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experimentation_and_result_Analysis"))
from dataset_split_utils import (  # noqa: E402
    DatasetSample,
    label_skew_non_iid_split,
    stratified_iid_split,
)


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _samples_by_unique_content(train_root: Path) -> tuple[list[DatasetSample], dict[str, str], dict[str, int]]:
    by_digest: dict[str, DatasetSample] = {}
    digest_labels: dict[str, str] = {}
    raw_class_counts: Counter[str] = Counter()
    for path in sorted(train_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".jpeg", ".jpg", ".png"}:
            continue
        if "__MACOSX" in path.parts:
            continue
        label = path.parent.name
        raw_class_counts[label] += 1
        digest = _hash_file(path)
        prior_label = digest_labels.get(digest)
        if prior_label is not None and prior_label != label:
            raise ValueError("Byte-identical source images have conflicting class labels")
        digest_labels[digest] = label
        if digest not in by_digest:
            by_digest[digest] = DatasetSample(
                source_path=path,
                target_relative_path=path.relative_to(train_root),
                label_key=label,
                label_value=label,
            )
    samples = [by_digest[key] for key in sorted(by_digest)]
    unique_class_counts = dict(sorted(Counter(item.label_key for item in samples).items()))
    return samples, digest_labels, {
        "raw_file_count": sum(raw_class_counts.values()),
        "unique_content_count": len(samples),
        "duplicate_excess_count": sum(raw_class_counts.values()) - len(samples),
        "raw_class_counts": dict(sorted(raw_class_counts.items())),
        "unique_content_class_counts": unique_class_counts,
    }


def _client_manifest(splits: list[list[DatasetSample]], train_root: Path, seed: int) -> dict[str, Any]:
    clients = []
    all_paths: set[str] = set()
    for index, samples in enumerate(splits, start=1):
        entries = []
        counts: Counter[str] = Counter()
        for sample in samples:
            relative = sample.source_path.relative_to(train_root).as_posix()
            if relative in all_paths:
                raise AssertionError("A source file was assigned to multiple clients")
            all_paths.add(relative)
            entries.append({
                "source_train_path": relative,
                "class": sample.label_key,
                "content_sha256": _hash_file(sample.source_path),
            })
            counts[sample.label_key] += 1
        clients.append({
            "client": f"client_{index:02d}",
            "sample_count": len(entries),
            "class_counts": dict(sorted(counts.items())),
            "samples": entries,
        })
    return {
        "seed": seed,
        "client_count": len(clients),
        "sample_count": len(all_paths),
        "clients": clients,
    }


def create_manifests(dataset_root: Path, output_dir: Path, seed: int = 42) -> dict[str, Any]:
    dataset_root = dataset_root.resolve(strict=True)
    train_root = dataset_root / "train"
    if not train_root.is_dir():
        raise FileNotFoundError("Dataset root has no train split")
    samples, _, unique_summary = _samples_by_unique_content(train_root)

    definitions = {
        "iid_3_clients": (3, lambda n: stratified_iid_split(samples, n, seed), "stratified_iid"),
        "iid_5_clients": (5, lambda n: stratified_iid_split(samples, n, seed), "stratified_iid"),
        "non_iid_3_clients": (3, lambda n: label_skew_non_iid_split(samples, n, seed, 0.8), "label_skew_non_iid"),
        "non_iid_5_clients": (5, lambda n: label_skew_non_iid_split(samples, n, seed, 0.8), "label_skew_non_iid"),
    }
    output_dir.mkdir(parents=True, exist_ok=False)
    reports = {}
    for name, (client_count, split_fn, split_type) in definitions.items():
        split = split_fn(client_count)
        manifest = {
            "schema": "healchain-deduplicated-partition-manifest-v1",
            "source_split": "train",
            "deduplication": "SHA-256 of original image file bytes; one lexicographically first relative path per digest",
            "split_type": split_type,
            "strategy": (
                "Existing deterministic project stratified IID algorithm"
                if split_type == "stratified_iid"
                else "Existing deterministic project label-skew algorithm, dominant_fraction=0.8"
            ),
            "source_data": unique_summary,
            **_client_manifest(split, train_root, seed),
        }
        path = output_dir / f"{name}.json"
        path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        reports[name] = {
            "path": str(path.resolve()),
            "client_count": client_count,
            "sample_count": manifest["sample_count"],
            "client_class_counts": [client["class_counts"] for client in manifest["clients"]],
        }
    return {"unique_source_summary": unique_summary, "manifests": reports}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-root", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    result = create_manifests(args.dataset_root, args.output_dir)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
