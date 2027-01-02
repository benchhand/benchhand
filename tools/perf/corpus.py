# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The performance corpus (bead bhn-zgpoc): the synthetic projects of ``tests/fixtures/perf/``, each a small real
benchhand project that builds on the real kernels, and the table of the tools and stages each exercises.

Each project folder holds a ``perf.toml`` beside the record's files (or names another fixture as its ``project``, as
``threaded`` names ``threaded-fdm``). Its ``[perf]`` table lists the MCP tools it calls, the flow stages it moves
through, the build stages its build reports and the checks its build runs. Its ``[[steps]]`` are the calls of one
scripted run, in the shape of a journey's ``steps.yaml`` (``journeys/steps.schema.json``), after the opening that
every run shares: ``project.open`` with ``init`` and the adoption of the run's new repository (:data:`OPENING`).

:func:`journey` makes the run a journey for ``release_eval.journey_run``: the copy in a new git repository, the
checkout's wheelhouse and ``benchhand mcp`` behind the relay. The call of ``jobs.result`` a step marks with
``stages = true`` gets an oracle for each listed build stage, on the stages its envelope reports, and one for each
listed check, on the build's ``checks.json``, so a run that didn't do what its manifest says fails.

``python tools/perf/corpus.py coverage`` writes ``tests/fixtures/perf/COVERAGE.md``, the tool and stage against
project table; ``--check`` says whether the file is current. The table measures nothing: times come from a run
(``tests/test_perf_corpus.py``) or the wall-time benchmarks, never from here."""

from __future__ import annotations

import argparse
import copy
import json
import os
import pwd
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS = REPO_ROOT / "tests" / "fixtures" / "perf"
COVERAGE = CORPUS / "COVERAGE.md"
MANIFEST = "perf.toml"
EXCEPTIONS = CORPUS / "exceptions.toml"
"""The tools and build stages no project exercises, each with why."""
LISTS = ("tools", "flow_stages", "build_stages", "checks")
"""The lists of a manifest's ``[perf]`` table, each of names, in the order the coverage table shows them."""
STAGES_POINTER = "/payload/result/payload/stages"
"""Where ``jobs.result`` of a build job holds the stages the build reported."""
OPENING: list[dict[str, Any]] = [
    {
        "id": "open",
        "calls": [
            {
                "tool": "project.open",
                "arguments": {"folder": "${project}", "init": True},
                "bind": {"init_confirmation": "/next_actions/0/arguments/init_confirmation"},
                "oracle": [{"event": {"status": "refused", "finding": {"code": "project.init_unconfirmed"}}}],
            },
            {
                "tool": "project.open",
                "arguments": {
                    "folder": "${project}",
                    "init": True,
                    "adopt_repository": True,
                    "init_confirmation": "${init_confirmation}",
                },
                "oracle": [{"event": {"status": "ok"}}],
            },
        ],
    }
]
"""The steps every run starts with: the copy opened with ``init``, confirmed, in the run's new repository."""


@dataclass(frozen=True)
class Project:
    """One corpus project: its name, its manifest's lists and steps, and the fixture its record is read from."""

    name: str
    title: str
    project: str
    lists: Mapping[str, tuple[str, ...]]
    steps: Sequence[Mapping[str, Any]]

    @property
    def folder(self) -> Path:
        return CORPUS / self.name

    def called(self) -> set[str]:
        """Every tool a run of this project calls: the opening's, its steps' and ``jobs.status``, which a
        ``wait_job`` polls."""
        found: set[str] = set()
        for step in [*OPENING, *self.steps]:
            for call in step["calls"]:
                found.add(call["tool"])
                if "wait_job" in call:
                    found.add("jobs.status")
        return found


def load(name: str) -> Project:
    """The project ``name`` of the corpus, from its ``perf.toml``."""
    data = tomllib.loads((CORPUS / name / MANIFEST).read_text(encoding="utf-8"))
    perf = data["perf"]
    return Project(
        name=name,
        title=perf["title"],
        project=perf.get("project", f"perf/{name}"),
        lists={key: tuple(perf.get(key, ())) for key in LISTS},
        steps=data.get("steps", []),
    )


def names() -> list[str]:
    """The corpus's projects, by folder name."""
    return sorted(path.parent.name for path in CORPUS.glob(f"*/{MANIFEST}"))


def _checked_call(call: Mapping[str, Any], project: Project) -> dict[str, Any]:
    """``call`` as the journey runner takes it: a ``jobs.result`` marked ``stages`` gets an oracle for each build
    stage its manifest lists, on the stages its envelope reports, and one for each listed check, on the
    ``checks.json`` of the job its ``job_id`` names."""
    made = {key: value for key, value in call.items() if key != "stages"}
    if not call.get("stages"):
        return made
    made["oracle"] = [
        *made["oracle"],
        {
            "event": {
                "status": "ok",
                "where": [
                    {"pointer": STAGES_POINTER, "has": {"stage": stage}}
                    for stage in project.lists["build_stages"]
                ],
            }
        },
        *(
            {
                "record": {
                    "glob": f".benchhand/tmp/job-{call['arguments']['job_id']}/checks.json",
                    "where": [{"pointer": "/checks", "has": {"check": check}}],
                }
            }
            for check in project.lists["checks"]
        ),
    ]
    return made


