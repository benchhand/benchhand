# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""tools/catalogue: the capability catalogue's checks, its coverage of the prototype, and its page."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from capability_catalogue import checks
from capability_catalogue.catalogue import Catalogue, CatalogueError, load_catalogue
from capability_catalogue.checks import (
    _references,
    check_catalogue,
    check_registry,
    cli_named,
    pointer_problem,
    tool_named,
)
from capability_catalogue.cli import CATALOGUE_FILE, OUTPUT_FILE, REPO_ROOT, run
from capability_catalogue.coverage import check_prototype_commands
from capability_catalogue.render import render_page
from mermaid_render import mermaid_blocks, needs_mermaid, render_markdown

BASE = "https://benchhand.dev/contracts/"


def _catalogue() -> dict[str, Any]:
    """A small catalogue whose every reference resolves in this repository."""
    return {
        "contract_base": BASE,
        "doc_corrections": [],
        "open_questions": [
            {
                "id": "q",
                "question": "Which?",
                "origin": "existing",
                "pointers": ["docs/design-plan.md#12-build-api-d7"],
                "blocking": True,
                "owner": "project-owner",
                "decision_needed": "Which one.",
            }
        ],
        "capabilities": [
            {
                "id": "jobs",
                "title": "Jobs",
                "purpose": "Run jobs.",
                "layer": "core",
                "container": "containers.md:jobService",
                "phase": 1,
                "status": "built",
                "scope": "baseline",
                "evidence": ["packages/benchhand-core/src/benchhand_core/jobs/service.py"],
                "owner": ["packages/benchhand-core"],
                "contracts": ["jobs/job.schema.json#/$defs/JobHandle"],
                "prototype": ["skills/cad-flow/scripts/process_lifecycle.py"],
                "adrs": [4],
            },
            {
                "id": "build",
                "title": "Build",
                "purpose": "Build a version.",
                "layer": "providers",
                "container": "containers.md:kernels",
                "phase": 4,
                "status": "planned",
                "scope": "baseline",
                "source": {"kind": "plan", "ref": "docs/design-plan.md#12-build-api-d7"},
                "owner": ["providers/kernel-cadquery"],
                "prototype": ["skills/cad-model/scripts/cad_model.py"],
                "depends_on": ["jobs"],
                "open_questions": ["q"],
                "adrs": [7],
            },
        ],
        "tools": [
            {
                "name": "model.build",
                "capability": "build",
                "access": "write",
                "input": "not yet defined",
                "output": "not yet defined",
                "envelope": "sync-or-job",
                "gate": "none",
                "phase": 4,
                "status": "planned",
                "source": {"kind": "plan", "ref": "docs/design-plan.md#12-build-api-d7"},
                "replaces": ["cad_model.py run"],
            },
            {
                "name": "jobs.status",
                "capability": "jobs",
                "access": "read",
                "input": "not yet defined",
                "output": "jobs/job.schema.json",
                "envelope": "sync",
                "gate": "none",
                "phase": 3,
                "status": "planned",
                "source": {"kind": "contract", "ref": "contracts/jobs/tools.tsp#jobsStatusTool"},
            },
        ],
        "cli": [
            {
                "name": "record migrate",
                "capability": "jobs",
                "status": "built",
                "evidence": ["packages/benchhand/src/benchhand/cli/app.py"],
                "phase": 1,
                "access": "write",
                "role": "admin",
                "source": {
                    "kind": "code",
                    "ref": "packages/benchhand/src/benchhand/cli/app.py#app",
                },
            }
        ],
        "prototype_commands": [
            {
                "command": "cad_model.py run",
                "path": "skills/cad-model/scripts/cad_model.py",
                "capability": "build",
            },
            {
                "command": "process_lifecycle.py strays",
                "path": "skills/cad-flow/scripts/process_lifecycle.py",
                "capability": None,
            },
        ],
    }


FIXTURE_REGISTRY = str(Path(__file__).parent / "fixtures" / "catalogue" / "registry.json")
"""A registry with no descriptors, which agrees with `_catalogue()`: it has no built tool and no admin command
named by a descriptor. The small catalogues are checked against it, not the live registry, which grows."""


def _problems(data: dict[str, Any]) -> list[str]:
    return check_catalogue(Catalogue(data), REPO_ROOT, FIXTURE_REGISTRY)


def _surface(**fields: Any) -> dict[str, Any]:
    """An MCP surface of the jobs capability, named on the plan's long-jobs line."""
    surface = {
        "resources": ["jobs://"],
        "phase": 3,
        "sources": [{"kind": "plan", "ref": "docs/design-plan.md#12-build-api-d7"}],
    }
    return {**surface, "baseline": ["jobs.status"], **fields}


FLOW = "docs/contract/flow.md"
TRANSITION = f"{FLOW}#decided-2026-11-27-one-transition-tool"


def test_a_contract_source_cited_by_heading_anchor_is_named_in_that_section() -> None:
    data = _catalogue()
    data["tools"][1].update(name="flow.record_decision", source={"kind": "contract", "ref": TRANSITION})
    assert [p for p in _problems(data) if TRANSITION in p] == []


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        (f"{FLOW}#rule-lists", f"{FLOW}#rule-lists doesn't name flow.record_decision"),
        (f"{FLOW}#decided-2026-11-27", f"{FLOW} has no heading with the anchor #decided-2026-11-27"),
        (FLOW, f"its {FLOW} needs a path#anchor"),
    ],
)
def test_a_contract_source_cited_by_anchor_must_resolve_and_name_the_tool(ref: str, message: str) -> None:
    data = _catalogue()
    data["tools"][1].update(name="flow.record_decision", source={"kind": "contract", "ref": ref})
    assert any(message in problem for problem in _problems(data)), _problems(data)


