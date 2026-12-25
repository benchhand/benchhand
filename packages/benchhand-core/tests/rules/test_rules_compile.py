# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``rules.compile`` (spec 009, FR-043 to FR-045, FR-058, FR-059, FR-069; research R9) over spec 002's one
compile operation. Every case runs the production body, with the real compile tool built from ``tools/celcheck/``
(its ``celcheck`` fixture) or, where a case needs a tool that misbehaves, a script that stands in for it."""

from __future__ import annotations

import functools
import hashlib
import json
import shutil
import sys
import textwrap
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.cel import CelHost, rules_compile
from benchhand_core.cel import compile as celcompile
from benchhand_core.cel.bundle import Origin, RuleListSource, load_bundle
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.rules_compile import run_rules_compile
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    ToolReport,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.record.formats import MAX_TEXT_BYTES

from .conftest import REPO_ROOT

FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel"
DISPATCH = FIXTURES / "stale" / "dispatch.cel.toml"
TYPE_ERROR = FIXTURES / "policy-refusals" / "condition-type.cel.toml"
CHECKS = FIXTURES / "explanations" / "checks-all-explained.cel.toml"
VARIABLE = celcompile.ENVIRONMENT_VARIABLE
PROFILE_DIR = Path(str(PACKAGED_PROFILES))


@dataclass(frozen=True)
class Inputs:
    """A run's inputs as a body factory sees them, with no configuration file."""

    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)
    policy_folders: Callable[[CallContext, Path | None], tuple[Path, ...]] = lambda _context, _target: ()

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


@pytest.fixture(autouse=True)
def no_installed_wheel(monkeypatch: pytest.MonkeyPatch) -> None:
    """No ``benchhand-celcheck`` distribution is installed, whatever the environment of the run holds."""
    monkeypatch.setattr(celcompile, "_installed", lambda: None)
    monkeypatch.delenv(VARIABLE, raising=False)


