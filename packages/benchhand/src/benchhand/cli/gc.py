# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand gc`` (design-v8.7 §9 Ownership; M3.10, M5.2; bead bhn-4u4ii) [C-07, RI-8].

The command runs the admin tool ``gc.collect`` through the chain, on the project folder ``--project DIR`` names, or
the working directory, and prints its envelope through ``print_envelope``. No MCP tool sweeps the store: cleanup is
the user's. The tool holds the work; the command only parses its arguments."""

from __future__ import annotations

import json
import os
from pathlib import Path

import typer
from benchhand_contracts import Envelope

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

TOOL = "gc.collect"


def _show(envelope: Envelope) -> str:
    """What the sweep removed, by area, as whole lines."""
    counts = envelope.payload
    if not isinstance(counts, dict):
        return ""
    cache = [f"evicted {counts['cache_evicted']} part-cache entries"]
    if counts["cache_swept"]:
        cache.append(f"swept {counts['cache_swept']} left-over cache folders")
    if counts["cache_failed"]:
        cache.append(f"couldn't remove {counts['cache_failed']} cache folders")
    cache.append(f"evicted {counts['results_evicted']} result-cache entries")
    if counts["results_swept"]:
        cache.append(f"swept {counts['results_swept']} left-over result-cache folders")
    if counts["results_failed"]:
        cache.append(f"couldn't remove {counts['results_failed']} result-cache folders")
    large = f"moved {counts['large_quarantined']} large files to the quarantine, deleted {counts['large_deleted']}"
    if counts["large_restored"]:
        large += f", put back {counts['large_restored']}"
    return (
        f"{large}, and removed {counts['pins_removed']} stale pins\n"
        f"cleared {counts['worktrees_cleared']} gone worktrees\n" + ", ".join(cache) + "\n"
    )


def gc(
    ctx: typer.Context,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Clear the project's local store of what nothing names.

    Removes the state of gone worktrees, the pins of jobs that are gone, and the part-cache entries past the newest
    5 of each part number. A large file that no build and no live job names and that was last written over 24 hours
    ago is moved to <git dir>/benchhand/<project id>/large/.gc-trash/, where a build still reads it, and deleted by
    a gc a day later unless something names it again. It reads every root before it deletes anything: a root it
    can't read stops it with gc.root_unreadable and nothing is deleted. A live job's folder, .benchhand/recovered/,
    a pending release and a kept build's folder are never touched. Prints what it did."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    folder = Path(os.path.realpath(project if project is not None else Path.cwd()))
    envelope = edge.call(TOOL, json.dumps({"folder": str(folder)}).encode())
    raise typer.Exit(print_envelope(envelope, command="gc", as_json=json_output, home=edge.home, show=_show))