@pytest.mark.parametrize(
    ("page", "anchor", "resolves"),
    [
        ("## [Scope](reference.md)\n", "scope", True),
        ("## [Scope](reference.md)\n", "scopereferencemd", False),
        ("# Real\n~~~\n## Hidden\n~~~\n", "hidden", False),
        ("# Gate-1\n## Gate\n## Gate\n", "gate-2", True),
        ("# Gate-1\n## Gate\n## Gate\n", "gate-3", False),
    ],
)
def test_a_pointer_anchor_resolves_as_github_renders_it(
    tmp_path: Path, page: str, anchor: str, resolves: bool
) -> None:
    (tmp_path / "page.md").write_text(page, encoding="utf-8")
    assert (pointer_problem(tmp_path, f"page.md#{anchor}") is None) is resolves


def test_a_symbol_pointer_resolves_to_a_name_in_its_file_and_a_line_pointer_does_not(tmp_path: Path) -> None:
    (tmp_path / "gate.py").write_text("class Gate:\n    def open(self): ...\n", encoding="utf-8")
    assert pointer_problem(tmp_path, "gate.py#Gate.open") is None
    assert (
        pointer_problem(tmp_path, "gate.py#Gate.close")
        == "gate.py#Gate.close: gate.py has no symbol Gate.close"
    )
    assert (
        pointer_problem(tmp_path, "gate.py:2")
        == "gate.py:2 is not a path or path#anchor (a pointer has no line number)"
    )
    assert pointer_problem(tmp_path, "gone.py#Gate") == "gone.py#Gate: no file gone.py"


def test_a_planned_capability_may_cite_a_heading_anchor() -> None:
    data = _catalogue()
    data["capabilities"][1]["source"]["ref"] = "docs/design-plan.md#12-build-api-d7"
    assert _problems(data) == []


def test_an_mcp_surface_without_a_baseline_tool_must_say_so_and_is_a_gap(tmp_path: Path) -> None:
    data = _catalogue()
    data["capabilities"][0]["mcp"] = _surface(baseline=[])
    path = tmp_path / "capabilities.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(CatalogueError) as raised:
        load_catalogue(path)
    assert "/capabilities/0/mcp: 'baseline_missing' is a required property" in raised.value.problems[0]
    data["capabilities"][0]["mcp"]["baseline_missing"] = "no tool lists the job resources."
    text = render_page(Catalogue(data))
    assert "| `jobs://` | – | – | **missing:** no tool lists the job resources. | P3 |" in text
    assert "### MCP surfaces with a missing baseline (1)\n\n- [jobs](#jobs): no tool lists" in text


def test_the_references_read_each_field_when_they_reach_it_not_when_the_item_starts() -> None:
    """The check yields as it goes, so a caller that consumes it step by step sees a field edited between steps."""
    data = _catalogue()
    jobs = data["capabilities"][0]
    jobs["mcp"] = ["missing-list"]
    references = _references(Catalogue(data))

    assert next(references).startswith("capability jobs names the MCP tool missing-list")
    jobs["mcp"] = _surface(baseline=["missing-baseline"])

    remaining = list(references)
    assert len(remaining) == 1
    assert remaining[0].startswith("capability jobs names the baseline tool missing-baseline")


def test_a_catalogue_whose_references_resolve_has_no_problems() -> None:
    assert _problems(_catalogue()) == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["capabilities"][1]["depends_on"].append("nowhere"), "build depends on nowhere"),
        (
            lambda d: d["tools"][0].update(capability="nowhere"),
            "tool model.build names the capability nowhere",
        ),
        (lambda d: d["tools"][0]["replaces"].append("gone.py"), "replaces the prototype command gone.py"),
        (lambda d: d["capabilities"][1].pop("open_questions"), "open question q is cited by nothing"),
        (lambda d: d["capabilities"][0].update(depends_on=["build"]), "cycle: jobs -> build -> jobs"),
        (
            lambda d: d["capabilities"][0].update(mcp=_surface(baseline=["jobs.list"])),
            "capability jobs names the baseline tool jobs.list",
        ),
        (lambda d: d["tools"].append(copy.deepcopy(d["tools"][1])), "tool jobs.status is listed 2 times"),
        (
            lambda d: d["capabilities"][0].update(no_tool_reason="x"),
            "has tools, so it takes no `no_tool_reason`",
        ),
    ],
)
def test_a_name_that_does_not_resolve_is_reported(change: Any, message: str) -> None:
    data = _catalogue()
    change(data)
    assert any(message in problem for problem in _problems(data)), _problems(data)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["capabilities"][0].update(evidence=["docs/nowhere.md"]), "no file docs/nowhere.md"),
        (lambda d: d["capabilities"][0].update(evidence=["../outside.md"]), "stays inside the repository"),
        (
            lambda d: d["capabilities"][0].update(contracts=["jobs/job.schema.json#/$defs/Nothing"]),
            "has no $defs/Nothing",
        ),
        (lambda d: d["tools"][1].update(output="jobs/gone.schema.json"), "is not a published contract"),
        (
            lambda d: d.update(contract_base="https://example.org/contracts/"),
            f"jobs/job.schema.json resolves to https://example.org/contracts/jobs/job.schema.json, "
            f"and the schema's $id is {BASE}jobs/job.schema.json",
        ),
        (lambda d: d["capabilities"][0].update(adrs=[999]), "there is no ADR-0999"),
        (
            lambda d: d["doc_corrections"].append(
                {
                    "pointer": "docs/gone.md#one",
                    "says": "x.",
                    "correction": "y.",
                    "settled_by": ["docs/design-plan.md#12-build-api-d7"],
                }
            ),
            "doc correction of docs/gone.md#one: docs/gone.md#one: no file docs/gone.md",
        ),
        (lambda d: d["capabilities"][0].update(container="containers.md:nothing"), "draws no node nothing"),
        (
            lambda d: d["capabilities"][0].update(owner=["packages/gone"]),
            "its owner packages/gone doesn't exist",
        ),
        (
            lambda d: d["capabilities"][1].update(prototype=["skills/cad-x/gone.py"]),
            "skills/cad-x/gone.py is not an entry of docs/architecture/reference-map.yaml",
        ),
        (
            lambda d: d["capabilities"][1].update(prototype=["skills/cad-flow/scripts/run.py"]),
            "capability build doesn't list skills/cad-model/scripts/cad_model.py",
        ),
    ],
)
def test_a_pointer_contract_or_path_that_does_not_resolve_is_reported(change: Any, message: str) -> None:
    data = _catalogue()
    change(data)
    assert any(message in problem for problem in _problems(data)), _problems(data)