def steps(project: Project) -> dict[str, Any]:
    """The run of ``project`` as a journey's ``steps.yaml`` document: the opening, then its own steps."""
    return {
        "journey": f"perf-{project.name}",
        "project": project.project,
        "steps": [
            {"id": step["id"], "calls": [_checked_call(call, project) for call in step["calls"]]}
            for step in copy.deepcopy([*OPENING, *project.steps])
        ],
    }


def journey(project: Project) -> Any:
    """The run of ``project`` as a ``release_eval`` journey, which ``journey_run.run_journey`` runs."""
    from release_eval.journeys import Journey

    document = steps(project)
    return Journey(
        id=document["journey"],
        folder=project.folder,
        version="1",
        step_ids=tuple(step["id"] for step in document["steps"]),
        steps=document,
    )


def _row(label: str, projects: Sequence[Project], key: str, why: Mapping[str, str]) -> str:
    cells = ["x" if label in project.lists[key] else "" for project in projects]
    return f"| `{label}` | {' | '.join(cells)} | {why.get(label, '')} |"


def exceptions() -> dict[str, dict[str, str]]:
    """``exceptions.toml``: each tool and build stage no project exercises, with why."""
    data = tomllib.loads(EXCEPTIONS.read_text(encoding="utf-8"))
    return {key: dict(data.get(key, {})) for key in ("tools", "build_stages")}


def coverage(projects: Sequence[Project], registry: Sequence[str], build_stages: Sequence[str]) -> str:
    """The Markdown table of ``COVERAGE.md``: each registry tool, flow stage, build stage and check against each
    project, and for a tool or build stage no project lists, why (``exceptions.toml``)."""
    header = ["# Performance corpus coverage", ""]
    header.append(
        "Generated by `python tools/perf/corpus.py coverage` from each project's `perf.toml`. Don't edit."
    )
    head = f"| | {' | '.join(project.name for project in projects)} | Not exercised because |"
    rule = f"|---|{'---|' * (len(projects) + 1)}"
    why = exceptions()
    sections = [
        ("Tools", "tools", sorted(registry)),
        ("Flow stages", "flow_stages", _listed(projects, "flow_stages")),
        ("Build stages", "build_stages", list(build_stages)),
        ("Checks", "checks", _listed(projects, "checks")),
    ]
    lines = header
    for title, key, labels in sections:
        lines += [
            "",
            f"## {title}",
            "",
            head,
            rule,
            *(_row(label, projects, key, why.get(key, {})) for label in labels),
        ]
    return "\n".join(lines) + "\n"


def _listed(projects: Sequence[Project], key: str) -> list[str]:
    seen: list[str] = []
    for project in projects:
        seen += [label for label in project.lists[key] if label not in seen]
    return seen


def data_home() -> str:
    """The user's data home, where ``env.setup`` keeps the managed FreeCAD (``benchhand/freecad``), whose gmsh and
    CalculiX a run's FEA and topology need: ``XDG_DATA_HOME``, else ``.local/share`` of the user's own home, read from
    the password database, since a test's private ``HOME`` holds no FreeCAD."""
    return os.environ.get("XDG_DATA_HOME") or str(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local" / "share")


def registry_tools() -> list[str]:
    """The MCP tools of the published registry, ``benchhand_contracts``' ``tools/registry.json``."""
    registry = resources.files("benchhand_contracts") / "tools" / "registry.json"
    return [
        entry["descriptor"]["name"] for entry in json.loads(registry.read_text(encoding="utf-8"))["tools"]
    ]


def stage_names() -> list[str]:
    """The build stages ``BuildStageName`` names, in its order."""
    from benchhand_contracts.models.model.build_schema import BuildStageName

    return [stage.value for stage in BuildStageName]


def table() -> str:
    return coverage([load(name) for name in names()], registry_tools(), stage_names())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The performance corpus's coverage table.")
    commands = parser.add_subparsers(dest="command", required=True)
    written = commands.add_parser("coverage", help=f"write {COVERAGE.relative_to(REPO_ROOT)}")
    written.add_argument("--check", action="store_true", help="only say whether the file is current")
    arguments = parser.parse_args(argv)
    wanted = table()
    if arguments.check:
        current = COVERAGE.is_file() and COVERAGE.read_text(encoding="utf-8") == wanted
        if not current:
            print(f"{COVERAGE.relative_to(REPO_ROOT)} is stale: run python tools/perf/corpus.py coverage")
        return 0 if current else 1
    COVERAGE.write_text(wanted, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
