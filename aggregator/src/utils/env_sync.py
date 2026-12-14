"""Explicit task-key snapshot export utilities.

Runtime tasks consume immutable TaskConfiguration objects. This module no
longer reads or writes task-specific process environment or shared ``.env``
files. Operators may explicitly export public task-key metadata to a chosen
JSON path for diagnostics; runtime startup never invokes that operation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping


def export_public_task_key_snapshot(
    task_id: str,
    task_public_keys: Mapping[str, object],
    destination: str | Path,
) -> Path:
    """Write public key metadata to an explicitly selected diagnostic file."""
    if not task_id or task_public_keys.get("taskID") != task_id:
        raise ValueError("Task-key snapshot metadata does not match task ID")
    snapshot = {
        "taskID": task_id,
        "aggregatorAddress": task_public_keys.get("aggregatorAddress"),
        "aggregatorPublicKey": task_public_keys.get("aggregatorPublicKey"),
        "tpPublicKey": task_public_keys.get("tpPublicKey"),
    }
    target = Path(destination)
    target.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    return target