@pytest.mark.parametrize(
    ("name", "line", "named"),
    [
        (
            "preview.list",
            "`preview.serve(kind, target)` hosts it. `preview.stop` and `preview.list` manage them.",
            True,
        ),
        (
            "model.section",
            "- **Inspect:** `model.measure`, `section`, `mass_props` and `interference`.",
            True,
        ),
        ("unrelated.list", "`preview.stop` and `preview.list` manage them.", False),
        (
            "unrelated.section",
            "- **Inspect:** `model.measure`, `section`, `mass_props` and `interference`.",
            False,
        ),
        ("model.section", "`section` is cut before `model.measure` runs.", False),
        (
            "model.section",
            "`model.measure` returns a value; the `section` field is optional.",
            False,
        ),
        ("jobs.status", "`jobs.statuses` lists them.", False),
    ],
)
def test_a_tool_source_line_names_the_tool_in_full_or_after_a_sibling_of_its_namespace(
    name: str, line: str, named: bool
) -> None:
    assert tool_named(name, line) is named


@pytest.mark.parametrize(
    ("name", "line", "named"),
    [
        ("record migrate", '@record.command("migrate")', True),
        ("mcp --http", "- `mcp [--http] [--project DIR]` starts the MCP server.", True),
        ("policy set", "- `policy get|set` changes the gate modes and records the DR.", True),
        ("rules compile", "mcp, serve, install, doctor, setup, policy, rules compile and debug call", True),
        ("policy set", "- `policy` changes the gate modes; set them at setup.", False),
        ("debug call", "debug calls", False),
    ],
)
def test_a_cli_source_line_names_the_command_words_in_order(name: str, line: str, named: bool) -> None:
    assert cli_named(name, line) is named


def test_a_schema_violation_is_reported_with_its_path(tmp_path: Path) -> None:
    data = _catalogue()
    data["capabilities"][0]["status"] = "done"
    del data["capabilities"][1]["open_questions"]
    del data["capabilities"][1]["source"]
    data["capabilities"][1]["phase"] = None
    del data["open_questions"][0]["owner"]
    path = tmp_path / "capabilities.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(CatalogueError) as raised:
        load_catalogue(path)
    text = "\n".join(raised.value.problems)
    assert "/capabilities/0/status: 'done' is not one of" in text
    assert "/capabilities/1: 'open_questions' is a required property" in text
    assert "/capabilities/1: 'source' is a required property" in text, (
        "a planned capability cites its plan line"
    )
    assert "/capabilities/1/phase: None is not of type 'integer'" in text, "a baseline capability has a phase"
    assert "/open_questions/0: 'owner' is a required property" in text, "a blocking question has an owner"


def _write_areas(folder: Path, **areas: dict[str, Any]) -> Path:
    """A catalogue folder: each keyword is an area file holding the named lists of `_catalogue()`."""
    folder.mkdir()
    for name, content in areas.items():
        (folder / f"{name}.yaml").write_text(yaml.safe_dump(content), encoding="utf-8")
    return folder


def _two_areas(tmp_path: Path, **extra: dict[str, Any]) -> Path:
    """`_catalogue()` split in two areas: `jobs` and `build`, each with its capability, tool and CLI command."""
    data = _catalogue()
    jobs, build = data["capabilities"]
    return _write_areas(
        tmp_path / "capabilities",
        base={"contract_base": BASE, "doc_corrections": [], "open_questions": data["open_questions"]},
        jobs={"capabilities": [jobs], "tools": [data["tools"][1]], "cli": data["cli"]},
        build={
            "capabilities": [build],
            "tools": [data["tools"][0]],
            "prototype_commands": data["prototype_commands"],
        },
        **extra,
    )


def test_a_catalogue_folder_merges_its_area_files_into_the_lists_of_one_file(tmp_path: Path) -> None:
    folder = _two_areas(tmp_path)

    merged = load_catalogue(folder)

    assert [item["id"] for item in merged.capabilities] == ["build", "jobs"]
    assert [item["name"] for item in merged.tools] == ["model.build", "jobs.status"]
    assert [item["name"] for item in merged.cli] == ["record migrate"]
    assert [item["command"] for item in merged.prototype_commands] == [
        "cad_model.py run",
        "process_lifecycle.py strays",
    ]
    assert [item["id"] for item in merged.open_questions] == ["q"]
    assert merged.data["contract_base"] == BASE