@pytest.fixture
def selected(celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(VARIABLE, str(celcheck))
    return celcheck


def fake_tool(folder: Path, body: str = "", *, checker: dict[str, str] | None = None) -> Path:
    """A stand-in for the compile tool: it answers ``version`` as ``checker`` (the checker of record by default)
    and runs ``body`` (Python) for ``compile``, which then exits 0."""
    record = checker or next(
        entry
        for entry in json.loads((PROFILE_DIR / "rule_list.dispatch.profile.json").read_text())[
            "checkers_of_record"
        ]
        if entry["engine"] == "benchhand-celcheck"
    )
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "benchhand-celcheck"
    script.write_text(
        f"#!{sys.executable}\nimport json, sys, time\n"
        f"if sys.argv[1] == 'version':\n    print(json.dumps({record!r}))\n    sys.exit(0)\n"
        f"{textwrap.dedent(body)}\nsys.exit(0)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def listing(root: Path, file: str, source: Path = DISPATCH) -> Path:
    path = root / file
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, path)
    return path


PACKAGE = PROFILE_DIR.parent
"""The package root of the runs: the folder that holds the profile manifests, so the stamp can name them."""


def provider_context(
    root: Path | None, *, package_root: Path | None = PACKAGE, project_root: Path | None = None
) -> CallContext:
    """The context of a run over the provider whose folder is ``root``: its provider root is that package folder,
    as discovery verifies an installed provider's package (spec 002, FR-046)."""
    return CallContext(
        project_root=project_root,
        session_id="s",
        call_id="c",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        provider_roots=() if root is None else (root,),
        package_roots=() if package_root is None else (package_root,),
    )


def project_context(project: Path, *, provider_root: Path | None = None) -> CallContext:
    return provider_context(provider_root, project_root=project)


def compile_root(
    root: str | Path, context: CallContext, policy: Sequence[Path] = (), *, old_layout: bool = False
) -> tuple[Envelope, ToolReport]:
    """``rules.compile`` on ``root``, with ``policy`` the folders of the policy providers the host discovered, and
    ``old_layout`` for a project the run bound by ``design/``."""
    report = ToolReport(context)
    return run_rules_compile(
        str(root), context, report, lambda _target: policy, old_layout=old_layout
    ), report


def run(root: Path) -> Envelope:
    """``rules.compile`` on a policy provider's folder."""
    return compile_root(root, provider_context(root), (root,))[0]


def findings_of(envelope: Envelope) -> list[tuple[str, str | None, int | None, int | None]]:
    return [(f.code, f.host_path or f.path, f.line, f.column) for f in envelope.findings]


def bundles_of(envelope: Envelope) -> list[dict[str, Any]]:
    assert envelope.payload is not None
    return list(dict(envelope.payload)["bundles"])


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def written(root: Path) -> set[str]:
    return {path.relative_to(root).as_posix() for path in root.rglob("*.celbundle.json")}


# --- a policy provider's lists, their bundles beside them (FR-043, 002 FR-013) ---------------------------------


def test_provider_lists_compile_beside_them(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    listing(provider, "checks_by_iteration.cel.toml", CHECKS)

    envelope = run(provider)

    assert (envelope.status, findings_of(envelope)) == (EnvelopeStatus.ok, [])
    assert bundles_of(envelope) == [
        {
            "file": "checks_by_iteration.cel.toml",
            "reason": "requested",
            "bundle": "checks_by_iteration.celbundle.json",
            "sha256": sha256_of(provider / "checks_by_iteration.celbundle.json"),
        },
        {
            "file": "dispatch.cel.toml",
            "reason": "requested",
            "bundle": "dispatch.celbundle.json",
            "sha256": sha256_of(provider / "dispatch.celbundle.json"),
        },
    ]
    assert written(provider) == {"checks_by_iteration.celbundle.json", "dispatch.celbundle.json"}


def test_a_list_in_a_folder_gets_its_bundle_in_that_folder(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "sub/dispatch.cel.toml")

    envelope = run(provider)

    assert [b["bundle"] for b in bundles_of(envelope)] == ["sub/dispatch.celbundle.json"]
    assert written(provider) == {"sub/dispatch.celbundle.json"}


def test_a_type_error_gives_its_place_and_the_other_list_still_compiles(
    tmp_path: Path, selected: Path
) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    listing(provider, "bad/dispatch.cel.toml", TYPE_ERROR)

    envelope = run(provider)

    assert envelope.status == EnvelopeStatus.error
    assert findings_of(envelope) == [
        ("cel.compile.failed", "provider:bad/dispatch.cel.toml", None, None),
        ("cel.check.failed", "provider:bad/dispatch.cel.toml", 10, 1),
    ]
    assert [b["file"] for b in bundles_of(envelope)] == ["dispatch.cel.toml"]
    assert written(provider) == {"dispatch.celbundle.json"}


def test_an_empty_root_is_ok_with_an_info_finding(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    provider.mkdir(parents=True)

    envelope = run(provider)

    assert (envelope.status, bundles_of(envelope)) == (EnvelopeStatus.ok, [])
    assert [(f.code, f.severity.value) for f in envelope.findings] == [("rules.compile.no_lists", "info")]


def test_a_root_that_is_no_directory_is_refused(tmp_path: Path, selected: Path) -> None:
    envelope = run(tmp_path / "absent")

    assert (envelope.status, [f.code for f in envelope.findings]) == (
        EnvelopeStatus.error,
        ["rules.compile.root_invalid"],
    )


def test_a_relative_root_needs_a_project(tmp_path: Path, selected: Path) -> None:
    envelope = compile_root("rules", provider_context(tmp_path))[0]

    assert [f.code for f in envelope.findings] == ["rules.compile.root_invalid"]


@pytest.fixture
def walked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each folder the run lists, which a refused root keeps empty."""
    seen: list[str] = []
    real = rules_compile.os.walk

    def walk(top: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append(str(top))
        return real(top, *args, **kwargs)

    monkeypatch.setattr(rules_compile.os, "walk", walk)
    return seen


def refused_root(envelope: Envelope) -> tuple[EnvelopeStatus, list[str]]:
    return envelope.status, [f.code for f in envelope.findings]


def test_root_escapes_are_refused_before_the_walk(tmp_path: Path, selected: Path, walked: list[str]) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    elsewhere = tmp_path / "elsewhere"
    listing(elsewhere, "dispatch.cel.toml")
    (provider / "out").symlink_to(elsewhere)
    project = project_with(tmp_path / "project", "dispatch.cel.toml")

    dotted = compile_root(f"{provider}/../../elsewhere", provider_context(provider), (provider,))[0]
    absolute = compile_root(elsewhere, provider_context(provider), (provider,))[0]
    linked = compile_root(provider / "out", provider_context(provider), (provider,))[0]
    relative = compile_root("../elsewhere", project_context(project))[0]
    linked_list = project / "rules" / "out"
    linked_list.symlink_to(elsewhere)
    from_lists = compile_root("rules/out", project_context(project))[0]

    for envelope in (dotted, absolute, linked, relative, from_lists):
        assert refused_root(envelope) == (EnvelopeStatus.error, ["rules.compile.root_invalid"])
    assert walked == []
    assert written(tmp_path) == set()


@pytest.mark.parametrize("root", ["design", ".", ".benchhand", "out"])
def test_a_project_folder_outside_rules_is_refused(
    tmp_path: Path, selected: Path, walked: list[str], root: str
) -> None:
    project = project_with(tmp_path / "project", "dispatch.cel.toml", "sub/dispatch.cel.toml")
    before = tree(project)

    envelope = compile_root(root, project_context(project, provider_root=project))[0]

    assert refused_root(envelope) == (EnvelopeStatus.error, ["rules.compile.root_invalid"])
    assert walked == []
    assert tree(project) == before  # the whole project, byte for byte


def test_a_list_named_for_no_kind_is_a_finding_and_no_entry(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    listing(provider, "extras.cel.toml")

    envelope = run(provider)

    assert envelope.status == EnvelopeStatus.error
    assert [f.code for f in envelope.findings] == ["rules.compile.kind_unknown"]
    assert [b["file"] for b in bundles_of(envelope)] == ["dispatch.cel.toml"]


# --- a project's own lists: the compile a host load runs (FR-043, owner 009 Q6) --------------------------------


def project_with(root: Path, *files: str) -> Path:
    """A project on the old layout, which ``design/`` marks: its own lists under ``rules/``, and other files that
    must stay as they are. Its compile runs as a run that bound it by ``design/`` does (``old_layout``)."""
    for file in files:
        listing(root / "rules", file)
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


def bundles(root: Path) -> dict[str, bytes]:
    """Each bundle of the project's ``rules/``, which sit beside their lists."""
    return {
        name: data for name, data in tree(root, under="rules").items() if name.endswith(".celbundle.json")
    }


def test_project_list_matches_host_compile(tmp_path: Path, selected: Path) -> None:
    names = ("dispatch.cel.toml", "sub/dispatch.cel.toml")
    ran = project_with(tmp_path / "ran", *names)
    loaded = project_with(tmp_path / "loaded", *names)
    before = tree(ran)

    envelope, _report = compile_root("rules", project_context(ran), old_layout=True)

    assert (envelope.status, findings_of(envelope)) == (EnvelopeStatus.ok, [])
    assert bundles_of(envelope) == [
        {
            "file": file,
            "reason": "requested",
            "bundle": f"rules/{file.replace('.cel.toml', '.celbundle.json')}",
            "sha256": sha256_of(ran / "rules" / file.replace(".cel.toml", ".celbundle.json")),
        }
        for file in names
    ]
    host = CelHost({ScopeSlot.dispatch: "rule_list.dispatch"})
    compiler = functools.partial(celcompile.compile_rule_list, old_layout=True)
    for file in names:
        source = RuleListSource(Origin.project, RuleListKind.dispatch, file, loaded)
        load_bundle(host, source, compiler=compiler)
    assert bundles(ran) == bundles(loaded)
    assert set(bundles(ran)) == {
        "rules/dispatch.celbundle.json",
        "rules/sub/dispatch.celbundle.json",
    }
    after = {name: data for name, data in tree(ran).items() if not name.endswith(".celbundle.json")}
    assert after == before  # the lists, the sealed output and the flow state, byte for byte


def test_a_root_below_rules_compiles_its_lists_at_their_path_from_rules(
    tmp_path: Path, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.cel.toml", "sub/dispatch.cel.toml")

    envelope, _report = compile_root(project / "rules" / "sub", project_context(project), old_layout=True)

    assert [(b["file"], b["reason"]) for b in bundles_of(envelope)] == [
        ("sub/dispatch.cel.toml", "requested")
    ]
    assert set(bundles(project)) == {"rules/sub/dispatch.celbundle.json"}


# --- the tool: found first, trusted, of record (FR-044, FR-045) -----------------------------------------------


def test_a_missing_tool_is_the_only_finding_and_writes_no_bundle(tmp_path: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")

    envelope = run(provider)

    assert (envelope.status, [f.code for f in envelope.findings]) == (
        EnvelopeStatus.error,
        ["infra.celcheck.missing"],
    )
    assert envelope.payload is None
    assert written(provider) == set()


def test_a_tool_that_is_not_of_record_is_the_only_finding_and_writes_no_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    listing(provider, "checks_by_iteration.cel.toml", CHECKS)
    other = {"engine": "benchhand-celcheck", "version": "0.0.1", "cel_go": "v0.0.1"}
    monkeypatch.setenv(VARIABLE, str(fake_tool(tmp_path / "tool", checker=other)))

    envelope = run(provider)

    assert (envelope.status, [f.code for f in envelope.findings]) == (
        EnvelopeStatus.error,
        ["infra.celcheck.version"],
    )
    assert written(provider) == set()


def test_repository_build_needs_selection(
    tmp_path: Path, celcheck: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    monkeypatch.chdir(tmp_path)  # a build in the working folder and on PATH is never taken
    shutil.copy(celcheck, tmp_path / "benchhand-celcheck")
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin")

    envelope = run(provider)

    assert [f.code for f in envelope.findings] == ["infra.celcheck.missing"]
    assert written(provider) == set()


def test_untrusted_binary_refused(tmp_path: Path, celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    log = tmp_path / "ran"
    inside = fake_tool(provider / "bin", f"open({str(log)!r}, 'w').write('ran')")
    monkeypatch.setenv(VARIABLE, str(inside))  # a build inside the provider's own tree

    in_tree = run(provider)
    monkeypatch.setenv(VARIABLE, "tool/benchhand-celcheck")  # and a path that isn't absolute
    relative = run(provider)

    assert [f.code for f in in_tree.findings] == ["infra.celcheck.missing"]
    assert [f.code for f in relative.findings] == ["infra.celcheck.missing"]
    assert not log.exists()
    assert written(provider) == set()


def test_a_tool_not_of_record_is_refused_for_an_empty_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = tmp_path / "site" / "provider"
    provider.mkdir(parents=True)
    other = {"engine": "benchhand-celcheck", "version": "0.0.1", "cel_go": "v0.0.1"}
    monkeypatch.setenv(VARIABLE, str(fake_tool(tmp_path / "tool", checker=other)))

    envelope = run(provider)

    assert refused_root(envelope) == (EnvelopeStatus.error, ["infra.celcheck.version"])
    assert envelope.payload is None


def test_a_selected_build_inside_the_loaded_project_is_refused_for_a_provider_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    project = project_with(tmp_path / "project")
    log = tmp_path / "ran"
    monkeypatch.setenv(VARIABLE, str(fake_tool(project / "bin", f"open({str(log)!r}, 'w').write('ran')")))

    envelope = compile_root(provider, project_context(project, provider_root=provider), (provider,))[0]

    assert refused_root(envelope) == (EnvelopeStatus.error, ["infra.celcheck.missing"])
    assert not log.exists()
    assert written(provider) == set()


# --- confinement (FR-069, security S5) ------------------------------------------------------------------------


def test_link_leaving_root_refused(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    elsewhere = listing(tmp_path / "elsewhere", "dispatch.cel.toml", CHECKS)
    (provider / "checks_by_iteration.cel.toml").symlink_to(elsewhere)
    (provider / "rigor.cel.toml").symlink_to(tmp_path / "elsewhere" / "absent.cel.toml")

    envelope = run(provider)

    assert envelope.status == EnvelopeStatus.error
    assert sorted(findings_of(envelope)) == [
        ("cel.path.outside_root", None, None, None),
        ("cel.path.outside_root", None, None, None),
    ]
    assert [b["file"] for b in bundles_of(envelope)] == ["dispatch.cel.toml"]
    assert written(tmp_path / "elsewhere") == set()
    assert written(provider) == {"dispatch.celbundle.json"}


def test_bundle_write_stays_in_the_root(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    victim = tmp_path / "victim"
    victim.write_text("not a bundle")
    (provider / "dispatch.celbundle.json").symlink_to(victim)

    envelope = run(provider)

    assert victim.read_text() == "not a bundle"
    assert (provider / "dispatch.celbundle.json").is_symlink()
    assert envelope.status == EnvelopeStatus.error
    # the tool's publish never replaces a file that isn't regular, and the host relays its refusal (FR-046)
    assert findings_of(envelope) == [
        ("cel.compile.failed", "provider:dispatch.cel.toml", None, None),
        ("cel.path.outside_root", "provider:dispatch.cel.toml", None, None),
    ]
    assert bundles_of(envelope) == []


def test_a_provider_folder_moved_during_the_compile_gets_no_entry_and_the_other_tree_no_bundle(
    tmp_path: Path, selected: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The destination checked before the tool ran is the one it published into: a provider folder moved away once
    the tool is done, and left behind as a link to another tree, is refused with no entry; the bundle stays in the
    folder the tool opened, and the tree the link leads to gets nothing."""
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    moved = tmp_path / "site" / "moved"
    other = tmp_path / "other"
    other.mkdir()
    (other / "kept.txt").write_text("unrelated")
    before = tree(provider)
    real_judge = celcompile._judge_run

    def judged_then_moved(*args: Any) -> None:
        real_judge(*args)
        provider.rename(moved)
        provider.symlink_to(other)

    monkeypatch.setattr(celcompile, "_judge_run", judged_then_moved)

    envelope = run(provider)

    assert (envelope.status, findings_of(envelope)) == (
        EnvelopeStatus.error,
        [("cel.path.outside_root", None, None, None)],
    )
    assert "no longer resolves to the folder it was checked as" in envelope.findings[0].message
    assert bundles_of(envelope) == []
    assert set(tree(moved)) == {*before, "dispatch.celbundle.json"}
    assert tree(other) == {"kept.txt": b"unrelated"}


def test_a_provider_folder_swapped_for_a_link_during_the_version_check_is_refused_with_no_publication(
    tmp_path: Path, selected: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The destination is captured before the version check runs: a provider folder moved away during the check,
    and left behind as a link to another tree, is refused, and no bundle is written into either tree."""
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    moved = tmp_path / "site" / "moved"
    other = listing(tmp_path / "other", "dispatch.cel.toml").parent
    before = tree(other)
    real_confirm = celcompile._confirm_version

    def confirmed_then_moved(*args: Any) -> None:
        real_confirm(*args)
        provider.rename(moved)
        provider.symlink_to(other)

    monkeypatch.setattr(celcompile, "_confirm_version", confirmed_then_moved)

    envelope = run(provider)

    assert (envelope.status, findings_of(envelope)) == (
        EnvelopeStatus.error,
        [("cel.path.outside_root", None, None, None)],
    )
    assert bundles_of(envelope) == []
    assert set(tree(moved)) == {"dispatch.cel.toml"}
    assert tree(other) == before


def test_directory_link_not_followed(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    elsewhere = tmp_path / "elsewhere"
    listing(elsewhere, "dispatch.cel.toml")
    (provider / "out").symlink_to(elsewhere)
    (provider / "again").symlink_to(provider)  # a link that stays inside is reached by its target, once

    envelope = run(provider)

    assert [(f.code, f.severity.value) for f in envelope.findings] == [("cel.path.outside_root", "error")]
    assert [b["file"] for b in bundles_of(envelope)] == ["dispatch.cel.toml"]
    assert written(elsewhere) == set()


# --- the bounds of spec 002 (FR-048, FR-069, security S7) -----------------------------------------------------


def test_list_source_limit(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    big = listing(provider, "big/dispatch.cel.toml")
    big.write_bytes(big.read_bytes() + b"#" * MAX_TEXT_BYTES)

    envelope = run(provider)

    assert envelope.status == EnvelopeStatus.error
    assert findings_of(envelope) == [("cel.limit.exceeded", "provider:big/dispatch.cel.toml", None, None)]
    assert [b["file"] for b in bundles_of(envelope)] == ["dispatch.cel.toml"]
    assert written(provider) == {"dispatch.celbundle.json"}


def test_compile_timeout_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    monkeypatch.setenv(VARIABLE, str(fake_tool(tmp_path / "tool", "time.sleep(60)")))
    monkeypatch.setattr(celcompile, "COMPILE_TIMEOUT_SECONDS", 0.5)

    envelope = run(provider)

    assert (envelope.status, findings_of(envelope)) == (
        EnvelopeStatus.error,
        [("cel.compile.timeout", "provider:dispatch.cel.toml", None, None)],
    )
    assert bundles_of(envelope) == []
    assert written(provider) == set()


def test_compile_diagnostic_has_no_raw_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    refusal = {"code": "cel.check.failed", "line": 8, "column": 7, "message": "seeded-secret-in-stdout"}
    body = f"sys.stderr.write('seeded-secret-in-stderr')\nprint({json.dumps(refusal)!r})\nsys.exit(1)"
    monkeypatch.setenv(VARIABLE, str(fake_tool(tmp_path / "tool", body)))

    envelope = run(provider)

    assert findings_of(envelope) == [
        ("cel.compile.failed", "provider:dispatch.cel.toml", None, None),
        ("cel.check.failed", "provider:dispatch.cel.toml", 8, 7),
    ]
    assert "seeded-secret" not in envelope.model_dump_json()


# --- the stamp (FR-058) ---------------------------------------------------------------------------------------


PROFILE_FILES = [
    ("package", f"cel/rule_list.{kind.value}.{extension}")
    for kind in RuleListKind
    for extension in ("profile.json", "binpb")
]
"""The manifest and descriptor set of each rule-list scope, which the version preflight reads, in the order it reads."""


def stamped(report: ToolReport) -> list[tuple[str | None, str]]:
    report.freeze()
    return [(item.root.value if item.root is not None else None, item.path) for item in report.inputs]


def test_the_stamp_lists_each_profile_file_and_each_list_under_its_root(
    tmp_path: Path, selected: Path
) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    listing(provider, "sub/dispatch.cel.toml")
    context = provider_context(provider, package_root=PROFILE_DIR.parent)

    envelope, report = compile_root(provider, context, (provider,))

    assert envelope.status == EnvelopeStatus.ok
    assert stamped(report) == [
        *PROFILE_FILES,
        # the stamp names a provider's file from its package folder's name on (spec 011, FR-065)
        ("provider", "provider/dispatch.cel.toml"),
        ("provider", "provider/sub/dispatch.cel.toml"),
    ]
    assert report.refusals == []


def test_the_stamp_names_a_project_list_by_its_project_path(tmp_path: Path, selected: Path) -> None:
    project = project_with(tmp_path / "project", "dispatch.cel.toml")
    context = CallContext(
        project_root=project,
        session_id="s",
        call_id="c",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        package_roots=(PROFILE_DIR.parent,),
    )

    _envelope, report = compile_root("rules", context)

    assert stamped(report) == [*PROFILE_FILES, (None, "rules/dispatch.cel.toml")]


def test_a_list_alias_to_a_name_the_stamp_cant_carry_is_refused_and_publishes_nothing(
    tmp_path: Path, selected: Path
) -> None:
    """A list named by a valid alias that links to a file whose name has a backslash would compile under the
    alias, while its stamp entry, the resolved name, breaks the input contract and would be left out: the list is
    refused before it compiles, and no bundle is published (FR-058)."""
    provider = tmp_path / "site" / "provider"
    listing(provider, "lists\\dispatch.txt")
    (provider / "dispatch.cel.toml").symlink_to("lists\\dispatch.txt")

    envelope, _report = compile_root(provider, provider_context(provider), (provider,))

    assert (envelope.status, findings_of(envelope)) == (
        EnvelopeStatus.error,
        [("rules.compile.list_unstampable", "provider:dispatch.cel.toml", None, None)],
    )
    assert bundles_of(envelope) == []
    assert written(provider) == set()


def test_a_manifest_outside_every_root_stops_the_run(tmp_path: Path, selected: Path) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    listing(provider, "sub/dispatch.cel.toml")

    envelope, report = compile_root(provider, provider_context(provider, package_root=None), (provider,))

    assert (envelope.status, findings_of(envelope)) == (
        EnvelopeStatus.error,
        [("rules.compile.manifest_unreported", None, None, None)],
    )
    assert envelope.payload is None
    assert written(provider) == set()
    assert [f.code for f in report.refusals] == ["chain.provenance.input_outside_roots"]


def test_a_profile_the_report_refused_is_never_opened_another_way(
    tmp_path: Path, selected: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A profile file the call's report refuses ends the run on that refusal: the version check doesn't fall back
    to the scope's name and read the packaged profile itself, which would read the file the report refused, and,
    on a FIFO there, block before any bound applies."""
    profiles = tmp_path / "package" / "cel"
    shutil.copytree(PROFILE_DIR, profiles)
    monkeypatch.setattr(celcompile, "PACKAGED_PROFILES", profiles)
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    opened: list[Path] = []
    real_open = Path.open

    def recorded(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.is_relative_to(profiles):
            opened.append(path)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", recorded)

    envelope, report = compile_root(provider, provider_context(provider, package_root=None), (provider,))

    assert opened == []
    assert findings_of(envelope) == [("rules.compile.manifest_unreported", None, None, None)]
    assert [f.code for f in report.refusals] == ["chain.provenance.input_outside_roots"]
    assert written(provider) == set()


def test_a_profile_replaced_after_the_stamp_read_is_not_the_one_compiled_against(
    tmp_path: Path, selected: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each scope's profile is read once, through the call's report: a manifest replaced after that read, before
    the version check and the compile, changes neither, so the tool compiles against the bytes the stamp names."""
    profiles = tmp_path / "package" / "cel"
    shutil.copytree(PROFILE_DIR, profiles)
    monkeypatch.setattr(celcompile, "PACKAGED_PROFILES", profiles)
    manifest = profiles / "rule_list.dispatch.profile.json"
    stamped_bytes = manifest.read_bytes()
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    real_check = rules_compile.tool_is_of_record

    def replaced_then_checked(*args: Any) -> bool:
        manifest.write_bytes(stamped_bytes + b"\n")  # still a valid manifest, other bytes
        return real_check(*args)

    used: list[bytes] = []
    real_write = celcompile._write_profile

    def recorded(source: RuleListSource, profile: Any, work: Path) -> Path:
        used.append(profile.manifest_bytes)
        return real_write(source, profile, work)

    monkeypatch.setattr(rules_compile, "tool_is_of_record", replaced_then_checked)
    monkeypatch.setattr(celcompile, "_write_profile", recorded)
    context = provider_context(provider, package_root=profiles.parent)

    envelope, report = compile_root(provider, context, (provider,))

    assert (envelope.status, findings_of(envelope)) == (EnvelopeStatus.ok, [])
    report.freeze()
    digests = {item.path: item.sha256 for item in report.inputs}
    assert digests["cel/rule_list.dispatch.profile.json"] == hashlib.sha256(stamped_bytes).hexdigest()
    assert used == [stamped_bytes]


# --- the chain (spec 011) -------------------------------------------------------------------------------------


@pytest.fixture
def chain(tmp_path: Path) -> Any:
    """The chain over the production wiring, whose run discovered one policy provider, ``site/provider``."""
    flags = defined_flags(REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml")
    inputs = Inputs(policy_folders=lambda _context, _target: (tmp_path / "site" / "provider",))
    return build_chain(inputs, defined_flags=flags, enabled_flags=())[1]


def test_the_tool_runs_through_the_chain_and_stamps_every_profile_file_it_read(
    tmp_path: Path, selected: Path, chain: Any
) -> None:
    provider = tmp_path / "site" / "provider"
    listing(provider, "dispatch.cel.toml")
    arguments = json.dumps({"root": str(provider)}).encode()

    result = chain.call("rules.compile", arguments, provider_context(provider, package_root=PACKAGE))

    assert (result.status, findings_of(result)) == (EnvelopeStatus.ok, [])
    assert [b["file"] for b in bundles_of(result)] == ["dispatch.cel.toml"]
    assert result.provenance is not None
    inputs = result.provenance.model_dump(mode="json", exclude_none=True)["inputs"]
    expected = [*PROFILE_FILES, ("provider", "provider/dispatch.cel.toml")]
    assert sorted((i["root"], i["path"]) for i in inputs) == sorted(expected)
    for item in inputs:
        if item["root"] == "package":
            data = (PACKAGE / item["path"]).read_bytes()
            assert item["sha256"] == hashlib.sha256(data).hexdigest()
