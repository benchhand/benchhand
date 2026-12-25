# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project's rule lists under ``rules/`` (design-v8.7 section 5; spec 001, FR-005; spec 002, FR-013; M2.14): a
synthetic project whose ``rules/`` holds the lists flow.toml's ``[rules.<name>]`` tables name is loaded with origin
``project`` through the real compile tool, each list compiled once and its bundle judged again, and a missing or
invalid list refuses with ``load_bundle``'s findings."""

from __future__ import annotations

import json
import shutil
from io import BufferedIOBase
from pathlib import Path

import pytest
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListCompile, RuleListKind
from benchhand_core.cel import CelHost
from benchhand_core.cel.bundle import BundleRefused, RuleListSource
from benchhand_core.cel.compile import ENVIRONMENT_VARIABLE, compile_rule_list
from benchhand_core.cel.profile import ScopeProfile
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.project_lists import load_project_rule_lists
from benchhand_core.project.read import TOML_CAP_BYTES
from repo_support import CHECKOUT

REPO_ROOT = CHECKOUT
SHIPPED = REPO_ROOT / "packages" / "benchhand-core" / "src" / "benchhand_core" / "flow" / "data"
DISPATCH = REPO_ROOT / "tests" / "fixtures" / "cel" / "stale" / "dispatch.cel.toml"

FLOW = b"""[rules.dispatch]
path = "rules/dispatch.cel.toml"

[rules.fidelity]
path = "rules/fidelity.cel.toml"
"""


class Compiles:
    """The production compile, counting its calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, CompileReason]] = []

    def __call__(
        self, source: RuleListSource, text: bytes, reason: CompileReason, profile: ScopeProfile
    ) -> RuleListCompile:
        self.calls.append((source.file, reason))
        return compile_rule_list(source, text, reason, profile)


@pytest.fixture
def project(tmp_path: Path, celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A synthetic project: a fidelity list and a dispatch list under rules/, and the real tool selected."""
    monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(celcheck))
    root = tmp_path / "project"
    (root / "rules").mkdir(parents=True)
    shutil.copy(SHIPPED / "fidelity.cel.toml", root / "rules" / "fidelity.cel.toml")
    shutil.copy(DISPATCH, root / "rules" / "dispatch.cel.toml")
    return root


@pytest.fixture
def host() -> CelHost:
    return CelHost({ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in RuleListKind})


def refusal(host: CelHost, project: Path, flow: bytes = FLOW, **kwargs: object) -> BundleRefused:
    with pytest.raises(BundleRefused) as raised:
        load_project_rule_lists(host, project, flow, **kwargs)  # type: ignore[arg-type]
    return raised.value


def test_a_project_with_its_lists_loads_with_origin_project(project: Path, host: CelHost) -> None:
    lists = load_project_rule_lists(host, project, FLOW)

    assert sorted(kind.value for kind in lists) == ["dispatch", "fidelity"]
    fidelity = lists[RuleListKind.fidelity]
    assert fidelity.source.origin.value == "project"
    assert fidelity.text == (project / "rules/fidelity.cel.toml").read_bytes()
    assert fidelity.bundle.rule_list.file == "fidelity.cel.toml"


def test_a_project_bundle_is_the_compile_tools_and_sits_beside_its_list(project: Path, host: CelHost) -> None:
    load_project_rule_lists(host, project, FLOW)

    written = json.loads((project / "rules/fidelity.celbundle.json").read_text(encoding="utf-8"))
    assert written["rule_list"]["file"] == "fidelity.cel.toml"
    assert written["checker"]["engine"] == "benchhand-celcheck"
    # the one-path write that installed it left no plan or goal behind
    assert [path for path in (project / ".benchhand").rglob("*") if not path.is_dir()] == []


def test_a_list_is_compiled_once_and_judged_again(project: Path, host: CelHost) -> None:
    compiles = Compiles()

    load_project_rule_lists(host, project, FLOW, compiler=compiles)
    load_project_rule_lists(host, project, FLOW, compiler=compiles)

    assert compiles.calls == [
        ("dispatch.cel.toml", CompileReason.missing),
        ("fidelity.cel.toml", CompileReason.missing),
    ]


def test_a_list_flow_toml_doesnt_name_is_not_loaded(project: Path, host: CelHost) -> None:
    (project / "rules/dispatch.cel.toml").unlink()
    only = b'[rules.fidelity]\npath = "rules/fidelity.cel.toml"\n'

    assert sorted(kind.value for kind in load_project_rule_lists(host, project, only)) == ["fidelity"]