def test_an_order_file_puts_the_entries_it_lists_first_and_keeps_the_rest_in_file_order(
    tmp_path: Path,
) -> None:
    folder = _two_areas(
        tmp_path,
        _order={
            "capabilities": ["jobs", "retired-capability"],
            "prototype_commands": ["process_lifecycle.py strays"],
        },
    )

    merged = load_catalogue(folder)

    assert [item["id"] for item in merged.capabilities] == ["jobs", "build"]
    assert [item["command"] for item in merged.prototype_commands] == [
        "process_lifecycle.py strays",
        "cad_model.py run",
    ]
    assert [item["name"] for item in merged.tools] == ["model.build", "jobs.status"], (
        "tools are sorted on the page"
    )


def test_a_schema_violation_in_a_folder_names_the_file_and_the_entry_s_place_in_it(tmp_path: Path) -> None:
    """The entry is the first of `build.yaml` and, by `_order.yaml`, the second of the merged list."""
    folder = _two_areas(tmp_path, _order={"capabilities": ["jobs"]})
    broken = yaml.safe_load((folder / "build.yaml").read_text(encoding="utf-8"))
    broken["capabilities"][0]["status"] = "done"
    (folder / "build.yaml").write_text(yaml.safe_dump(broken), encoding="utf-8")

    with pytest.raises(CatalogueError) as raised:
        load_catalogue(folder)

    located = f"{folder / 'build.yaml'}: /capabilities/0/"
    assert all(problem.startswith(located) for problem in raised.value.problems)
    assert any("/status: 'done' is not one of" in problem for problem in raised.value.problems)


def test_a_folder_file_with_an_unknown_list_or_a_second_contract_base_is_refused(tmp_path: Path) -> None:
    folder = _two_areas(tmp_path, other={"contract_base": "https://example.test/", "toolz": []})

    with pytest.raises(CatalogueError) as raised:
        load_catalogue(folder)

    assert [problem.split(": /", 1)[1].split(":")[0] for problem in raised.value.problems] == [
        "contract_base",
        "toolz",
    ]


def _load(data: dict[str, Any], tmp_path: Path) -> Catalogue:
    path = tmp_path / "capabilities.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_catalogue(path)


def test_the_catalogue_takes_the_published_descriptor_vocabularies(tmp_path: Path) -> None:
    data = _catalogue()
    data["tools"][0].update(gate="seal", envelope="job")
    data["cli"][0]["access"] = "admin"
    catalogue = _load(data, tmp_path)
    assert (catalogue.tools[0]["gate"], catalogue.tools[0]["envelope"]) == ("seal", "job")
    assert catalogue.cli[0]["access"] == "admin"


GATE_CLASSES = "['none', 'seal', 'freeze', 'release']"
EXECUTION_MODES = "['sync', 'sync-or-job', 'job']"


@pytest.mark.parametrize(
    ("field", "retired", "allowed"),
    [
        ("gate", "unspecified", GATE_CLASSES),
        ("gate", "records-decision", GATE_CLASSES),
        ("gate", "requests-transition", GATE_CLASSES),
        ("gate", "records-policy-change", GATE_CLASSES),
        ("envelope", "job-handle", EXECUTION_MODES),
    ],
)
def test_a_retired_gate_or_envelope_value_is_a_schema_violation(
    field: str, retired: str, allowed: str, tmp_path: Path
) -> None:
    data = _catalogue()
    data["tools"][0][field] = retired
    with pytest.raises(CatalogueError) as raised:
        _load(data, tmp_path)
    assert raised.value.problems == [
        f"{tmp_path / 'capabilities.yaml'}: /tools/0/{field}: '{retired}' is not one of {allowed}"
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda d: d["capabilities"][1]["source"].update(ref="docs/design-plan.md"),
            "capability build is planned, and its source docs/design-plan.md needs a path#anchor",
        ),
        (
            lambda d: d["prototype_commands"][0].update(replaced_without_tool="internal", note="x"),
            "cad_model.py run: a tool replaces it, so it takes no `replaced_without_tool`",
        ),
        (
            lambda d: d["prototype_commands"][1].update(
                capability="build", replaced_without_tool="cli", note="x"
            ),
            "process_lifecycle.py strays: replaced by the CLI, and its capability has no CLI command",
        ),
    ],
)
def test_a_spec_ready_rule_that_fails_is_reported(change: Any, message: str) -> None:
    data = _catalogue()
    change(data)
    assert any(message in problem for problem in _problems(data)), _problems(data)


def _inventory_file(path: str, commands: list[dict[str, Any]], entry: bool = True) -> dict[str, Any]:
    """One file of prototype-inventory.json, with only the keys the coverage check reads."""
    return {"path": path, "entry_points": ["main()"] if entry else [], "commands": commands}


def _parser(words: str, *flags: str, choices: str = "", required: tuple[str, ...] = ()) -> dict[str, Any]:
    options = [
        {"flags": [flag], "kind": "option", "help": "", "required": True, "action": "'store_true'"}
        if flag in required
        else {"flags": [flag], "kind": "option", "help": ""}
        for flag in flags
    ]
    if choices:
        options.append({"flags": ["mode"], "kind": "positional", "help": "check it", "choices": choices})
    return {
        "command": words,
        "framework": "argparse",
        "summary": "",
        "hidden": False,
        "line": 1,
        "options": options,
    }


