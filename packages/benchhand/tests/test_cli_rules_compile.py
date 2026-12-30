# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand rules compile`` (spec 009, FR-043 to FR-045, SC-008, SC-012; bead bhn-tkym). Every case runs the
command through Typer and the chain, with the compile tool built from ``tools/celcheck/`` and selected through
``BENCHHAND_CELCHECK`` as spec 002's lookup allows (no wheel is installed in these runs).

A bundle carries no MAC and no per-user key (ADR-0026, FR-043), so SC-008's "same MAC bytes" is the project's
bundles in ``rules/`` being equal byte for byte, with no ``.celbundle.mac`` file among them."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import benchhand
import benchhand_contracts
import benchhand_core
import pytest
from benchhand.cli import edge as edge_module
from benchhand.cli import main
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge, Host
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost, rules_compile
from benchhand_core.cel import compile as celcompile
from benchhand_core.cel.bundle import Origin, RuleListSource, load_bundle
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.project.open import (
    ENCLOSING_REPO,
    OLD_LAYOUT,
    Opened,
    Refused,
    inspect_project,
    open_project,
)
from benchhand_core.providers import builtin, discovery
from benchhand_core.storage import atomic
from repo_support import CHECKOUT
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
REPO_ROOT = CHECKOUT
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel"
DISPATCH = FIXTURES / "stale" / "dispatch.cel.toml"
CHECKS = FIXTURES / "explanations" / "checks-all-explained.cel.toml"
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
    """A project its ``benchhand.toml`` marks, which no open has recorded yet: its own lists under ``rules/``, and
    other files that must stay as they are."""
    for file in files:
        listing(root / "rules", file)
    for name in ("benchhand.toml", "parts/LMP-0001/part.toml", "out/lamp.bin", ".benchhand/flow.json"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(f"# untouched {name}\n".encode())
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


def run(  # noqa: PLR0913  (a command line, where it runs, and the roots it runs with)
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    *,
    cwd: Path,
    provider: Path | None = None,
    package_dir: Path | None = None,
) -> Result:
    """Run ``benchhand <args>`` in ``cwd``, with ``provider`` the ``site-packages`` an installed provider lies in,
    which the host gives the edge as discovery's search folder (the ``provider`` root is the package folders
    discovery verifies below it, spec 002, FR-046), and ``package_dir`` the first folder of the ``package`` root, by
    default the production one, ``benchhand_core``."""
    monkeypatch.chdir(cwd)
    edge = make_edge(args, package_dir=package_dir, provider_dirs=() if provider is None else (provider,))
    return CliRunner().invoke(cli_app, args, obj=edge)


def policy_manifest(folder: Path, name: str = "acme-policy", kinds: str = "policy") -> Path:
    """A provider's manifest in ``folder`` that declares the kind ``kinds``, with one hook of it."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "benchhand-provider.toml"
    path.write_text(
        f'name = "{name}"\nversion = "1.0.0"\nkinds = ["{kinds}"]\ncommand = ["python", "provider.py"]\n'
        f'[protocol]\nmin = 1\nmax = 1\n[[hooks]]\nkind = "{kinds}"\nid = "evaluate"\n'
        '[environment]\nkind = "system"\n[needs]\nfreecad = false\nchromium = false\nnetwork = false\n'
    )
    return path


def listed_policy(user_config: Path, folder: Path, kinds: str = "policy") -> Path:
    """A provider in ``folder`` that the user's ``benchhand.toml`` lists, through a link in the user's folder, as a
    listed location lies under the file that lists it: discovery follows the link to ``folder``. The stamp names its
    manifest only when ``folder`` lies under a root of the call, such as the user's folder itself: a site-packages
    folder is none (spec 002, FR-046)."""
    policy_manifest(folder, kinds=kinds)
    (user_config / "providers").mkdir(exist_ok=True)
    (user_config / "providers" / "acme").symlink_to(folder)
    location = "providers/acme/benchhand-provider.toml"
    (user_config / "benchhand.toml").write_text(f"[providers]\nmanifests = {json.dumps([location])}\n")
    return folder


def registered_policy(
    site: Path, package: str, monkeypatch: pytest.MonkeyPatch, name: str = "acme-policy"
) -> Path:
    """A distribution installed in ``site``, on ``sys.path``, whose package ``package`` registers the policy provider
    ``name`` under the ``benchhand.providers`` entry point, with its manifest in the package's folder."""
    info = site / f"{package}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {package}\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(f"[benchhand.providers]\n{name} = {package}:provider\n")
    policy_manifest(site / package, name=name)
    monkeypatch.syspath_prepend(str(site))
    return site / package


def envelope_of(result: Result) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(result.stdout)
    return document


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_synthetic_provider_bundles_load(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    provider = listed_policy(user_config_dir, user_config_dir / "acme")
    listing(provider, "dispatch.cel.toml")
    listing(provider, "checks_by_iteration.cel.toml", CHECKS)

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path)

    assert result.exit_code == 0, result.output
    assert [(b["file"], b["reason"], b["bundle"]) for b in envelope_of(result)["payload"]["bundles"]] == [
        ("checks_by_iteration.cel.toml", "requested", "checks_by_iteration.celbundle.json"),
        ("dispatch.cel.toml", "requested", "dispatch.celbundle.json"),
    ]
    assert sorted(path.name for path in provider.glob("*.celbundle.json")) == [
        "checks_by_iteration.celbundle.json",
        "dispatch.celbundle.json",
    ]
    host = CelHost(SCOPES)
    for kind, file in (
        (RuleListKind.checks_by_iteration, "checks_by_iteration.cel.toml"),
        (RuleListKind.dispatch, "dispatch.cel.toml"),
    ):
        loaded = load_bundle(
            host, RuleListSource(Origin.provider, kind, file, provider)
        )  # raises on a refusal
        assert loaded.compiled is None  # the bundle the command wrote stood as it was: nothing compiled again


def test_missing_tool_exits_2(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, user_config_dir: Path
) -> None:
    provider = listed_policy(user_config_dir, user_config_dir / "acme")
    listing(provider, "dispatch.cel.toml")

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider)], cwd=tmp_path)

    assert result.exit_code == 2
    assert result.stdout.splitlines()[0].startswith("error infra.celcheck.missing ")
    assert any(line.startswith("  fix: ") for line in result.stdout.splitlines())
    assert list(provider.glob("*.celbundle.json")) == []


