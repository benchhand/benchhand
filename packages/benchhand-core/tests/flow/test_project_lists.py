# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project's rule lists as `load_flow` takes them (spec 001, FR-005; bead bhn-9jzur): a synthetic project whose
`design/rules/` holds the lists flow.yaml names loads with origin `project`, through the real compile tool, and a
missing or invalid list refuses with `load_bundle`'s findings."""

from __future__ import annotations

import json
import shutil
from io import BufferedIOBase
from pathlib import Path

import pytest
from benchhand_core.cel import CelHost
from benchhand_core.cel.bundle import BundleRefused
from benchhand_core.cel.compile import ENVIRONMENT_VARIABLE
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.definition import RuleListKind
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.project_lists import load_project_rule_lists

from .conftest import PROTOTYPE_FLOW, SyntaxOnlyCel

LISTS = {
    RuleListKind.checks_by_iteration: "checks-by-iteration.celpolicy",
    RuleListKind.dispatch: "dispatch.celpolicy",
    RuleListKind.fidelity: "fidelity.celpolicy",
    RuleListKind.rigor: "rigor.celpolicy",
}


@pytest.fixture
def project(tmp_path: Path, celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A synthetic project: the prototype's lists under design/rules/, and the real tool selected."""
    monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(celcheck))
    root = tmp_path / "project"
    (root / "design" / "rules").mkdir(parents=True)
    for file in LISTS.values():
        shutil.copy(PROTOTYPE_FLOW / file, root / "design" / "rules" / file)
    return root


@pytest.fixture
def flow_bytes() -> bytes:
    return (PROTOTYPE_FLOW / "flow.yaml").read_bytes()


@pytest.fixture
def host() -> CelHost:
    return CelHost({ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in LISTS})


def refusal(host: CelHost, project: Path, flow_bytes: bytes, **kwargs: object) -> BundleRefused:
    with pytest.raises(BundleRefused) as raised:
        load_project_rule_lists(host, project, flow_bytes, **kwargs)  # type: ignore[arg-type]
    return raised.value


def test_a_project_with_its_lists_loads_through_load_flow_with_origin_project(
    project: Path, flow_bytes: bytes, host: CelHost
) -> None:
    lists = load_project_rule_lists(host, project, flow_bytes)
    load = load_flow(flow_bytes, cel=SyntaxOnlyCel(), rule_lists=lists)

    assert load.issues == ()
    assert load.flow is not None
    assert sorted(kind.value for kind in load.flow.rule_lists) == [
        "checks_by_iteration",
        "dispatch",
        "fidelity",
        "rigor",
    ]
    dispatch = load.flow.rule_lists[RuleListKind.dispatch]
    assert dispatch.source == (project / "design/rules/dispatch.celpolicy").read_bytes()
    assert dispatch.bundle.rule_list.file == "dispatch.celpolicy"
    # A project's bundle is the compile tool's, written under .benchhand/rules/ (origin project).
    written = json.loads((project / ".benchhand/rules/dispatch.celbundle.json").read_text(encoding="utf-8"))
    assert written["rule_list"]["file"] == "dispatch.celpolicy"
    assert written["checker"]["engine"] == "benchhand-celcheck"


def test_a_list_flow_yaml_doesnt_name_is_not_loaded(project: Path, flow_bytes: bytes, host: CelHost) -> None:
    (project / "design/rules/dispatch.celpolicy").unlink()
    only = flow_bytes.replace(b"  dispatch: {file: dispatch.celpolicy, rules_version: 1}\n", b"")

    assert sorted(kind.value for kind in load_project_rule_lists(host, project, only)) == [
        "checks_by_iteration",
        "fidelity",
        "rigor",
    ]


def test_a_missing_list_refuses_with_cel_bundle_missing_and_its_path(
    project: Path, flow_bytes: bytes, host: CelHost
) -> None:
    (project / "design/rules/rigor.celpolicy").unlink()

    refused = refusal(host, project, flow_bytes)

    assert [(finding.code, finding.path, finding.subject) for finding in refused.findings] == [
        ("cel.bundle.missing", "design/rules/rigor.celpolicy", "rule_list.rigor")
    ]


def test_an_invalid_list_refuses_with_the_compile_tools_code(
    project: Path, flow_bytes: bytes, host: CelHost
) -> None:
    (project / "design/rules/fidelity.celpolicy").write_text("rule: [\n", encoding="utf-8")

    refused = refusal(host, project, flow_bytes)

    assert [(finding.code, finding.path) for finding in refused.findings] == [
        ("cel.compile.failed", "design/rules/fidelity.celpolicy")
    ]
    assert not (project / ".benchhand/rules/fidelity.celbundle.json").exists()


def test_a_bundle_that_isnt_valid_is_compiled_again(project: Path, flow_bytes: bytes, host: CelHost) -> None:
    load_project_rule_lists(host, project, flow_bytes)
    bundle = project / ".benchhand/rules/rigor.celbundle.json"
    good = bundle.read_bytes()
    bundle.write_text("not json", encoding="utf-8")

    load_project_rule_lists(host, project, flow_bytes)

    assert bundle.read_bytes() == good


def test_each_list_is_read_once_through_the_opener(project: Path, flow_bytes: bytes, host: CelHost) -> None:
    opened: list[str] = []

    def opener(path: Path) -> BufferedIOBase:
        if path.is_relative_to(
            project
        ):  # the scope's profile files are the package's, and read through it too
            opened.append(path.relative_to(project).as_posix())
        return path.open("rb")

    load_project_rule_lists(host, project, flow_bytes, opener=opener)

    assert sorted(name for name in opened if name.startswith("design/")) == [
        "design/rules/checks-by-iteration.celpolicy",
        "design/rules/dispatch.celpolicy",
        "design/rules/fidelity.celpolicy",
        "design/rules/rigor.celpolicy",
    ]