def _coverage(commands: list[tuple[str, str]], files: list[dict[str, Any]]) -> list[str]:
    data = _catalogue()
    data["prototype_commands"] = [
        {"command": command, "path": path, "capability": "build"} for command, path in commands
    ]
    return check_prototype_commands(Catalogue(data), {"reference_commit": "0" * 40, "files": files})


MOTION = "skills/cad-motion/scripts/motion.py"
STAMP = "skills/cad-recheck/scripts/stamp.py"


def test_a_command_line_the_pin_can_run_needs_an_entry_even_beside_its_sibling() -> None:
    files = [_inventory_file(MOTION, [_parser(""), _parser("plan"), _parser("render")])]
    assert _coverage([("motion.py plan", MOTION)], files) == [
        f"{MOTION}: the pin can run `motion.py render`, and prototype_commands has no entry for it"
    ]


def test_a_matching_string_that_is_not_a_command_line_does_not_pass() -> None:
    """`check` is a choice and a help word of motion.py's parser, which the old text search accepted."""
    files = [_inventory_file(MOTION, [_parser("", choices="('check', 'plan')"), _parser("plan")])]
    assert _coverage([("motion.py plan", MOTION), ("motion.py check", MOTION)], files) == [
        f"prototype command motion.py check: {MOTION} has no command line `check` at the pin"
    ]


def test_a_flag_only_mode_needs_its_flags_and_does_not_stand_for_the_command_line() -> None:
    files = [_inventory_file(STAMP, [_parser("", "--verify", "--committed")])]
    assert _coverage([("stamp.py --verify --committed", STAMP), ("stamp.py --diff", STAMP)], files) == [
        f"{STAMP}: the pin can run `stamp.py`, and prototype_commands has no entry for it",
        "prototype command stamp.py --diff: `stamp.py` declares no --diff at the pin",
    ]


def test_a_mandatory_switch_makes_the_flag_mode_the_command_line_and_a_flagless_entry_is_wrong() -> None:
    """emit.py ENVELOPE.json --sarif cannot run without --sarif, so only the flag mode names a command line."""
    emit = "skills/cad-record/scripts/emit.py"
    files = [_inventory_file(emit, [_parser("", "--sarif", "--hw", required=("--sarif",))])]
    assert _coverage([("emit.py --sarif", emit)], files) == []
    assert _coverage([("emit.py --sarif --hw", emit)], files) == []
    assert _coverage([("emit.py", emit)], files) == [
        f"{emit}: the pin can run `emit.py --sarif`, and prototype_commands has no entry for it",
        "prototype command emit.py: `emit.py` needs --sarif at the pin",
    ]
    assert _coverage([("emit.py --hw", emit)], files) == [
        f"{emit}: the pin can run `emit.py --sarif`, and prototype_commands has no entry for it",
        "prototype command emit.py --hw: `emit.py` needs --sarif at the pin",
    ]


def test_a_runnable_script_without_a_parser_is_one_command_line_and_tests_are_left_out() -> None:
    runner = "skills/cad-flow/scripts/run.py"
    files = [
        _inventory_file(runner, []),
        _inventory_file("skills/cad-flow/scripts/lib.py", [], entry=False),
        _inventory_file("skills/cad-flow/scripts/test_run.py", []),
        _inventory_file("harness/generate.py", [_parser("", "--check")]),
    ]
    assert _coverage([("run.py", runner), ("gen.py", "harness/generate.py")], files) == [
        "harness/generate.py: the pin can run `generate.py`, and prototype_commands has no entry for it",
        "prototype command gen.py: names gen.py, and its path is harness/generate.py",
    ]


def test_the_graph_draws_solid_only_between_capabilities_on_main_and_labels_every_phase() -> None:
    data = _catalogue()
    data["capabilities"].append(
        {**copy.deepcopy(data["capabilities"][0]), "id": "store", "depends_on": ["jobs"]}
    )
    text = render_page(Catalogue(data))
    graph = text.split("```mermaid\n")[1].split("\n```")[0]
    assert "  build -.-> jobs" in graph
    assert "  store --> jobs" in graph
    assert 'build["Build<br/>P4, planned"]:::planned' in graph
    assert "| **all** | **3** | 2 | 0 | 1 | 0 | 0 |" in text


def test_a_dashed_arrow_to_a_proposed_or_phaseless_capability_says_which() -> None:
    data = _catalogue()
    data["capabilities"] += [
        {
            **copy.deepcopy(data["capabilities"][1]),
            "id": "docs",
            "status": "proposed",
            "depends_on": ["jobs"],
        },
        {**copy.deepcopy(data["capabilities"][1]), "id": "host", "phase": None, "depends_on": ["jobs"]},
    ]
    graph = render_page(Catalogue(data)).split("```mermaid\n")[1]
    assert "  docs -.->|proposed| jobs" in graph
    assert "  host -.->|no phase| jobs" in graph


def test_the_gap_list_splits_missing_interfaces_intentional_replacements_and_proposals() -> None:
    data = _catalogue()
    data["tools"] = data["tools"][:1]
    data["tools"].append(
        {
            **copy.deepcopy(data["tools"][0]),
            "name": "model.check",
            "status": "dropped",
            "note": "Gone at the pin.",
        }
    )
    del data["tools"][1]["replaces"]
    data["prototype_commands"][1].update(
        capability="jobs", replaced_without_tool="cli", note="`record migrate`."
    )
    text = render_page(Catalogue(data))
    gaps = text.split("## Gaps")[1].split("## Open questions")[0]
    missing, intentional, proposals = (part.split("\n### ")[0] for part in gaps.split("\n### ")[1:4])
    assert missing.startswith("Missing interfaces (2)")
    assert "#### Capabilities with no MCP tool (1)\n\n- [jobs](#jobs) (P1, built)" in missing
    assert "- `model.build`: input and output" in missing
    assert "model.check" not in missing, "a dropped tool needs no contract"
    assert intentional.startswith("Intentional CLI or internal replacements (1)")
    assert "- `process_lifecycle.py strays` ([jobs](#jobs)): `record migrate`." in intentional
    assert "#### Dropped tools (1)\n\n- `model.check` ([build](#build), plan): Gone at the pin." in proposals


