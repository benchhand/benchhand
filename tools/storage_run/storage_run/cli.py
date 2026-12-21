# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m storage_run --record-copy <folder>``: run the storage services on a copy of a record and check
each step's outcome."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from .collection import run_collection
from .run import Run, Step, WorkFolderRefused, run


def render_step(step: Step) -> str:
    mark = "ok" if step.expected else "UNEXPECTED"
    return f"{step.name}: {mark} in {step.seconds:.3f} s: {step.outcome}"


def summary(result: Run) -> str:
    stopped = result.stopped_at
    lines = [
        f"stopped at {stopped}: its outcome is not the expected one"
        if stopped
        else f"all {len(result.steps)} steps gave the expected outcome"
    ]
    if result.conversion_refused:
        lines.append(f"the record was converted under a migrate refusal: {result.conversion_refused}")
    lines.append("the staged build was written by the staged-build writer, not by a kernel")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="storage_run", description=__doc__)
    parser.add_argument(
        "--record-copy", type=Path, required=True, help="a copy of a record folder, copied again as design/"
    )
    parser.add_argument(
        "--work",
        type=Path,
        help="a folder that doesn't exist yet and isn't inside the record copy, for the repository and its clone",
    )
    parser.add_argument(
        "--convert-prototype",
        action="store_true",
        help="convert a prototype hw/ record with migrate's dry-run changes, even under a migrate refusal",
    )
    parser.add_argument(
        "--collect",
        action="store_true",
        help="run the collection gate instead of the Phase 2 steps: seal, collect, seal again, collect again",
    )
    arguments = parser.parse_args(argv)
    work = arguments.work or Path(tempfile.mkdtemp(prefix="storage-run-")) / "work"
    print(f"work folder: {work}")
    runner = run_collection if arguments.collect else run
    try:
        result = runner(
            arguments.record_copy,
            work,
            convert_record=arguments.convert_prototype,
            report=lambda step: print(render_step(step), flush=True),
        )
    except WorkFolderRefused as refused:
        parser.error(str(refused))
    print(summary(result))
    if arguments.collect:
        print("no borrowed-part roots: part sourcing isn't built (bhn-t5xe)")
    return 1 if result.stopped_at else 0
