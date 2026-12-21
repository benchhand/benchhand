# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m storage_run --record-copy <folder>``: run the storage services on a copy of a record and check
each step's outcome."""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from .chain import STAND_IN_STEPS, chain_steps
from .collection import run_collection
from .run import Run, Step, WorkFolderRefused, run


def render_step(step: Step) -> str:
    mark = "ok" if step.expected else "UNEXPECTED"
    return f"{step.name}: {mark} in {step.seconds:.3f} s: {step.outcome}"


def render_call(result: Run) -> list[str]:
    """One line per call through the chain: the tool, status, verdict and finding codes, never a value."""
    return [
        f"{call.step}: {call.tool} status {call.status}, verdict {call.verdict}, "
        f"findings {', '.join(call.finding_codes) or 'none'}, valid {call.valid}"
        f"{f', job {call.job_id}' if call.job_id else ''}"
        for call in result.calls
    ]


def resolve_record(record: Path, *, through_chain: bool, convert: bool) -> tuple[Path, bool]:
    """The record folder and whether to convert it. With `--through-chain`, a project folder that holds a prototype
    `hw/` and no `product.yaml` of its own is read as that prototype record, and converted."""
    if (
        through_chain
        and (record / "hw" / "product.yaml").is_file()
        and not (record / "product.yaml").is_file()
    ):
        return record / "hw", True
    return record, convert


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
    if any(call.step in STAND_IN_STEPS for call in result.calls):
        lines.append(
            "the seal calls after the shipped-stage-check call ran under a stand-in stage check (bhn-ibwg)"
        )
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
        "--through-chain",
        action="store_true",
        help="after the setup, call version.parts and version.seal through the chain, the seal in the call and as a job",
    )
    parser.add_argument(
        "--collect",
        action="store_true",
        help="run the collection gate instead of the Phase 2 steps: seal, collect, seal again, collect again "
        "(not with --through-chain)",
    )
    arguments = parser.parse_args(argv)
    if arguments.collect and arguments.through_chain:
        parser.error("--collect and --through-chain are different runs: give one")
    record, convert = resolve_record(
        arguments.record_copy, through_chain=arguments.through_chain, convert=arguments.convert_prototype
    )
    work = arguments.work or Path(tempfile.mkdtemp(prefix="storage-run-")) / "work"
    print(f"work folder: {work}")
    try:
        if arguments.collect:
            result = run_collection(
                record, work, convert_record=convert, report=lambda step: print(render_step(step), flush=True)
            )
        else:
            result = run(
                record,
                work,
                convert_record=convert,
                report=lambda step: print(render_step(step), flush=True),
                steps=chain_steps() if arguments.through_chain else None,
            )
    except WorkFolderRefused as refused:
        parser.error(str(refused))
    for line in render_call(result):
        print(line)
    print(summary(result))
    if arguments.collect:
        print("no borrowed-part roots: part sourcing isn't built (bhn-t5xe)")
    return 1 if result.stopped_at else 0