def test_an_unresolved_tool_is_a_pending_decision_and_not_a_missing_contract() -> None:
    data = _catalogue()
    data["tools"][0].update(status="unresolved", phase=None, open_questions=["q"])
    gaps = render_page(Catalogue(data)).split("## Gaps")[1].split("## Open questions")[0]
    missing, _, _, pending = (part.split("\n### ")[0] for part in gaps.split("\n### ")[1:5])
    assert "model.build" not in missing, "its contract waits on the open question"
    assert pending.startswith("Pending decisions (1)")
    assert "#### Unresolved tools (1)\n\n- `model.build` ([build](#build)): [q](#q)" in pending


def test_a_proposed_tool_in_an_mcp_baseline_is_labelled_a_candidate() -> None:
    data = _catalogue()
    data["tools"][1]["status"] = "proposed"
    data["capabilities"][0]["mcp"] = _surface(baseline=["jobs.status", "model.build"])
    text = render_page(Catalogue(data))
    assert "| `jobs.status` (candidate), `model.build` | P3 |" in text


def test_the_committed_catalogue_is_valid_and_its_page_is_current() -> None:
    """The file, its references, its prototype commands against the committed inventory, and the page."""
    assert "prototype commands checked against docs/architecture/prototype-inventory.json" in run(
        REPO_ROOT, write=False
    )


@needs_mermaid
def test_the_dependency_graph_renders(tmp_path: Path) -> None:
    text = (REPO_ROOT / OUTPUT_FILE).read_text(encoding="utf-8")
    assert mermaid_blocks(text) == 1
    assert len(render_markdown(text, tmp_path)) == 1


def test_the_catalogue_and_its_page_are_where_the_taskfile_expects() -> None:
    assert (REPO_ROOT / CATALOGUE_FILE).is_dir()
    assert (REPO_ROOT / OUTPUT_FILE).is_file()


# --- the check against the generated tool registry (spec 011, FR-015, SC-003) --------------------------------


def _descriptor(name: str, **fields: Any) -> dict[str, Any]:
    """A registry entry's descriptor, as a synthetic registry holds it."""
    return {
        "name": name,
        "access": "write",
        "stage_gate_class": "none",
        "execution_mode": "sync-or-job",
        "phase": 4,
        **fields,
    }


def _registry_catalogue() -> dict[str, Any]:
    """The small catalogue plus a built tool and an admin command, each with a descriptor in `_registry()`."""
    data = _catalogue()
    data["tools"].append({**data["tools"][1], "name": "jobs.result", "status": "built"})
    data["cli"].append({**data["cli"][0], "name": "policy set", "phase": 3})
    return data


def _registry(*descriptors: dict[str, Any]) -> dict[str, Any]:
    return {"tools": [{"descriptor": descriptor} for descriptor in descriptors]}


def _agreeing() -> list[dict[str, Any]]:
    return [
        _descriptor("model.build"),
        _descriptor("jobs.status", access="read", execution_mode="sync", phase=3),
        _descriptor("jobs.result", access="read", execution_mode="sync", phase=3),
        _descriptor("policy.set", access="admin", execution_mode="sync", phase=3),
    ]


def _registry_problems(data: dict[str, Any], descriptors: list[dict[str, Any]]) -> list[str]:
    return check_registry(Catalogue(data), _registry(*descriptors))


def test_a_registry_that_agrees_with_the_catalogue_has_no_problems() -> None:
    assert _registry_problems(_registry_catalogue(), _agreeing()) == []


@pytest.mark.parametrize(
    ("field", "value", "label"),
    [
        ("access", "read", "access"),
        ("stage_gate_class", "seal", "stage-gate class"),
        ("execution_mode", "job", "execution mode"),
        ("phase", 5, "phase"),
        ("flag", "record-migration", "flag"),
    ],
)
def test_a_descriptor_that_disagrees_with_its_catalogue_entry_on_a_field_is_reported(
    field: str, value: Any, label: str
) -> None:
    descriptors = _agreeing()
    descriptors[0][field] = value
    problems = _registry_problems(_registry_catalogue(), descriptors)
    assert len(problems) == 1
    assert problems[0].startswith(f"tool model.build: {label} is {value} in the descriptor")


def test_a_flag_the_catalogue_names_and_the_descriptor_lacks_is_reported() -> None:
    data = _registry_catalogue()
    data["tools"][0]["flag"] = "record-migration"
    problems = _registry_problems(data, _agreeing())
    assert problems == [
        "tool model.build: flag is None in the descriptor and record-migration in the catalogue"
    ]


def test_a_built_tool_with_no_descriptor_is_reported() -> None:
    descriptors = [item for item in _agreeing() if item["name"] != "jobs.result"]
    assert _registry_problems(_registry_catalogue(), descriptors) == [
        "tool jobs.result is built and has no descriptor in the tool registry"
    ]


def test_a_planned_tool_needs_no_descriptor() -> None:
    descriptors = [item for item in _agreeing() if item["name"] != "model.build"]
    assert _registry_problems(_registry_catalogue(), descriptors) == []


