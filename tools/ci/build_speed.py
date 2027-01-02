# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Build speed per candidate: one build's stage times as a JSON record, and two records compared (bead bhn-7tkbu).

The heavy tier's lamp-fdm-full journey (``tests/test_acceptance_journey.py``) writes the record of its one build to
the file ``BENCHHAND_BUILD_SPEED`` names, and CI uploads it. The record holds the payload's ``stages`` (bead
bhn-u5t3d) as the build reported them, the build's top-level stages summed by name, and the runner beside them: its
platform, its CPU count and its load average before and after the build, since a loaded runner slows every stage. It
is a measurement, never a gate: nothing here fails on time (owner's rule, no wall-clock ceilings in tests).

``python tools/ci/build_speed.py compare OLD NEW`` prints a Markdown table of the top-level stages of two records, the
previous candidate's and this one's, for the candidate's release notes and a speed PR's before-and-after table.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path
from typing import Any

__all__ = ["VARIABLE", "compare", "load", "record", "runner", "write"]

VARIABLE = "BENCHHAND_BUILD_SPEED"
"""The file a run writes its record to; unset, the record is only checked."""
SCHEMA = 1
TOP_LEVEL = (
    "parts",
    "process",
    "plates",
    "assemble",
    "checks",
    "fea",
    "export",
    "drawings",
    "finish",
    "attach",
)
"""The build's top-level stages, in the order it runs them (``benchhand_core.kernel.stage_times.BUILD_STAGES``)."""


def runner() -> dict[str, Any]:
    """The runner the build ran on: its platform, CPU count and 1, 5 and 15-minute load, where the OS gives one."""
    load: list[float] | None
    try:
        load = [round(each, 2) for each in os.getloadavg()]
    except OSError:
        load = None
    return {"platform": platform.platform(), "cpus": os.cpu_count(), "load": load}


def record(
    stages: list[dict[str, Any]],
    *,
    fixture: str,
    candidate: str,
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """The record of one build: its ``stages`` as the payload lists them, the top-level ones summed by name, and the
    runner ``before`` and ``after`` it."""
    totals: dict[str, float] = {}
    for stage in stages:
        if stage["stage"] in TOP_LEVEL:
            totals[stage["stage"]] = round(totals.get(stage["stage"], 0.0) + stage["seconds"], 3)
    ends = [stage["offset_s"] + stage["seconds"] for stage in stages]
    return {
        "schema": SCHEMA,
        "fixture": fixture,
        "candidate": candidate,
        "runner": {"before": before, "after": after},
        "total_s": round(max(ends, default=0.0), 3),
        "top_level": {name: totals[name] for name in TOP_LEVEL if name in totals},
        "stages": stages,
    }


def write(path: Path, kept: dict[str, Any]) -> None:
    """Write ``kept`` to ``path``, whole or not at all: a crash leaves the previous file or none."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.partial")
    partial.write_text(json.dumps(kept, indent=1) + "\n", encoding="utf-8")
    partial.replace(path)


def load(path: Path) -> dict[str, Any]:
    """A record written by ``write``."""
    kept = json.loads(path.read_text(encoding="utf-8"))
    if kept.get("schema") != SCHEMA:
        raise ValueError(f"{path}: not a build speed record of schema {SCHEMA}")
    return kept


def _cell(seconds: float | None) -> str:
    return "" if seconds is None else f"{seconds:.1f}"


def _change(old: float | None, new: float | None) -> str:
    if old is None or new is None:
        return ""
    return f"{new - old:+.1f}"


def _load(kept: dict[str, Any]) -> str:
    load = kept["runner"]["before"].get("load")
    return "unknown" if load is None else "/".join(f"{each:g}" for each in load)


def compare(old: dict[str, Any], new: dict[str, Any], labels: tuple[str, str] | None = None) -> str:
    """A Markdown table of the top-level stages of ``old`` and ``new``, in seconds, with the change and each
    record's runner; its columns are named by ``labels``, by default each record's candidate."""
    names = [name for name in TOP_LEVEL if name in old["top_level"] or name in new["top_level"]]
    first, second = labels or (old["candidate"], new["candidate"])
    rows = [
        f"| Stage | {first} | {second} | Change |",
        "|-------|------:|------:|-------:|",
    ]
    for name in names:
        before, after = old["top_level"].get(name), new["top_level"].get(name)
        rows.append(f"| {name} | {_cell(before)} | {_cell(after)} | {_change(before, after)} |")
    rows.append(
        f"| **total** | **{_cell(old['total_s'])}** | **{_cell(new['total_s'])}** | "
        f"**{_change(old['total_s'], new['total_s'])}** |"
    )
    rows.append("")
    for label, kept in ((first, old), (second, new)):
        host = kept["runner"]["before"]
        rows.append(
            f"- {label}: {host['cpus']} CPUs, load {_load(kept)} at the start, {host['platform']}"
        )
    return "\n".join(rows) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build speed records of the heavy tier's lamp-fdm-full build."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    compared = commands.add_parser("compare", help="a Markdown table of two records' top-level stages")
    compared.add_argument("old", type=Path)
    compared.add_argument("new", type=Path)
    compared.add_argument("--labels", nargs=2, metavar=("OLD", "NEW"), help="the columns' names")
    arguments = parser.parse_args(argv)
    labels = tuple(arguments.labels) if arguments.labels else None
    sys.stdout.write(compare(load(arguments.old), load(arguments.new), labels))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