def test_a_missing_list_refuses_with_cel_bundle_missing_and_its_path(project: Path, host: CelHost) -> None:
    (project / "rules/dispatch.cel.toml").unlink()

    refused = refusal(host, project)

    assert [(finding.code, finding.path, finding.subject) for finding in refused.findings] == [
        ("cel.bundle.missing", "rules/dispatch.cel.toml", "rule_list.dispatch")
    ]


def test_an_invalid_list_refuses_with_the_compile_tools_code_and_its_line(
    project: Path, host: CelHost
) -> None:
    (project / "rules/fidelity.cel.toml").write_text("name = 'x'\nrule = [\n", encoding="utf-8")

    refused = refusal(host, project)

    assert [(finding.code, finding.path, finding.line) for finding in refused.findings] == [
        ("cel.compile.failed", "rules/fidelity.cel.toml", 2)
    ]
    assert not (project / "rules/fidelity.celbundle.json").exists()


def test_a_bundle_that_isnt_valid_is_compiled_again(project: Path, host: CelHost) -> None:
    load_project_rule_lists(host, project, FLOW)
    bundle = project / "rules/dispatch.celbundle.json"
    good = bundle.read_bytes()
    bundle.write_text("not json", encoding="utf-8")

    load_project_rule_lists(host, project, FLOW)

    assert bundle.read_bytes() == good


def test_a_changed_list_is_compiled_again_for_its_changed_source(project: Path, host: CelHost) -> None:
    load_project_rule_lists(host, project, FLOW)
    changed = project / "rules/fidelity.cel.toml"
    changed.write_bytes(changed.read_bytes() + b"\n")
    compiles = Compiles()

    load_project_rule_lists(host, project, FLOW, compiler=compiles)

    assert compiles.calls == [("fidelity.cel.toml", CompileReason.source_changed)]


def test_a_name_that_is_no_kind_refuses_before_anything_is_read(project: Path, host: CelHost) -> None:
    flow = b'[rules.mine]\npath = "rules/fidelity.cel.toml"\n'

    refused = refusal(host, project, flow)

    assert [(finding.code, finding.subject) for finding in refused.findings] == [
        ("rules.compile.kind_unknown", "flow.toml")
    ]
    assert refused.read == ()


@pytest.mark.parametrize("path", ["fidelity.cel.toml", "lists/fidelity.cel.toml"])
def test_a_path_outside_rules_refuses(project: Path, host: CelHost, path: str) -> None:
    refused = refusal(host, project, f'[rules.fidelity]\npath = "{path}"\n'.encode())

    assert [finding.code for finding in refused.findings] == ["cel.path.outside_root"]


@pytest.mark.parametrize(
    ("flow", "code"),
    [
        (b"[rules.fidelity]\npath = 42\n", "record.schema"),
        (b'[rules.fidelity]\npath = "rules/fidelity.celpolicy"\n', "record.schema"),
        (b'[rules]\nfidelity = "rules/fidelity.cel.toml"\n', "record.schema"),
        (b"[rules.fidelity\n", "save.invalid"),
        (b"\xff\n", "save.invalid"),
        (b"#" * (TOML_CAP_BYTES + 1), "record.too_large"),
        (b"", "record.empty"),
    ],
    ids=[
        "path-not-text",
        "path-not-a-list",
        "entry-not-a-table",
        "not-toml",
        "not-utf8",
        "past-the-cap",
        "empty",
    ],
)
def test_a_flow_toml_the_flow_loader_refuses_gives_its_findings_before_any_list(
    project: Path, host: CelHost, flow: bytes, code: str
) -> None:
    refused = refusal(host, project, flow)

    assert {(finding.code, finding.path) for finding in refused.findings} == {(code, "flow.toml")}
    assert refused.read == ()


def test_each_list_is_read_once_through_the_opener(project: Path, host: CelHost) -> None:
    opened: list[str] = []

    def opener(path: Path) -> BufferedIOBase:
        if path.is_relative_to(
            project
        ):  # the scope's profile files are the package's, and read through it too
            opened.append(path.relative_to(project).as_posix())
        return path.open("rb")

    load_project_rule_lists(host, project, FLOW, opener=opener)

    assert sorted(name for name in opened if name.startswith("rules/") and name.endswith(".cel.toml")) == [
        "rules/dispatch.cel.toml",
        "rules/fidelity.cel.toml",
    ]