def test_a_descriptor_with_no_catalogue_entry_is_reported() -> None:
    problems = _registry_problems(_registry_catalogue(), [*_agreeing(), _descriptor("flow.guide")])
    assert problems == ["descriptor flow.guide has no catalogue entry"]


def test_an_admin_descriptor_matches_the_cli_entry_of_the_same_words() -> None:
    data = _registry_catalogue()
    del data["cli"][1]
    problems = _registry_problems(data, _agreeing())
    assert problems == ["descriptor policy.set has no catalogue entry: no CLI command policy set"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda entry: entry.update(role="dev"),
            "access is admin in the descriptor and the entry's role is dev",
        ),
        (lambda entry: entry.update(phase=4), "phase is 3 in the descriptor and 4 in the catalogue"),
    ],
)
def test_an_admin_descriptor_that_disagrees_with_its_cli_entry_is_reported(change: Any, message: str) -> None:
    data = _registry_catalogue()
    change(data["cli"][1])
    problems = _registry_problems(data, _agreeing())
    assert problems == [f"CLI command policy set, the entry of descriptor policy.set: {message}"]


@pytest.mark.parametrize("status", ["built", "planned"])
def test_an_admin_descriptor_with_an_mcp_tool_row_of_its_name_is_reported(status: str) -> None:
    data = _registry_catalogue()
    data["tools"].append({**data["tools"][1], "name": "policy.set", "status": status})
    problems = _registry_problems(data, _agreeing())
    assert len(problems) == 1
    assert problems[0].startswith("tool policy.set: the descriptor's access is admin")


def test_a_cli_entry_matches_its_admin_descriptor_through_the_descriptor_field() -> None:
    data = _registry_catalogue()
    data["cli"][1]["name"] = "setup"
    data["cli"][1]["descriptor"] = "policy.set"
    assert _registry_problems(data, _agreeing()) == []


def test_a_cli_descriptor_that_names_no_registry_descriptor_is_reported() -> None:
    data = _registry_catalogue()
    data["cli"][1]["descriptor"] = "policy.unset"
    problems = _registry_problems(data, _agreeing())
    assert "CLI command policy set: descriptor policy.unset is in no tool registry entry" in problems
    assert "descriptor policy.set has no catalogue entry: no CLI command policy set" in problems


@pytest.mark.parametrize("explicit_on_both", [True, False], ids=["both-explicit", "one-by-name"])
def test_two_cli_entries_claiming_one_descriptor_are_reported(explicit_on_both: bool) -> None:
    data = _registry_catalogue()
    data["cli"].append({**data["cli"][1], "name": "setup", "descriptor": "policy.set"})
    if explicit_on_both:
        data["cli"][1]["descriptor"] = "policy.set"
    problems = _registry_problems(data, _agreeing())
    assert problems == ["descriptor policy.set is claimed by more than one CLI command: policy set and setup"]


def _valid_registry_file(descriptors: list[dict[str, Any]]) -> str:
    """A registry.json the generated registry model accepts: each descriptor gets annotations and contract refs."""
    contract = {
        "id": "https://benchhand.dev/contracts/tool/x.schema.json",
        "version": "1.0.0",
    }
    annotations = {"read_only": False, "destructive": False, "idempotent": False, "open_world": False}
    entries = [
        {
            "descriptor": {"title": "t", "description": "d", "annotations": annotations, **descriptor},
            "input": contract,
            "payload": contract,
            "input_schema": "x.input.json",
            "output_schema": "x.output.json",
        }
        for descriptor in descriptors
    ]
    return json.dumps({"tools": entries})


def test_a_registry_file_is_read_from_disk_and_its_mismatch_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A loader that returned an empty registry would report no mismatch."""
    descriptors = [_descriptor("model.build", phase=5)]
    (tmp_path / "registry.json").write_text(_valid_registry_file(descriptors), encoding="utf-8")
    monkeypatch.setattr(checks, "REGISTRY_FILE", str(tmp_path / "registry.json"))
    problems = check_catalogue(Catalogue(_registry_catalogue()), REPO_ROOT)
    assert "tool model.build: phase is 5 in the descriptor and 4 in the catalogue" in problems


@pytest.mark.parametrize(
    "content",
    ["{not json", json.dumps({"tools": [{"descriptor": {"name": "model.build"}}]}), json.dumps({"tools": 3})],
    ids=["undecodable", "fails-the-model", "wrong-shape"],
)
def test_a_malformed_registry_file_is_a_problem_without_the_raw_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    (tmp_path / "registry.json").write_text(content, encoding="utf-8")
    monkeypatch.setattr(checks, "REGISTRY_FILE", str(tmp_path / "registry.json"))
    problems = check_catalogue(Catalogue(_registry_catalogue()), REPO_ROOT)
    assert [p for p in problems if "registry.json" in p] == [
        f"the tool registry {tmp_path / 'registry.json'} can't be read as a registry; run `task contracts`"
    ]


def test_a_missing_registry_file_is_a_problem_and_not_an_empty_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(checks, "REGISTRY_FILE", "no/such/registry.json")
    problems = check_catalogue(Catalogue(_catalogue()), REPO_ROOT)
    assert any("the tool registry" in problem and "doesn't exist" in problem for problem in problems)


def test_the_committed_catalogue_lists_version_verify_with_its_contract() -> None:
    """bhn-dl6r7: version.verify's entry names its arguments and its payload, and cites its descriptor."""
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    [tool] = [tool for tool in catalogue.tools if tool["name"] == "version.verify"]
    assert {key: tool[key] for key in ("capability", "access", "gate", "envelope", "phase", "status")} == {
        "capability": "version-snapshots",
        "access": "read",
        "gate": "none",
        "envelope": "sync",
        "phase": 3,
        "status": "planned",
    }
    assert (tool["input"], tool["output"]) == (
        "version/verify.schema.json",
        "version/verify.schema.json#/$defs/VersionVerifyPayload",
    )
    assert tool["source"]["kind"] == "contract"
    assert tool["source"]["ref"].startswith("contracts/version/verify.tsp")


