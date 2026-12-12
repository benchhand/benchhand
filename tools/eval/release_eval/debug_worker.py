# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The debug-entry worker of the fuzz targets (spec 017 research R2): a long-lived child that serves one call per
stdin line through the in-process chain on surface ``debug``, so F1 and F2 judge each call from outside its
process.

The harness runs this file by its path with the candidate's interpreter, with ``PYTHONPATH`` cleared, so it imports
only benchhand and the standard library. Until spec 014's ``bound_registry()`` lands, the chain is the one
``benchhand.cli.edge.build_edge`` builds over ``build_chain``, with its context's surface set to ``debug`` (lead
ruling on bhn-ma9cz). The user configuration folder is the worker's ``--user-config`` folder in scratch, never the
host's.

Each request is one JSON object per line, and each reply one JSON line:

- ``{"op": "list", "project": <folder>}``: the tool names offered on ``debug``, as ``{"offered": [...]}``;
- ``{"op": "call", "project": <folder>, "tool": <name>, "arguments": <JSON text>}``: the call's envelope, as
  ``{"envelope": {...}}``; the argument text goes to the chain byte for byte;
- ``{"op": "validate", "project": <folder>}``: record validation's findings, as ``{"findings": [...]}``.

An uncaught exception ends the worker with its traceback on stderr, which O1 reads, and the harness starts a fresh
one."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

import benchhand
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand.flags import file_provider
from benchhand_core.middleware import Surface
from benchhand_core.record.validate import validate


def _host(project: Path, user_config: Path) -> Host:
    return Host(
        cwd=project,
        user_config_dir=user_config,
        home=None,
        package_dir=Path(benchhand.__file__).parent,
        flag_provider=file_provider,
    )


def _reply(request: dict, edges: dict[Path, Edge], user_config: Path) -> dict:
    project = Path(request["project"])
    if request["op"] == "validate":
        return {
            "findings": [finding.model_dump(mode="json", exclude_none=True) for finding in validate(project)]
        }
    edge = edges.get(project)
    if edge is None:
        edge = edges[project] = build_edge(project, _host(project, user_config))
    if request["op"] == "list":
        return {"offered": sorted(edge.registry.view(Surface.debug))}
    context = dataclasses.replace(edge.context(), surface=Surface.debug)
    envelope = edge.chain.call(request["tool"], request["arguments"].encode("utf-8"), context)
    return {"envelope": envelope.to_wire()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-config", type=Path, required=True)
    user_config = parser.parse_args().user_config
    edges: dict[Path, Edge] = {}
    for line in sys.stdin:
        sys.stdout.write(json.dumps(_reply(json.loads(line), edges, user_config)) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