def test_project_list_matches_host_compile(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    names = ("dispatch.cel.toml", "sub/dispatch.cel.toml")
    ran = project_with(tmp_path / "ran", *names)
    loaded = project_with(tmp_path / "loaded", *names)
    before = tree(ran)

    result = run(make_edge, monkeypatch, ["rules", "compile", str(ran / "rules"), "--json"], cwd=ran)

    assert result.exit_code == 0, result.output
    assert [b["bundle"] for b in envelope_of(result)["payload"]["bundles"]] == [
        "rules/dispatch.celbundle.json",
        "rules/sub/dispatch.celbundle.json",
    ]
    host = CelHost(SCOPES)
    compiler = celcompile.compile_rule_list
    for file in names:
        load_bundle(
            host, RuleListSource(Origin.project, RuleListKind.dispatch, file, loaded), compiler=compiler
        )
    written = bundles(ran)
    assert set(written) == {
        "rules/dispatch.celbundle.json",
        "rules/sub/dispatch.celbundle.json",
    }
    assert written == bundles(loaded)  # byte for byte; no MAC file exists (ADR-0026)
    rest = {
        name: data
        for name, data in tree(ran).items()
        if not name.endswith(".celbundle.json") and not name.startswith(".benchhand/logs/")
    }
    assert rest == before  # the lists, the sealed output and the flow state, byte for byte


def test_default_root_is_the_projects_rules(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.cel.toml")

    result = run(make_edge, monkeypatch, ["rules", "compile"], cwd=project)

    assert result.exit_code == 0, result.output
    assert result.stdout == (
        "compiled dispatch.cel.toml -> rules/dispatch.celbundle.json "
        f"(sha256 {sha256_of(project / 'rules/dispatch.celbundle.json')})\n"
    )


def test_compile_stamp_lists_inputs(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    provider = listed_policy(user_config_dir, user_config_dir / "acme")
    listing(provider, "dispatch.cel.toml")
    listing(provider, "sub/dispatch.cel.toml")

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path)

    assert result.exit_code == 0, result.output
    inputs = [(item["root"], item["path"]) for item in envelope_of(result)["provenance"]["inputs"]]
    assert inputs == [
        *(
            ("package", f"providers/builtin/{name}/benchhand-provider.toml")
            for name in sorted(builtin.SHIPPED)
        ),
        ("package", "rule_list.checks_by_iteration.binpb"),
        ("package", "rule_list.checks_by_iteration.profile.json"),
        ("package", "rule_list.dispatch.binpb"),
        ("package", "rule_list.dispatch.profile.json"),
        ("package", "rule_list.fidelity.binpb"),
        ("package", "rule_list.fidelity.profile.json"),
        ("package", "rule_list.rigor.binpb"),
        ("package", "rule_list.rigor.profile.json"),
        ("user-config", "acme/benchhand-provider.toml"),  # the manifest that authorizes the write
        ("user-config", "acme/dispatch.cel.toml"),
        ("user-config", "acme/sub/dispatch.cel.toml"),
        ("user-config", "benchhand.toml"),  # the user's file that lists it
    ]


def test_compile_audit_per_call(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.cel.toml")

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    assert result.exit_code == 0, result.output
    [audit] = (project / AUDIT_PATH).glob("*.jsonl")
    [entry] = [json.loads(line) for line in audit.read_text().splitlines()]
    assert (entry["tool"], entry["status"], entry["finding_codes"]) == ("rules.compile", "ok", [])


def test_compile_audit_not_written_keeps_the_outcome(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.cel.toml")
    (project / ".benchhand" / "logs").write_text("a file where the logs folder goes")

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert [finding["code"] for finding in envelope["findings"]] == ["chain.audit.not_written"]
    assert [b["bundle"] for b in envelope["payload"]["bundles"]] == ["rules/dispatch.celbundle.json"]


def test_a_provider_compile_whose_authorizing_manifest_is_under_no_root_is_refused(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """The listed policy provider's manifest lies under no root of the call, so the stamp can't name what authorizes
    the write: the run is refused before anything is compiled."""
    provider = listed_policy(user_config_dir, tmp_path / "elsewhere" / "acme")
    listing(provider, "dispatch.cel.toml")

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path)

    envelope = envelope_of(result)
    assert list(provider.glob("*.celbundle.json")) == []
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [finding["code"] for finding in envelope["findings"]] == [
        "rules.compile.provider_unreported",
        "chain.provenance.input_outside_roots",
    ]
    assert envelope["payload"]["bundles"] == []


def test_a_provider_compile_whose_listing_settings_the_stamp_cant_name_is_refused(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """The user's ``benchhand.toml`` that lists the policy provider links to a contained file whose path has a
    backslash, which POSIX allows in a name but a stamp can't carry: the run is refused, and the provider's folder,
    its old bundle among it, is left byte for byte."""
    provider = listed_policy(user_config_dir, user_config_dir / "acme")
    listing(provider, "dispatch.cel.toml")
    (provider / "dispatch.celbundle.json").write_text("an old bundle")
    settings = user_config_dir / "benchhand.toml"
    settings.rename(user_config_dir / "settings\\local.toml")
    settings.symlink_to("settings\\local.toml")
    before = tree(provider)

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path)

    envelope = envelope_of(result)
    assert tree(provider) == before
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [finding["code"] for finding in envelope["findings"]][0] == "rules.compile.provider_unstampable"
    assert "a benchhand.toml under the user-config root" in envelope["findings"][0]["message"]
    assert envelope["payload"]["bundles"] == []


def test_a_provider_compile_whose_manifest_the_opener_names_by_a_drive_like_profiles_path_is_refused(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """In a wheel's layout, with ``benchhand_core`` the package root, a listed policy provider lies under the
    packaged profiles at ``C:acme/``: the opener names its manifest under the package root by that drive-like path,
    which the stamp can't carry, though under the provider root its path would be one. The run is refused, and
    the provider's folder, its old bundle among it, is left byte for byte."""
    site = tmp_path / "site-packages"
    wheel(site, monkeypatch)
    profiles = site / "benchhand_contracts" / "cel"
    monkeypatch.setattr("benchhand.cli.edge.PACKAGED_PROFILES", profiles)
    provider = listed_policy(user_config_dir, profiles / "C:acme")
    listing(provider, "dispatch.cel.toml")
    (provider / "dispatch.celbundle.json").write_text("an old bundle")
    before = tree(site)

    args = ["rules", "compile", str(provider), "--json"]
    result = run(
        make_edge, monkeypatch, args, cwd=tmp_path, provider=site, package_dir=site / "benchhand_core"
    )

    envelope = envelope_of(result)
    assert tree(site) == before
    assert (result.exit_code, envelope["status"]) == (1, "error"), result.output
    assert [finding["code"] for finding in envelope["findings"]][0] == "rules.compile.provider_unstampable"
    assert "the manifest of acme-policy under the package root" in envelope["findings"][0]["message"]
    assert envelope["payload"]["bundles"] == []


def drive_like_provider(site: Path, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """In a wheel's layout, with ``benchhand_core`` the package root, a listed policy provider ``acme-policy`` that
    lies under the packaged profiles at ``C:acme/``, with a list and an old bundle: the opener names its manifest
    under the package root by a drive-like path, which the stamp can't carry."""
    wheel(site, monkeypatch)
    profiles = site / "benchhand_contracts" / "cel"
    monkeypatch.setattr("benchhand.cli.edge.PACKAGED_PROFILES", profiles)
    provider = listed_policy(user_config_dir, profiles / "C:acme")
    listing(provider, "dispatch.cel.toml")
    (provider / "dispatch.celbundle.json").write_text("an old bundle")
    return provider


def test_the_refusal_of_a_drive_like_manifest_path_names_the_leading_drive_like_prefix(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """The fix of ``rules.compile.provider_unstampable`` for ``C:acme/benchhand-provider.toml``, which has no
    backslash, names the leading drive-like prefix as well as backslashes."""
    site = tmp_path / "site-packages"
    provider = drive_like_provider(site, user_config_dir, monkeypatch)

    args = ["rules", "compile", str(provider), "--json"]
    result = run(
        make_edge, monkeypatch, args, cwd=tmp_path, provider=site, package_dir=site / "benchhand_core"
    )

    refusal = envelope_of(result)["findings"][0]
    assert refusal["code"] == "rules.compile.provider_unstampable"
    assert refusal["action"] == (
        "Give each provider manifest and benchhand.toml, and the file a link to one leads to, a path with no"
        " backslash and no leading drive-like prefix such as C:, then run the compile again."
    )


def test_a_normal_provider_compiles_beside_an_unrelated_provider_whose_manifest_the_stamp_cant_name(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """The listed policy provider at ``C:acme/`` has a manifest the stamp can't carry, but the compile of a separate,
    normally laid out provider registered under another name is not its to refuse: only the folders that can
    authorize the target are judged. The compile writes the normal provider's bundle, leaves the unrelated
    provider's folder, its old bundle among it, byte for byte, and still reports every manifest discovery read."""
    site = tmp_path / "site-packages"
    unrelated = drive_like_provider(site, user_config_dir, monkeypatch)
    normal = registered_policy(site, "otherpolicy", monkeypatch, name="other-policy")
    listing(normal, "dispatch.cel.toml")
    before = tree(unrelated)

    args = ["rules", "compile", str(normal), "--json"]
    result = run(
        make_edge, monkeypatch, args, cwd=tmp_path, provider=site, package_dir=site / "benchhand_core"
    )

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (0, "ok"), result.output
    assert [b["bundle"] for b in envelope["payload"]["bundles"]] == ["dispatch.celbundle.json"]
    assert [path.name for path in normal.glob("*.celbundle.json")] == ["dispatch.celbundle.json"]
    assert tree(unrelated) == before
    inputs = {(item.get("root"), item["path"]) for item in envelope["provenance"]["inputs"]}
    assert ("provider", "otherpolicy/benchhand-provider.toml") in inputs


@pytest.mark.usefixtures("selected")
@pytest.mark.parametrize("requested", ["normal", "sibling"])
def test_the_body_authorizes_by_exactly_the_folders_whose_authority_the_edge_judged(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    user_config_dir: Path,
    requested: str,
) -> None:
    """The edge resolves each policy provider's folder once, judges the authority of those that hold the target,
    and gives the body exactly those folders, as resolved: never the unrelated ``C:acme/`` one it didn't judge, so a
    folder replaced by a link later can't authorize a write. A sibling folder under the packaged profiles, held by
    no provider, gets no folder and is refused, its old bundle untouched."""
    site = tmp_path / "site-packages"
    unrelated = drive_like_provider(site, user_config_dir, monkeypatch)
    normal = registered_policy(site, "otherpolicy", monkeypatch, name="other-policy")
    listing(normal, "dispatch.cel.toml")
    sibling = unrelated.parent / "sibling"
    listing(sibling, "dispatch.cel.toml")
    (sibling / "dispatch.celbundle.json").write_text("an old bundle")
    before = tree(sibling)
    given: list[tuple[Path, ...]] = []
    body_folders = rules_compile._provider_folders

    def recorded(folders: Any, context: Any, project: Path | None) -> list[Path]:
        given.append(tuple(folders))
        return body_folders(folders, context, project)

    monkeypatch.setattr(rules_compile, "_provider_folders", recorded)
    root = normal if requested == "normal" else sibling

    args = ["rules", "compile", str(root), "--json"]
    result = run(
        make_edge, monkeypatch, args, cwd=tmp_path, provider=site, package_dir=site / "benchhand_core"
    )

    envelope = envelope_of(result)
    if requested == "normal":
        assert given == [(normal.resolve(),)]
        assert envelope["status"] == "ok", result.output
    else:
        assert given == [()]
        assert envelope["findings"][0]["code"] == "rules.compile.not_policy_provider"
        assert envelope["payload"]["bundles"] == []
        assert tree(sibling) == before


def test_the_package_root_of_an_installed_wheel_is_benchhand_core_not_site_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installed wheel puts ``benchhand``, ``benchhand_core`` and ``benchhand_contracts`` in one
    ``site-packages``; ``Host.current()`` mounts ``benchhand_core``'s own folder as the ``package`` root."""
    site = tmp_path / "site-packages"
    for module in (benchhand, benchhand_core, benchhand_contracts):
        init = site / module.__name__ / "__init__.py"
        init.parent.mkdir(parents=True)
        init.touch()
        monkeypatch.setattr(module, "__file__", str(init))

    host = Host.current()

    assert host.package_dir == tmp_path / "site-packages" / "benchhand_core"


# --- one write rule: each destination against the root that authorizes its kind (FR-043, FR-069) -------------

TYPE_ERROR = FIXTURES / "policy-refusals" / "condition-type.cel.toml"


def test_a_subroot_compile_refuses_a_list_that_links_to_a_sibling_folder(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "other/dispatch.cel.toml")
    lists = project / "rules"
    listing(lists, "sub/checks_by_iteration.cel.toml", CHECKS)
    (lists / "sub" / "dispatch.cel.toml").symlink_to(lists / "other" / "dispatch.cel.toml")

    result = run(make_edge, monkeypatch, ["rules", "compile", "rules/sub", "--json"], cwd=project)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [(f["code"], f.get("path")) for f in envelope["findings"]] == [("cel.path.outside_root", None)]
    assert "sub/dispatch.cel.toml" in envelope["findings"][0]["message"]
    assert [(b["file"], b["bundle"]) for b in envelope["payload"]["bundles"]] == [
        ("sub/checks_by_iteration.cel.toml", "rules/sub/checks_by_iteration.celbundle.json")
    ]
    assert sorted(p.relative_to(project).as_posix() for p in project.rglob("*.celbundle.json")) == [
        "rules/sub/checks_by_iteration.celbundle.json"
    ]
    inputs = [item["path"] for item in envelope["provenance"]["inputs"] if item.get("root") is None]
    assert inputs == ["rules/sub/checks_by_iteration.cel.toml"]  # the linked list is never read


def test_another_distribution_in_site_packages_gets_no_bundle(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    """Site-packages is only where discovery searches, never a root (spec 002, FR-046): another distribution in it,
    which registers no provider, is under no root of the call, and its lists are refused before the walk."""
    site = tmp_path / "site-packages"
    other = site / "otherdist"
    listing(other, "dispatch.cel.toml")

    result = run(
        make_edge, monkeypatch, ["rules", "compile", str(other), "--json"], cwd=tmp_path, provider=site
    )

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [finding["code"] for finding in envelope["findings"]] == ["rules.compile.root_invalid"]
    assert list(other.glob("*.celbundle.json")) == []


# --- the wheel layout: the package root and discovery's search folder are one site-packages (FR-043) ------------

PRIOR_BUNDLE = b'{"a bundle": "otherdist shipped"}\n'


def installed_elsewhere(site: Path) -> Path:
    """A distribution in ``site`` that registers no provider, with a rule list and the bundle it shipped."""
    other = site / "otherdist"
    listing(other, "dispatch.cel.toml")
    (other / "dispatch.celbundle.json").write_bytes(PRIOR_BUNDLE)
    return other


def wheel(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An installed wheel's copies of benchhand's package data in ``site``: the built-in providers, which discovery
    reads, and the CEL profiles, which the compile reads, so the stamp can name both under a root that is ``site``."""
    builtin_folder = Path(builtin.__file__).parent
    shutil.copytree(builtin_folder, site / "benchhand_core" / "providers" / "builtin")
    shutil.copytree(Path(str(PACKAGED_PROFILES)), site / "benchhand_contracts" / "cel")
    monkeypatch.setattr(
        builtin, "__file__", str(site / "benchhand_core" / "providers" / "builtin" / "__init__.py")
    )
    monkeypatch.setattr(celcompile, "PACKAGED_PROFILES", site / "benchhand_contracts" / "cel")


def wheel_run(make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, root: Path, site: Path) -> Result:
    """``rules compile ROOT`` with ``site``, laid out by ``wheel``, both the package root and the folder discovery
    searches for a provider's package: the package root holds every distribution, so it may not decide where the
    compile writes."""
    args = ["rules", "compile", str(root), "--json"]
    return run(make_edge, monkeypatch, args, cwd=site.parent, provider=site, package_dir=site)


@pytest.mark.parametrize("root", ["otherdist", "otherdist/sub", "."])
def test_an_unrelated_installed_package_is_refused_where_the_package_and_provider_roots_coincide(  # noqa: PLR0913
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
    root: str,
) -> None:
    """Another distribution's lists get no bundle, and the one it shipped stays, where both roots are one
    ``site-packages`` that holds benchhand's profiles; the policy provider listed beside it compiles under the same
    roots, and its stamp names the manifest and the settings file that authorized the write."""
    site = tmp_path / "site-packages"
    wheel(site, monkeypatch)
    acme = listed_policy(user_config_dir, site / "acmepolicy")
    listing(acme, "dispatch.cel.toml")
    other = installed_elsewhere(site)
    listing(other, "sub/dispatch.cel.toml")
    before = tree(site)

    result = wheel_run(make_edge, monkeypatch, site / root, site)

    envelope = envelope_of(result)
    assert (other / "dispatch.celbundle.json").read_bytes() == PRIOR_BUNDLE  # not overwritten
    assert sorted(path.relative_to(site).as_posix() for path in site.rglob("*.celbundle.json")) == [
        "otherdist/dispatch.celbundle.json"
    ]
    assert tree(site) == before
    assert (result.exit_code, envelope["status"]) == (1, "error"), result.output
    assert [finding["code"] for finding in envelope["findings"]] == ["rules.compile.not_policy_provider"]
    assert envelope["payload"]["bundles"] == []

    ours = envelope_of(wheel_run(make_edge, monkeypatch, acme, site))

    assert (ours["status"], ours["findings"]) == ("ok", []), ours
    assert [b["bundle"] for b in ours["payload"]["bundles"]] == ["dispatch.celbundle.json"]
    inputs = {(item.get("root"), item["path"]) for item in ours["provenance"]["inputs"]}
    assert {
        ("package", "acmepolicy/benchhand-provider.toml"),
        ("package", "benchhand_contracts/cel/rule_list.dispatch.profile.json"),
        ("user-config", "benchhand.toml"),
    } <= inputs


def test_a_registered_policy_provider_gets_its_bundles_and_its_neighbour_none(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    """An entry point's policy provider in a site-packages beside the package root that holds the profile
    manifests, outside a project: its lists compile beside them, and the unrelated package beside it, under no root
    of the call, is refused before the walk (spec 002, FR-046)."""
    site = tmp_path / "site-packages"
    provider = registered_policy(site, "acmepolicy", monkeypatch)
    listing(provider, "dispatch.cel.toml")
    other = installed_elsewhere(site)

    def compiled(root: Path) -> dict[str, Any]:
        args = ["rules", "compile", str(root), "--json"]
        return envelope_of(run(make_edge, monkeypatch, args, cwd=tmp_path, provider=site))

    ours, theirs = compiled(provider), compiled(other)

    assert (ours["status"], ours["findings"]) == ("ok", []), ours
    assert [b["bundle"] for b in ours["payload"]["bundles"]] == ["dispatch.celbundle.json"]
    assert [finding["code"] for finding in theirs["findings"]] == ["rules.compile.root_invalid"]
    assert (other / "dispatch.celbundle.json").read_bytes() == PRIOR_BUNDLE


@pytest.mark.parametrize("root", ["otherdist", "."])
def test_a_listed_policy_folder_that_holds_the_searched_site_packages_authorizes_no_write(  # noqa: PLR0913
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
    root: str,
) -> None:
    """A site-packages folder that discovery searches lies below the user's folder, with benchhand installed
    elsewhere and no provider registered in it, and the user's settings list a policy manifest at its top. The
    stamp could name that manifest under ``user-config``, but its folder holds the searched site-packages, so it
    authorizes no write in it: another distribution there gets no bundle, and the one it shipped stays, byte for
    byte (spec 009, FR-043; spec 002, FR-046)."""
    site = user_config_dir / "site-packages"
    policy_manifest(site)
    location = "site-packages/benchhand-provider.toml"
    (user_config_dir / "benchhand.toml").write_text(f"[providers]\nmanifests = {json.dumps([location])}\n")
    other = installed_elsewhere(site)
    before = tree(site)

    result = run(
        make_edge, monkeypatch, ["rules", "compile", str(site / root), "--json"], cwd=tmp_path, provider=site
    )

    envelope = envelope_of(result)
    assert tree(site) == before
    assert (other / "dispatch.celbundle.json").read_bytes() == PRIOR_BUNDLE  # not overwritten
    assert (result.exit_code, envelope["status"]) == (1, "error"), result.output
    assert [finding["code"] for finding in envelope["findings"]] == ["rules.compile.root_invalid"]


def test_a_call_outside_a_project_that_needs_no_provider_authority_reads_no_provider_manifest(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, user_config_dir: Path
) -> None:
    """``config list`` outside a project reports the loaded configuration alone, so it runs no discovery and reads
    no provider manifest: neither a built-in one nor the one the user's settings list through a link to a folder
    outside every root of the call (spec 010, FR-074)."""
    listed_policy(user_config_dir, tmp_path / "elsewhere")
    reads: list[Path] = []
    real_read = discovery.read_manifest

    def recorded(path: Path) -> Any:
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(discovery, "read_manifest", recorded)

    result = run(
        make_edge, monkeypatch, ["config", "list", "--json"], cwd=tmp_path, provider=tmp_path / "site"
    )

    assert envelope_of(result)["status"] == "ok", result.output
    assert reads == []


def test_a_compile_outside_a_project_runs_one_discovery_for_its_roots_and_its_inputs(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    """``rules compile`` outside a project discovers once: the provider package folders of that one snapshot are
    the call's ``provider`` root, and the same snapshot gives the manifests it reports and the policy folders it
    may write in (spec 009, FR-043, FR-058)."""
    site = tmp_path / "site-packages"
    provider = registered_policy(site, "acmepolicy", monkeypatch)
    listing(provider, "dispatch.cel.toml")
    runs: list[object] = []
    real_discover = discovery.discover

    def counted(*args: Any, **kwargs: Any) -> discovery.Discovery:
        runs.append(args)
        return real_discover(*args, **kwargs)

    monkeypatch.setattr(discovery, "discover", counted)

    envelope = envelope_of(
        run(
            make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path, provider=site
        )
    )

    assert (envelope["status"], envelope["findings"]) == ("ok", []), envelope
    assert len(runs) == 1
    inputs = {(item.get("root"), item["path"]) for item in envelope["provenance"]["inputs"]}
    assert {
        ("provider", "acmepolicy/benchhand-provider.toml"),
        ("provider", "acmepolicy/dispatch.cel.toml"),
    } <= inputs


def test_a_settings_file_that_authorizes_nothing_and_the_stamp_cant_name_refuses_no_compile(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """The user's ``benchhand.toml`` lists no provider and links to a contained file whose path has a backslash,
    which the stamp can't carry: the registered provider's compile still runs, and provenance reports the file it
    leaves out."""
    site = tmp_path / "site-packages"
    provider = registered_policy(site, "acmepolicy", monkeypatch)
    listing(provider, "dispatch.cel.toml")
    (user_config_dir / "settings\\local.toml").write_text("# no providers listed here\n")
    (user_config_dir / "benchhand.toml").symlink_to("settings\\local.toml")

    args = ["rules", "compile", str(provider), "--json"]
    result = run(make_edge, monkeypatch, args, cwd=tmp_path, provider=site)

    envelope = envelope_of(result)
    assert result.exit_code == 0, result.output
    assert [finding["code"] for finding in envelope["findings"]] == ["chain.provenance.field_invalid"]
    assert [b["bundle"] for b in envelope["payload"]["bundles"]] == ["dispatch.celbundle.json"]
    assert (provider / "dispatch.celbundle.json").is_file()


@pytest.mark.parametrize("kinds", ["policy", "cli"])
def test_a_provider_folder_that_holds_the_root_or_isnt_a_policy_one_authorizes_nothing(  # noqa: PLR0913
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
    kinds: str,
) -> None:
    """A manifest at the top of site-packages would open every distribution, and one that declares no policy kind
    is no policy provider: neither authorizes a write."""
    site = tmp_path / "site-packages"
    wheel(site, monkeypatch)
    other = installed_elsewhere(site)
    folder = site if kinds == "policy" else other
    listed_policy(user_config_dir, folder, kinds=kinds)
    before = tree(site)

    result = wheel_run(make_edge, monkeypatch, other, site)

    envelope = envelope_of(result)
    assert [finding["code"] for finding in envelope["findings"]] == ["rules.compile.not_policy_provider"]
    assert tree(site) == before


def test_benchhands_own_shipped_lists_get_their_bundles_beside_them(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """Shipped lists are benchhand's, whatever provider the user's settings list: their compile outside a project
    runs no discovery, so it reads no provider manifest, not even one listed outside every root of the call, which
    the stamp couldn't name (FR-058)."""
    site = tmp_path / "site-packages"
    shipped = site / "benchhand_core" / "flow" / "data"
    listing(shipped, "dispatch.cel.toml")
    listing(site / "otherdist", "dispatch.cel.toml")
    monkeypatch.setattr(rules_compile, "PACKAGED_RULES", shipped)  # the wheel's copy of benchhand_core
    listed_policy(user_config_dir, tmp_path / "elsewhere")
    reads: list[Path] = []
    real_read = discovery.read_manifest

    def recorded(path: Path) -> Any:
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(discovery, "read_manifest", recorded)

    result = run(
        make_edge,
        monkeypatch,
        ["rules", "compile", str(shipped), "--json"],
        cwd=tmp_path,
        provider=site,
        package_dir=site / "benchhand_core",
    )

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (0, "ok"), result.output
    assert [b["bundle"] for b in envelope["payload"]["bundles"]] == ["dispatch.celbundle.json"]
    assert ("package", "flow/data/dispatch.cel.toml") in [
        (item.get("root"), item["path"]) for item in envelope["provenance"]["inputs"]
    ]
    assert sorted(p.relative_to(site).as_posix() for p in site.rglob("*.celbundle.json")) == [
        "benchhand_core/flow/data/dispatch.celbundle.json"
    ]
    assert reads == []


def recorded_manifest_reads(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Each provider manifest the run's discovery reads, from now on."""
    reads: list[Path] = []
    real_read = discovery.read_manifest

    def recorded(path: Path) -> Any:
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(discovery, "read_manifest", recorded)
    return reads


@pytest.mark.parametrize("origin", ["project", "shipped"])
def test_a_compile_in_a_project_whose_root_needs_no_provider_authority_reads_no_manifest(  # noqa: PLR0913
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
    origin: str,
) -> None:
    """Inside a project the call is classified as outside one: a root of the project's lists or of benchhand's shipped
    ones needs no provider's authority, so its compile runs no discovery and reads no provider manifest, a built-in
    one or one the user's settings list, that its stamp would leave out (FR-058)."""
    project = project_with(tmp_path / "project", "dispatch.cel.toml")
    site = tmp_path / "site-packages"
    shipped = site / "benchhand_core" / "flow" / "data"
    listing(shipped, "dispatch.cel.toml")
    monkeypatch.setattr(rules_compile, "PACKAGED_RULES", shipped)
    listed_policy(user_config_dir, tmp_path / "elsewhere")
    reads = recorded_manifest_reads(monkeypatch)
    root = "rules" if origin == "project" else str(shipped)

    result = run(
        make_edge,
        monkeypatch,
        ["rules", "compile", root, "--json"],
        cwd=project,
        provider=site,
        package_dir=site / "benchhand_core",
    )

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (0, "ok"), result.output
    assert [b["file"] for b in envelope["payload"]["bundles"]] == ["dispatch.cel.toml"]
    assert reads == []


def test_a_root_classified_as_a_providers_reports_the_discovery_whatever_it_resolves_to_later(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    """The edge classifies the root once: a link to a registered policy provider's folder needs its authority, so
    the discovery runs for the call. The link then turns to benchhand's shipped lists before the body runs; the body
    keeps the edge's classification, so it reports the manifests the discovery read, and the stamp names the one
    that gave the call its ``provider`` root (FR-058)."""
    site = tmp_path / "site-packages"
    provider = registered_policy(site, "acmepolicy", monkeypatch)
    listing(provider, "dispatch.cel.toml")
    shipped = site / "benchhand_core" / "flow" / "data"
    listing(shipped, "dispatch.cel.toml")
    monkeypatch.setattr(rules_compile, "PACKAGED_RULES", shipped)
    link = tmp_path / "lists"
    link.symlink_to(provider)
    real_needs = edge_module.needs_provider_authority

    def classified_then_retargeted(root: str, project_root: Path | None) -> bool:
        needs = real_needs(root, project_root)
        link.unlink()
        link.symlink_to(shipped)
        return needs

    monkeypatch.setattr(edge_module, "needs_provider_authority", classified_then_retargeted)
    reads = recorded_manifest_reads(monkeypatch)

    result = run(
        make_edge,
        monkeypatch,
        ["rules", "compile", str(link), "--json"],
        cwd=tmp_path,
        provider=site,
        package_dir=site / "benchhand_core",
    )

    envelope = envelope_of(result)
    assert reads, "the edge's classification ran the discovery"
    inputs = {(item.get("root"), item["path"]) for item in envelope["provenance"]["inputs"]}
    assert ("provider", "acmepolicy/benchhand-provider.toml") in inputs, result.output


def test_the_shipped_rules_folder_is_benchhand_cores_own() -> None:
    assert rules_compile.PACKAGED_RULES == Path(benchhand_core.__file__).resolve().parent / "flow" / "data"
    assert sorted(path.name for path in rules_compile.PACKAGED_RULES.glob("*.cel.toml"))


def test_a_refused_list_in_a_fresh_project_leaves_no_bundle(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project")
    listing(project / "rules", "dispatch.cel.toml", TYPE_ERROR)

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert envelope["findings"][0]["code"] == "cel.compile.failed"
    assert bundles(project) == {}


def test_a_refused_list_beside_a_published_one_keeps_the_published_bundle(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    project = project_with(tmp_path / "project", "dispatch.cel.toml")
    listing(project / "rules", "bad/dispatch.cel.toml", TYPE_ERROR)

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json"], cwd=project)

    assert envelope_of(result)["status"] == "error"
    assert set(bundles(project)) == {"rules/dispatch.celbundle.json"}  # the refused list gets none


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


def test_a_v8_projects_default_compile_matches_the_host_load(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    """A project on the v8 layout, opened as ``project.open`` opens it and with no ``design/``, is the default
    root's project: its ``rules/`` list gets the bundle beside it, the bytes a host load of the same list writes."""
    ran, loaded = (v8_project(tmp_path / name) for name in ("ran", "loaded"))

    result = run(make_edge, monkeypatch, ["rules", "compile", "--json", "--project", str(ran)], cwd=tmp_path)

    assert result.exit_code == 0, result.output
    assert [b["bundle"] for b in envelope_of(result)["payload"]["bundles"]] == [
        "rules/dispatch.celbundle.json"
    ]
    source = RuleListSource(Origin.project, RuleListKind.dispatch, "dispatch.cel.toml", loaded)
    load_bundle(CelHost(SCOPES), source, compiler=celcompile.compile_rule_list)
    assert set(bundles(ran)) == {"rules/dispatch.celbundle.json"}
    assert bundles(ran) == bundles(loaded)  # byte for byte


def v8_project(folder: Path) -> Path:
    """A v8 project with one list in ``rules/``, opened with ``init``: its ``benchhand.toml`` names its id, and its
    repository and this worktree's location are recorded."""
    listing(folder / "rules", "dispatch.cel.toml")
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    assert not (folder / "design").exists()
    return folder


def refused_and_untouched(
    make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, project: Path, code: str
) -> None:
    """``project``'s folder, which the v8 opener refuses with ``code``, gets no bundle from a compile: the run is
    refused with the opener's own finding, and no file of the project's folder changes, its repository's among
    them, but the chain's audit log of the call."""
    refused = inspect_project(project)
    assert isinstance(refused, Refused), refused
    assert refused.finding.code == code
    audit = Path(AUDIT_PATH).as_posix()

    def files() -> dict[str, bytes]:
        return {name: data for name, data in tree(project).items() if not name.startswith(f"{audit}/")}

    before = files()

    result = run(
        make_edge, monkeypatch, ["rules", "compile", "--json", "--project", str(project)], cwd=project
    )

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error"), result.output
    assert [finding["code"] for finding in envelope["findings"]] == [code]
    assert envelope["payload"]["bundles"] == []
    assert files() == before


def test_a_v8_project_that_holds_the_prototypes_sealed_store_gets_no_bundle(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An opened v8 project with a good bundle, whose list then changes and which then holds ``.benchhand/sealed``,
    is refused before the compile runs, with the opener's ``project.old_layout`` (M5.7 slice (f2)): the edge binds no
    folder that holds the prototype's layout, exits 2 and writes nothing, and the bundle stays as it was."""
    project = v8_project(tmp_path / "project")
    compiled = run(make_edge, monkeypatch, ["rules", "compile", "--project", str(project)], cwd=tmp_path)
    assert compiled.exit_code == 0, compiled.output
    assert set(bundles(project)) == {"rules/dispatch.celbundle.json"}
    edited = project / "rules" / "dispatch.cel.toml"
    edited.write_bytes(edited.read_bytes() + b"\n# edited after the compile\n")
    (project / ".benchhand" / "sealed").mkdir(parents=True)
    refused = inspect_project(project)
    assert isinstance(refused, Refused) and refused.finding.code == OLD_LAYOUT
    before = tree(project)
    capsys.readouterr()

    with pytest.raises(SystemExit) as stopped:
        main(["rules", "compile", "--json", "--project", str(project)])

    envelope = json.loads(capsys.readouterr().out)
    assert (stopped.value.code, envelope["status"]) == (2, "error")
    assert OLD_LAYOUT in [finding["code"] for finding in envelope["findings"]]
    assert tree(project) == before


def test_a_v8_project_below_the_root_of_a_repository_it_isnt_opened_in_gets_no_bundle(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, selected: Path
) -> None:
    """A v8 project whose ``benchhand.toml`` names its id, in a folder below the root of a repository no open of it
    adopted, is ``git.enclosing_repo`` to the opener, and to its compile: the bundle it holds stays as it was."""
    seed = v8_project(tmp_path / "seed")
    repository = tmp_path / "repository"
    subprocess.run(["git", "init", "-q", str(repository)], check=True)  # noqa: S603, S607 - a fixed git command
    project = repository / "project"
    listing(project / "rules", "dispatch.cel.toml")
    (project / "rules" / "dispatch.celbundle.json").write_text("the bundle the project holds")
    shutil.copy(seed / "benchhand.toml", project / "benchhand.toml")

    refused_and_untouched(make_edge, monkeypatch, project, ENCLOSING_REPO)


def at_destination(
    folder: Path, destination: Path, *, default: Path, publishing: Path, before: str = ""
) -> Path:
    """A stand-in for the compile tool that runs the real one: ``publishing`` for a compile whose ``--root`` is
    ``destination``, so the tool publishes there, after the Python statements ``before``, and ``default`` for any
    other call, ``version`` among them."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "benchhand-celcheck"
    script.write_text(
        f"#!{sys.executable}\nimport os, sys\nargs = sys.argv[1:]\ntool = {str(default)!r}\n"
        f"if args[:1] == ['compile'] and os.path.realpath(args[args.index('--root') + 1]) == "
        f"{os.path.realpath(destination)!r}:\n"
        f"    tool = {str(publishing)!r}\n{textwrap.indent(textwrap.dedent(before), '    ')}\n"
        "os.execv(tool, [tool, *args])\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_a_folder_swapped_for_a_link_as_the_bundle_is_published_leaves_the_outside_bundle(  # noqa: PLR0913
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    celcheck: Path,
    user_config_dir: Path,
) -> None:
    """A provider's ``sub/`` moved away just as its bundle is published, after every check of the path, and left
    behind as a link to a sibling folder outside the provider, takes nothing there: the bundle that sibling holds
    stays as it was, and no file is made in it. The swap runs at the step that publishes into the destination,
    whichever process does it: the compile tool's run, or a host rename by path (``write_atomic``)."""
    provider = listed_policy(user_config_dir, user_config_dir / "acme")
    listing(provider, "sub/dispatch.cel.toml")
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (sibling / "dispatch.celbundle.json").write_text("the sibling's own bundle")
    sub, moved = provider / "sub", provider / "sub.moved"
    swap = f"os.rename({str(sub)!r}, {str(moved)!r})\nos.symlink({str(sibling)!r}, {str(sub)!r})\n"
    tool = at_destination(tmp_path / "tool", provider, default=celcheck, publishing=celcheck, before=swap)
    monkeypatch.setenv(celcompile.ENVIRONMENT_VARIABLE, str(tool))

    def swapped_then_written(path: Path, data: bytes, **kwargs: Any) -> None:
        exec(swap, {"os": os})  # noqa: S102 - the same swap, at a host's publish by path
        atomic.write_atomic(path, data, **kwargs)

    monkeypatch.setattr(celcompile, "write_atomic", swapped_then_written, raising=False)

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path)

    assert sub.is_symlink()  # the swap ran
    assert tree(sibling) == {"dispatch.celbundle.json": b"the sibling's own bundle"}
    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert envelope["payload"]["bundles"] == []


def test_a_provider_root_swapped_for_a_link_as_the_tool_starts_leaves_the_outside_bundle(
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    selected: Path,
    user_config_dir: Path,
) -> None:
    """A provider's folder, the compile's root, moved away after the host checked it, just as the compile tool
    starts, and left behind as a link to a sibling tree that holds a bundle at the list's path, takes nothing there:
    the tool publishes into the folder the host checked and holds open, the sibling's bundle stays as it was, and
    the compile, whose root now leads elsewhere, is refused with no bundle entry."""
    provider = listed_policy(user_config_dir, user_config_dir / "acme")
    listing(provider, "sub/dispatch.cel.toml")
    sibling = tmp_path / "sibling"
    (sibling / "sub").mkdir(parents=True)
    (sibling / "sub" / "dispatch.celbundle.json").write_text("the sibling's own bundle")
    moved = provider.with_name("acme.moved")
    started = celcompile._start
    swaps: list[Path] = []

    def swapped_then_started(*args: Any) -> Any:
        if not swaps:
            provider.rename(moved)
            provider.symlink_to(sibling)
            swaps.append(provider)
        return started(*args)

    monkeypatch.setattr(celcompile, "_start", swapped_then_started)

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path)

    assert swaps == [provider]  # the swap ran
    assert tree(sibling) == {"sub/dispatch.celbundle.json": b"the sibling's own bundle"}
    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error"), result.output
    assert [finding["code"] for finding in envelope["findings"]] == ["cel.path.outside_root"]
    assert envelope["payload"]["bundles"] == []


def test_a_failed_folder_sync_after_the_rename_is_a_failed_compile(  # noqa: PLR0913
    tmp_path: Path,
    make_edge: MakeEdge,
    monkeypatch: pytest.MonkeyPatch,
    celcheck: Path,
    celcheck_failing_sync: Path,
    user_config_dir: Path,
) -> None:
    """The sync of the destination folder after the rename fails with EIO: the bundle may be in place, but whether
    it survives a crash is unknown, so the compile is ``cel.compile.failed`` with no bundle entry. The fault is
    injected at that one sync, whichever process runs it: the compile tool's publish, or the host's folder sync
    (``storage.atomic.sync_folder``)."""
    provider = listed_policy(user_config_dir, user_config_dir / "acme")
    listing(provider, "sub/dispatch.cel.toml")
    destination = provider / "sub"
    tool = at_destination(tmp_path / "tool", provider, default=celcheck, publishing=celcheck_failing_sync)
    monkeypatch.setenv(celcompile.ENVIRONMENT_VARIABLE, str(tool))
    synced = atomic.sync_folder

    def failing_at_the_destination(folder: Path) -> None:
        if Path(folder).resolve() == destination.resolve():
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        synced(folder)

    monkeypatch.setattr(atomic, "sync_folder", failing_at_the_destination)

    result = run(make_edge, monkeypatch, ["rules", "compile", str(provider), "--json"], cwd=tmp_path)

    envelope = envelope_of(result)
    assert (result.exit_code, envelope["status"]) == (1, "error")
    assert [finding["code"] for finding in envelope["findings"]][:1] == ["cel.compile.failed"]
    assert envelope["payload"]["bundles"] == []
    assert (destination / "dispatch.celbundle.json").is_file()  # renamed before the sync that failed