def test_the_committed_catalogue_carries_the_values_spec_011_gives_it() -> None:
    """FR-017 to FR-019, FR-058 and FR-059, read from the catalogue file as committed."""
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    tools = {tool["name"]: tool for tool in catalogue.tools}
    values = ("access", "gate", "envelope", "phase")
    assert [tools["version.seal"][key] for key in values] == ["write", "seal", "sync-or-job", 3]
    assert [tools["result.retrieve"][key] for key in values] == ["read", "none", "sync", 3]
    assert "policy.set" not in tools
    assert all("policy.set" not in command.get("mcp", []) for command in catalogue.cli)
    assert catalogue.capability("middleware-chain")["phase"] == 2
    assert catalogue.capability("provider-host")["phase"] == 4
    uncovered = {
        item["id"] for item in catalogue.capabilities if "no-phase" in item.get("open_questions", [])
    }
    assert not uncovered & {"middleware-chain", "provider-host"}
    rows = {command["name"]: command for command in catalogue.cli}
    mounted = [rows[name] for name in ("<provider> <cmd>", "<provider> <admin-cmd>")]
    assert [(row["access"], row["role"]) for row in mounted] == [("read", "provider"), ("admin", "admin")]
    assert [row.get("descriptor") for row in mounted] == [None, "provider.cli_admin"]


def test_the_provider_admin_command_row_has_no_mcp_entry() -> None:
    """Spec 011 FR-007: an `admin` command runs only from the command line."""
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    rows = {command["name"]: command for command in catalogue.cli}
    assert rows["<provider> <admin-cmd>"].get("mcp", []) == []


def test_the_committed_catalogue_names_the_freecad_runtimes_host_package_and_contracts() -> None:
    """Spec 015, plan Decisions: the host side lives in benchhand-core, and F1 publishes the three env contracts."""
    capability = load_catalogue(REPO_ROOT / CATALOGUE_FILE).capability("freecad-runtime")
    assert capability["owner"] == ["packages/benchhand-core", "providers/freecad"]
    assert capability["contracts"] == [
        "provider/manifest.schema.json",
        "env/freecad-versions.schema.json",
        "env/freecad-install.schema.json",
        "env/freecad-probe.schema.json",
    ]


# --- spec 016's kernel capabilities and tool rows (T002, bead bhn-nob7x) ---------------------------------------


KERNEL_TOOL_ROWS = {
    "model.build": ("model-build", "model/build.schema.json", "model/build.schema.json#/$defs/BuildPayload"),
    "model.export": (
        "model-export",
        "model/export.schema.json",
        "model/export.schema.json#/$defs/ExportPayload",
    ),
    "model.measure": (
        "model-inspect",
        "model/inspect.schema.json#/$defs/MeasureInput",
        "model/inspect.schema.json#/$defs/MeasurePayload",
    ),
    "model.section": (
        "model-inspect",
        "model/inspect.schema.json#/$defs/SectionInput",
        "model/inspect.schema.json#/$defs/SectionPayload",
    ),
    "model.mass_props": (
        "model-inspect",
        "model/inspect.schema.json#/$defs/MassPropsInput",
        "model/inspect.schema.json#/$defs/MassPropsPayload",
    ),
    "model.interference": (
        "model-inspect",
        "model/inspect.schema.json#/$defs/InterferenceInput",
        "model/inspect.schema.json#/$defs/InterferencePayload",
    ),
    "model.inspect": (
        "model-inspect",
        "model/inspect.schema.json#/$defs/InspectInput",
        "model/inspect.schema.json#/$defs/InspectPartsPayload",
    ),
    "model.diff": ("model-diff", "model/diff.schema.json#/$defs/DiffInput", "model/diff.schema.json"),
    "sdk.describe": (
        "part-sdk",
        "sdk/describe.schema.json",
        "sdk/describe.schema.json#/$defs/SdkDescription",
    ),
}


def test_the_model_capabilities_name_providers_kernel_as_their_owner() -> None:
    data = load_catalogue(REPO_ROOT / CATALOGUE_FILE).data
    owners = {entry["id"]: entry["owner"] for entry in data["capabilities"]}
    for capability in ("model-build", "model-export", "model-inspect", "model-diff"):
        assert owners[capability] == ["providers/kernel"], capability


def test_the_kernel_and_sdk_tool_rows_name_their_inputs_outputs_and_flag() -> None:
    data = load_catalogue(REPO_ROOT / CATALOGUE_FILE).data
    rows = {row["name"]: row for row in data["tools"]}
    for name, (capability, input_ref, output_ref) in KERNEL_TOOL_ROWS.items():
        row = rows[name]
        assert (row["capability"], row["input"], row["output"]) == (capability, input_ref, output_ref), name
        assert row.get("flag") == (None if name == "sdk.describe" else "kernel-tools"), name
    part_sdk = next(entry for entry in data["capabilities"] if entry["id"] == "part-sdk")
    assert part_sdk["mcp"]["baseline"] == ["sdk.describe"]
    assert "baseline_missing" not in part_sdk["mcp"]
