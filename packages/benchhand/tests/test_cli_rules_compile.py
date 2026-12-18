# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand rules compile`` (spec 009, FR-043 to FR-045, SC-008, SC-012; bead bhn-tkym). Every case runs the
command through Typer and the chain, with the compile tool built from ``tools/celcheck/`` and selected through
``BENCHHAND_CELCHECK`` as spec 002's lookup allows (no wheel is installed in these runs).

A bundle carries no MAC and no per-user key (ADR-0026, FR-043), so SC-008's "same MAC bytes" is the tree of
``.benchhand/rules/`` being equal byte for byte, with no ``.celbundle.mac`` file among them."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import benchhand_core
import pytest
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge, installed_packages
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, rules_compile
from benchhand_core.cel import compile as celcompile
from benchhand_core.cel.bundle import Origin, RuleListSource, load_bundle
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.middleware.audit import AUDIT_PATH
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel"
DISPATCH = FIXTURES / "stale" / "dispatch.celpolicy"
CHECKS = FIXTURES / "explanations" / "checks-all-explained.celpolicy"
SCOPES = {
    ScopeSlot.dispatch: "rule_list.dispatch",
    ScopeSlot.checks_by_iteration: "rule_list.checks_by_iteration",
}


@pytest.fixture(autouse=True)
def no_installed_wheel(monkeypatch: pytest.MonkeyPatch) -> None:
    """No ``benchhand-celcheck`` distribution is installed, and no build is selected, whatever the run's
    environment holds."""
    monkeypatch.setattr(celcompile, "_installed", lambda: None)
    monkeypatch.delenv(celcompile.ENVIRONMENT_VARIABLE, raising=False)


@pytest.fixture
def selected(celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The repository build, selected explicitly as spec 002's lookup requires."""
    monkeypatch.setenv(celcompile.ENVIRONMENT_VARIABLE, str(celcheck))
    return celcheck


def listing(folder: Path, file: str, source: Path = DISPATCH) -> Path:
    path = folder / file
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, path)
    return path


def project_with(root: Path, *files: str) -> Path:
    """A project: its own lists under ``design/rules/``, and other files that must stay as they are."""
    for file in files:
        listing(root / "design" / "rules", file)
    for name in ("design/product.yaml", "out/sealed/lamp.bin", ".benchhand/flow.json"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(f"untouched {name}".encode())
    return root


def tree(root: Path, *, under: str = "") -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted((root / under).rglob("*"))
        if path.is_file()
    }


def run(  # noqa: PLR0913  (a command line, where it runs, and the roots it runs with)
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    *,
    cwd: Path,
    provider: Path | None = None,
    package_dir: Path | None = None,
) -> Result:
    """Run ``benchhand <args>`` in ``cwd``. The installed-provider root is a STUB in the edge (bhn-cy83.1), so a
    provider's folder is given to the edge here, as that root will be."""
    monkeypatch.chdir(cwd)
    edge = make_edge(args, package_dir=installed_packages() if package_dir is None else package_dir)
    return CliRunner().invoke(cli_app, args, obj=replace(edge, provider_root=provider))


def envelope_of(result: Result) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(result.stdout)
    return document


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_synthetic_provider_bundles_load(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    provider = tmp_path / "provider"
    listing(provider, "dispatch.celpolicy")
    listing(provider, "checks_by_iteration.celpolicy", CHECKS)

    result = run(
        make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path, provider=provider
    )

    assert result.exit_code == 0, result.output
    assert [(b["file"], b["reason"], b["bundle"]) for b in envelope_of(result)["payload"]["bundles"]] == [
        ("checks_by_iteration.celpolicy", "requested", "checks_by_iteration.celbundle.json"),
        ("dispatch.celpolicy", "requested", "dispatch.celbundle.json"),
    ]
    assert sorted(path.name for path in provider.glob("*.celbundle.json")) == [
        "checks_by_iteration.celbundle.json",
        "dispatch.celbundle.json",
    ]
    host = CelHost(SCOPES)
    for kind, file in (
        (RuleListKind.checks_by_iteration, "checks_by_iteration.celpolicy"),
        (RuleListKind.dispatch, "dispatch.celpolicy"),
    ):
        loaded = load_bundle(
            host, RuleListSource(Origin.provider, kind, file, provider)
        )  # raises on a refusal
        assert loaded.compiled is None  # the bundle the command wrote stood as it was: nothing compiled again


def test_missing_tool_exits_2(tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = tmp_path / "provider"
    listing(provider, "dispatch.celpolicy")

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider)], cwd=tmp_path, provider=provider)

    assert result.exit_code == 2
    assert result.stdout.splitlines()[0].startswith("error infra.celcheck.missing ")
    assert any(line.startswith("  fix: ") for line in result.stdout.splitlines())
    assert list(provider.glob("*.celbundle.json")) == []


def test_project_list_matches_host_compile(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    names = ("dispatch.celpolicy", "sub/dispatch.celpolicy")
    ran = project_with(tmp_path / "ran", *names)
    loaded = project_with(tmp_path / "loaded", *names)
    before = tree(ran)

    result = run(
        make_edge, monkeypatch, ["rules", "compile", str(ran / "design" / "rules"), "--json"], cwd=ran
    )

    assert result.exit_code == 0, result.output
    assert [b["bundle"] for b in envelope_of(result)["payload"]["bundles"]] == [
        ".benchhand/rules/dispatch.celbundle.json",
        ".benchhand/rules/sub/dispatch.celbundle.json",
    ]
    host = CelHost(SCOPES)
    for file in names:
        load_bundle(
            host,
            RuleListSource(Origin.project, RuleListKind.dispatch, file, loaded),
            compiler=celcompile.compile_rule_list,
        )
    written = tree(ran, under=".benchhand/rules")
    assert set(written) == {
        ".benchhand/rules/dispatch.celbundle.json",
        ".benchhand/rules/sub/dispatch.celbundle.json",
    }
    assert written == tree(loaded, under=".benchhand/rules")  # byte for byte; no MAC file exists (ADR-0026)
    rest = {
        name: data
        for name, data in tree(ran).items()
        if not name.startswith((".benchhand/rules/", ".benchhand/logs/"))
    }
    assert rest == before  # design/, the sealed output and the flow state, byte for byte


def test_default_root_is_the_projects_design_rules(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.celpolicy")

    result = run(make_edge, monkeypatch, ["rules", "compile"], cwd=project)

    assert result.exit_code == 0, result.output
    assert result.stdout == (
        "compiled dispatch.celpolicy -> .benchhand/rules/dispatch.celbundle.json "
        f"(sha256 {sha256_of(project / '.benchhand/rules/dispatch.celbundle.json')})\n"
    )


def test_compile_stamp_lists_inputs(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    provider = tmp_path / "provider"
    listing(provider, "dispatch.celpolicy")
    listing(provider, "sub/dispatch.celpolicy")

    packages = Path(str(PACKAGED_PROFILES)).parents[1]  # the folder that holds benchhand_contracts/cel/
    result = run(
        make_edge,
        monkeypatch,
        ["rules", "compile", str(provider), "--json"],
        cwd=tmp_path,
        provider=provider,
        package_dir=packages,
    )

    assert result.exit_code == 0, result.output
    inputs = [(item["root"], item["path"]) for item in envelope_of(result)["provenance"]["inputs"]]
    assert inputs == [
        ("package", "benchhand_contracts/cel/rule_list.checks_by_iteration.binpb"),
        ("package", "benchhand_contracts/cel/rule_list.checks_by_iteration.profile.json"),
        ("package", "benchhand_contracts/cel/rule_list.dispatch.binpb"),
        ("package", "benchhand_contracts/cel/rule_list.dispatch.profile.json"),
        ("package", "benchhand_contracts/cel/rule_list.fidelity.binpb"),
        ("package", "benchhand_contracts/cel/rule_list.fidelity.profile.json"),
        ("package", "benchhand_contracts/cel/rule_list.rigor.binpb"),
        ("package", "benchhand_contracts/cel/rule_list.rigor.profile.json"),
        ("provider", "dispatch.celpolicy"),
        ("provider", "sub/dispatch.celpolicy"),
    ]


def test_compile_audit_per_call(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.celpolicy")

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    assert result.exit_code == 0, result.output
    [audit] = (project / AUDIT_PATH).glob("*.jsonl")
    [entry] = [json.loads(line) for line in audit.read_text().splitlines()]
    assert (entry["tool"], entry["status"], entry["finding_codes"]) == ("rules.compile", "ok", [])


def test_compile_audit_not_written_keeps_the_outcome(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.celpolicy")
    (project / ".benchhand" / "logs").write_text("a file where the logs folder goes")

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert [finding["code"] for finding in envelope["findings"]] == ["chain.audit.not_written"]
    assert [b["bundle"] for b in envelope["payload"]["bundles"]] == [
        ".benchhand/rules/dispatch.celbundle.json"
    ]


def test_the_package_root_of_a_run_holds_the_profile_manifests() -> None:
    """``Host.current()`` gives the folder that holds ``benchhand_contracts/cel/``, so the stamp can name them."""
    assert Path(str(PACKAGED_PROFILES)).is_relative_to(installed_packages())


# --- one write rule: each destination against the root that authorizes its kind (FR-043, FR-069) -------------

TYPE_ERROR = FIXTURES / "policy-refusals" / "condition-type.celpolicy"
PACKAGE = Path(str(PACKAGED_PROFILES)).parent
"""The folder that holds the profile manifests, given as the provider root where a case needs the stamp to name
them under a root the case's own package root doesn't cover."""


@pytest.mark.parametrize("target", ["design", "design/rules"])
def test_a_project_cache_redirected_into_design_is_refused_and_writes_nothing(  # noqa: PLR0913
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path, target: str
) -> None:
    project = project_with(tmp_path / "project", "dispatch.celpolicy")
    (project / ".benchhand" / "rules").symlink_to(project / target)
    before = tree(project, under="design")

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [finding["code"] for finding in envelope["findings"]] == ["cel.path.outside_root"]
    assert envelope["payload"]["bundles"] == []
    assert tree(project, under="design") == before  # nothing written into design/


def test_a_subroot_compile_refuses_a_list_that_links_to_a_sibling_folder(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "other/dispatch.celpolicy")
    lists = project / "design" / "rules"
    listing(lists, "sub/checks_by_iteration.celpolicy", CHECKS)
    (lists / "sub" / "dispatch.celpolicy").symlink_to(lists / "other" / "dispatch.celpolicy")

    result = run(make_edge, monkeypatch, ["rules", "compile", "design/rules/sub", "--json"], cwd=project)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [(f["code"], f.get("path")) for f in envelope["findings"]] == [("cel.path.outside_root", None)]
    assert "sub/dispatch.celpolicy" in envelope["findings"][0]["message"]
    assert [(b["file"], b["bundle"]) for b in envelope["payload"]["bundles"]] == [
        ("sub/checks_by_iteration.celpolicy", ".benchhand/rules/sub/checks_by_iteration.celbundle.json")
    ]
    assert sorted(p.relative_to(project).as_posix() for p in project.rglob("*.celbundle.json")) == [
        ".benchhand/rules/sub/checks_by_iteration.celbundle.json"
    ]
    inputs = [item["path"] for item in envelope["provenance"]["inputs"] if item.get("root") is None]
    assert inputs == ["design/rules/sub/checks_by_iteration.celpolicy"]  # the linked list is never read


def test_another_distribution_in_the_package_root_gets_no_bundle(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    """For a wheel the package root is all of site-packages: it names what the stamp reads, and authorizes no
    write beside another distribution's lists."""
    site = tmp_path / "site-packages"
    other = site / "otherdist"
    listing(other, "dispatch.celpolicy")

    result = run(
        make_edge,
        monkeypatch,
        ["rules", "compile", str(other), "--json"],
        cwd=tmp_path,
        provider=PACKAGE,
        package_dir=site,
    )

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [finding["code"] for finding in envelope["findings"]] == ["rules.compile.root_invalid"]
    assert list(other.glob("*.celbundle.json")) == []


def test_benchhands_own_shipped_lists_get_their_bundles_beside_them(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    site = tmp_path / "site-packages"
    shipped = site / "benchhand_core" / "flow" / "data"
    listing(shipped, "dispatch.celpolicy")
    listing(site / "otherdist", "dispatch.celpolicy")
    monkeypatch.setattr(rules_compile, "PACKAGED_RULES", shipped)  # the wheel's copy of benchhand_core

    result = run(
        make_edge,
        monkeypatch,
        ["rules", "compile", str(shipped), "--json"],
        cwd=tmp_path,
        provider=PACKAGE,
        package_dir=site,
    )

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (0, "ok"), result.output
    assert [b["bundle"] for b in envelope["payload"]["bundles"]] == ["dispatch.celbundle.json"]
    assert ("package", "benchhand_core/flow/data/dispatch.celpolicy") in [
        (item.get("root"), item["path"]) for item in envelope["provenance"]["inputs"]
    ]
    assert sorted(p.relative_to(site).as_posix() for p in site.rglob("*.celbundle.json")) == [
        "benchhand_core/flow/data/dispatch.celbundle.json"
    ]


def test_the_shipped_rules_folder_is_benchhand_cores_own() -> None:
    assert rules_compile.PACKAGED_RULES == Path(benchhand_core.__file__).resolve().parent / "flow" / "data"
    assert sorted(path.name for path in rules_compile.PACKAGED_RULES.glob("*.celpolicy"))


def test_a_refused_list_in_a_fresh_project_leaves_no_cache_folder(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = tmp_path / "project"
    listing(project / "design" / "rules", "dispatch.celpolicy", TYPE_ERROR)

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert envelope["findings"][0]["code"] == "cel.compile.failed"
    assert not (project / ".benchhand" / "rules").exists()


def test_a_refused_list_beside_a_published_one_keeps_the_published_bundle(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.celpolicy")
    listing(project / "design" / "rules", "bad/dispatch.celpolicy", TYPE_ERROR)

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    assert envelope_of(result)["status"] == "error"
    assert sorted(
        p.relative_to(project).as_posix() for p in (project / ".benchhand" / "rules").rglob("*")
    ) == [
        ".benchhand/rules/dispatch.celbundle.json"  # the refused list's bad/ folder is gone again
    ]


def test_the_default_root_outside_a_project_prints_the_refusal_envelope(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=tmp_path)

    assert result.exit_code == 1
    envelope = envelope_of(result)  # stdout is the one envelope
    assert (envelope["status"], [f["code"] for f in envelope["findings"]]) == (
        "refused",
        ["cli.project_required"],
    )
    assert "--project" in envelope["findings"][0]["action"]
    assert [(a["tool"], a["needs_user"]) for a in envelope["next_actions"]] == [("rules.compile", True)]
