# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The input-file report (FR-066, C4): every settings and manifest file discovery read, checked against disk at each call, and adopted or refused when changed afterwards."""

from __future__ import annotations

import dataclasses
import hashlib
import os
import threading
from pathlib import Path
from typing import Any

import benchhand_core.cel.rules_compile as rules_compile_module
import benchhand_core.middleware.containment as containment_module
import pytest
from benchhand_contracts import ProvenanceStamp, violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.cel.rules_compile import run_rules_compile
from benchhand_core.middleware import BoundTool, CallState, Chain, ChainSlots, Envelope
from benchhand_core.middleware.chain import _steps_for
from benchhand_core.middleware.containment import (
    InputOutsideRoots,
    NamedRoot,
    check_contained,
    open_contained,
)
from benchhand_core.middleware.findings import PROVENANCE_INPUT_OUTSIDE_ROOTS
from benchhand_core.middleware.step import INPUT_DEF, NO_PROVIDER_RAN, ToolReport
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.discovery import Source
from middleware.conftest import encoded, no_argument_schemas, tool_descriptor

from .support import (
    ENTRY,
    UV,
    WAIT_SECONDS,
    AbsentFreeCAD,
    codes,
    context_of,
    host_of,
    install_synthetic_providers,
    listed,
    load,
    manifest_text,
    named,
    register,
    report_of,
    roots_of,
    selecting,
    settings_text,
    sha_of,
    write_manifest,
)


def input_host(tmp_path: Path, site: Path, **options: Any) -> ProviderHost:
    """The host of the session whose providers are the synthetic three: a built-in system provider, a listed uv one and
    a registered freecad one, over a user's and a project's ``benchhand.toml``."""
    user = install_synthetic_providers(tmp_path, site)
    (tmp_path / "project" / "benchhand.toml").write_text(selecting("alpha", "beta", "gamma"))
    host = host_of(tmp_path, site, user, **options)
    host.discover()
    return host


def all_files(tmp_path: Path, site: Path) -> list[ENTRY]:
    return sorted(
        [
            ("user-config", "benchhand.toml", sha_of(tmp_path / "user" / "benchhand.toml")),
            (None, "benchhand.toml", sha_of(tmp_path / "project" / "benchhand.toml")),
            (
                "package",
                "alpha/benchhand-provider.toml",
                sha_of(tmp_path / "builtin/alpha/benchhand-provider.toml"),
            ),
            (
                "user-config",
                "beta/benchhand-provider.toml",
                sha_of(tmp_path / "user/beta/benchhand-provider.toml"),
            ),
            (
                "user-config",
                "delta/benchhand-provider.toml",
                sha_of(tmp_path / "user/delta/benchhand-provider.toml"),
            ),
            (
                "provider",
                "gamma_pkg/benchhand-provider.toml",
                sha_of(site / "gamma_pkg/benchhand-provider.toml"),
            ),
        ],
        key=str,
    )


def test_a_provider_package_moved_after_discovery_and_left_as_a_link_is_refused_before_any_open_or_walk(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # bead bhn-92fxb: the canonical package folders discovery verified are the only authority; an update that moves
    # the package to a checkout outside site-packages and leaves a link must not make the checkout a root
    register(site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma"))
    (site / "gamma_pkg" / "rules").mkdir()
    host = host_of(tmp_path, site, None, input_roots=roots_of(tmp_path, site))
    verified = (site / "gamma_pkg").resolve()
    assert host.input_roots.provider == (verified,)
    context = dataclasses.replace(context_of(tmp_path, site), provider_roots=host.input_roots.provider)
    checkout = tmp_path / "checkout" / "gamma_pkg"
    checkout.parent.mkdir()
    (site / "gamma_pkg").rename(checkout)
    (site / "gamma_pkg").symlink_to(checkout, target_is_directory=True)

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("a file was opened or a folder walked under a moved root")

    monkeypatch.setattr(containment_module, "_open_for_read", forbidden)
    monkeypatch.setattr(os, "walk", forbidden)
    monkeypatch.setattr(rules_compile_module, "find_celcheck", forbidden)
    assert host.input_roots.provider == (verified,)  # the cache, never the new place
    manifest = checkout / "benchhand-provider.toml"
    assert host.input_roots.place(manifest)[0] is None
    for given in (manifest, site / "gamma_pkg" / "benchhand-provider.toml"):
        with pytest.raises(InputOutsideRoots) as refused:
            open_contained(given, context)
        assert refused.value.finding.code == PROVENANCE_INPUT_OUTSIDE_ROOTS
    with pytest.raises(InputOutsideRoots):
        check_contained(NamedRoot.provider, "gamma_pkg/benchhand-provider.toml", context)
    for root in (checkout / "rules", site / "gamma_pkg" / "rules"):
        envelope = run_rules_compile(str(root), context, ToolReport(context))
        assert [item.code for item in envelope.findings] == ["rules.compile.root_invalid"]


def test_input_files_lists_every_settings_and_manifest_file_read_with_its_root_and_sha256(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    assert sorted(named(host.input_files()), key=str) == all_files(tmp_path, site)
    assert (
        host.input_files()[0].real == (tmp_path / "user" / "benchhand.toml").resolve()
    )  # the path the loader read


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_lists_a_manifest_that_was_read_and_refused_as_invalid_toml(
    tmp_path: Path, site: Path
) -> None:
    install_synthetic_providers(tmp_path, site)
    broken = write_manifest(tmp_path / "user" / "broken", "broken")
    broken.write_text("name = [")
    user = settings_text(
        ("beta/benchhand-provider.toml", "delta/benchhand-provider.toml", "broken/benchhand-provider.toml"),
        select=("alpha", "beta", "gamma"),
    )
    (tmp_path / "project" / "benchhand.toml").write_text(selecting("alpha", "beta", "gamma"))
    host = host_of(tmp_path, site, user)
    assert "infra.provider.manifest_invalid" in codes(host.discover())
    entry = ("user-config", "broken/benchhand-provider.toml", sha_of(broken))
    assert entry in named(host.input_files())
    assert entry in named(host.input_files(["alpha"]))  # a named call reports it too
    report = report_of(tmp_path, site)
    host.open_inputs(report, ["alpha"])
    report.freeze()
    assert entry in named(report.inputs)
    broken.write_text("name = [1")  # an edit of the refused file after discovery is refused as any other
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report_of(tmp_path, site), ["alpha"])
    assert refused.value.message.startswith(
        "the provider manifest providers.manifests broken/benchhand-provider.toml changed since the host validated it"
    )


def test_input_files_entries_validate_against_the_provenance_input_shape(tmp_path: Path, site: Path) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    entries = [file.entry() for file in host.input_files()]
    assert {"root": "package", "path": "alpha/benchhand-provider.toml"}.items() <= entries[2].items()
    assert "root" not in entries[1]  # the project's file is a project path
    assert [violations(INPUT_DEF, entry) for entry in entries] == [[]] * len(entries)


def test_input_files_a_tool_body_that_reports_them_gets_stamp_digests_equal_to_their_sha256(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    tool = "example.inputs"
    schemas = {tool: no_argument_schemas(tool)}

    def body(call: CallState) -> Envelope:  # a tool body: the host's files opened through the step interface
        host.open_inputs(call.report)
        return Envelope(
            status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
        )

    chain = Chain._with_steps(  # noqa: SLF001 (the chain's test-only constructor)
        {tool: BoundTool(tool_descriptor(tool), body)}, _steps_for(ChainSlots(), schemas)
    )
    result = chain.call(tool, encoded({}), context_of(tmp_path, site))  # the real provenance step stamps it
    assert result.provenance is not None
    stamp = ProvenanceStamp.model_validate(result.provenance).to_wire()
    stamped = [(entry.get("root"), entry["path"], entry["sha256"]) for entry in stamp["inputs"]]
    assert sorted(stamped, key=str) == all_files(
        tmp_path, site
    )  # each root, path and digest, as discovery read
    entries = [file.entry() for file in host.input_files()]
    assert stamp["inputs"] == sorted(entries, key=lambda e: (e.get("root", ""), e["path"], e["sha256"]))
    assert not [finding.code for finding in result.findings if finding.code.startswith("chain.provenance")]


@pytest.mark.usefixtures("nothing_runs")
def test_input_files_a_manifest_changed_on_disk_after_discovery_is_refused_and_the_provider_not_called(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    changed = tmp_path / "user" / "beta" / "benchhand-provider.toml"
    changed.write_text(changed.read_text().replace('version = "1.0.0"', 'version = "9.9.9"'))
    with pytest.raises(ProviderFailure) as refused:  # the guard of nothing_runs fails the test on any start
        host.open_inputs(report_of(tmp_path, site), ["beta"])
    assert refused.value.code == "infra.provider.manifest_changed"
    assert refused.value.message == (
        "the manifest of beta changed since the host validated it, so the call is refused"
    )


@pytest.mark.usefixtures("nothing_runs")
def test_input_files_a_settings_file_changed_on_disk_after_discovery_is_refused(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    project = tmp_path / "project" / "benchhand.toml"
    project.write_text(project.read_text() + "\n# edited\n")
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report_of(tmp_path, site), ["alpha"])
    assert refused.value.code == "infra.provider.manifest_changed"
    assert refused.value.message.startswith("a benchhand.toml changed since the host validated it")


@pytest.mark.parametrize(
    ("table", "key"),
    [("kernel", "source_max_files"), ("providers", "request_queue_length"), ("providers", "hook_timeout_s")],
)
@pytest.mark.usefixtures("nothing_runs")
def test_a_limit_edit_is_refused_naming_the_limit_and_applies_when_the_server_restarts(
    tmp_path: Path, site: Path, table: str, key: str
) -> None:
    """PR #1784 review r1 (P1): the server binding and the build read every limit when the server starts, so a
    reload that took a lowered ``kernel.source_max_files`` let a build run under the old cap while the host reported
    the edit as taken. A limit edit is refused naming the limit, and the host keeps the settings it had."""
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site), reload=lambda: load(tmp_path))
    project = tmp_path / "project" / "benchhand.toml"
    text = project.read_text()
    project.write_text(
        text.replace("[providers]\n", f"[providers]\n{key} = 3\n")
        if table == "providers"
        else f"{text}\n[{table}]\n{key} = 3\n"
    )

    refused = host.check_inputs()

    assert refused is not None and refused.code == "infra.provider.manifest_changed"
    assert f"{table}.{key}" in refused.message, refused.message
    assert "applies when the benchhand server restarts" in refused.message, refused.message
    assert host.check_inputs() is not None  # the host kept what it had, so the next call checks again


@pytest.mark.usefixtures("nothing_runs")
def test_a_manifest_saved_while_the_host_reloads_changed_settings_is_the_one_the_host_holds(
    tmp_path: Path, site: Path
) -> None:
    """PR #1784 review r1 (P1): the reload checked the manifests before it loaded the settings, so a manifest saved
    during the load escaped the check and the call was credited under bytes nobody validated. Bead bhn-6esof: the
    reload runs discovery after the load, so the saved manifest is the one it validates and the host holds, never
    the bytes from before the save."""
    manifest = tmp_path / "user" / "beta" / "benchhand-provider.toml"

    def reload_while_the_manifest_is_saved() -> Any:
        manifest.write_text(manifest.read_text() + "# saved during the reload\n")
        return load(tmp_path)

    host = input_host(
        tmp_path, site, input_roots=roots_of(tmp_path, site), reload=reload_while_the_manifest_is_saved
    )
    project = tmp_path / "project" / "benchhand.toml"
    project.write_text(project.read_text() + "\n# edited\n")

    before = _manifest_digest(host, manifest)

    assert host.check_inputs() is None

    saved = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert saved != before
    assert _manifest_digest(host, manifest) == saved


def _manifest_digest(host: ProviderHost, manifest: Path) -> str:
    return next(each.sha256 for each in host.input_files() if each.real == manifest.resolve())


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
@pytest.mark.usefixtures("nothing_runs")
def test_a_manifest_replaced_by_a_fifo_after_discovery_is_refused_and_never_opened(
    tmp_path: Path, site: Path
) -> None:
    """PR #1549 review, P1: the input check opened the manifest before any cap applied, so a FIFO put at its path,
    which discovery's target comparison still matches, held the MCP call forever. It reads a regular file only."""
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    manifest = tmp_path / "user" / "beta" / "benchhand-provider.toml"
    manifest.unlink()
    os.mkfifo(manifest)
    outcome: list[ProviderFailure | None] = []
    checker = threading.Thread(target=lambda: outcome.append(host.check_inputs()), daemon=True)
    checker.start()
    checker.join(5)
    blocked = checker.is_alive()
    if blocked:  # a check that opens the FIFO waits here: release it so the test ends
        os.close(os.open(manifest, os.O_RDWR))
        checker.join(5)
    assert not blocked, "the input check blocked on the FIFO"
    assert outcome
    assert outcome[0] is not None
    assert outcome[0].code == "infra.provider.manifest_changed"


WRITTEN_ID = "01J9Z3K4M5N6P7Q8R9S0T1V2W3"


"""A project id as ``project.open`` with ``init`` writes one."""


@pytest.mark.usefixtures("nothing_runs")
def test_a_project_id_written_after_discovery_is_adopted_and_the_settings_check_passes(
    tmp_path: Path, site: Path
) -> None:
    """Bead bhn-9v7xw: ``project.open`` with ``init`` writes ``[project] id`` into the file discovery read; a load
    made after it gives the same providers, so the host takes it and the next call isn't refused."""
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    project = tmp_path / "project" / "benchhand.toml"
    start = sha_of(project)
    project.write_text(f'[project]\nid = "{WRITTEN_ID}"\n\n' + project.read_text())
    refused = host.check_inputs()

    adopted = host.adopt_settings(load(tmp_path), start=start, installed=sha_of(project))

    assert refused is not None and refused.code == "infra.provider.manifest_changed"
    assert adopted is True
    assert host.check_inputs() is None
    assert (None, "benchhand.toml", sha_of(project)) in named(host.input_files())


@pytest.mark.usefixtures("nothing_runs")
def test_an_edit_after_the_write_with_an_out_of_range_limit_is_not_adopted(
    tmp_path: Path, site: Path
) -> None:
    """Bead bhn-9v7xw, review r1: an editor adds ``[freecad] addon_fetch_timeout_s = 0`` once the write installed its
    bytes. The resolver keeps the default in its place, so only the bytes tell, and the host takes nothing."""
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    project = tmp_path / "project" / "benchhand.toml"
    start = sha_of(project)
    project.write_text(f'[project]\nid = "{WRITTEN_ID}"\n\n' + project.read_text())
    installed = sha_of(project)
    project.write_text(project.read_text() + "\n[freecad]\naddon_fetch_timeout_s = 0\n")

    adopted = host.adopt_settings(load(tmp_path), start=start, installed=installed)

    assert adopted is False
    refused = host.check_inputs()
    assert refused is not None and refused.code == "infra.provider.manifest_changed"


@pytest.mark.usefixtures("nothing_runs")
def test_a_write_whose_bytes_resolve_with_an_out_of_range_limit_is_not_adopted(
    tmp_path: Path, site: Path
) -> None:
    """The bytes are the write's, but they set a limit out of range: a refused value is an error the fallback value
    would hide, so the host takes nothing."""
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    project = tmp_path / "project" / "benchhand.toml"
    start = sha_of(project)
    project.write_text(project.read_text() + "\n[freecad]\naddon_fetch_timeout_s = 0\n")

    adopted = host.adopt_settings(load(tmp_path), start=start, installed=sha_of(project))

    assert adopted is False
    refused = host.check_inputs()
    assert refused is not None and refused.code == "infra.provider.manifest_changed"


@pytest.mark.usefixtures("nothing_runs")
def test_a_lock_edited_after_an_adopted_write_is_refused_as_a_failed_environment_not_as_changed_settings(
    tmp_path: Path, site: Path
) -> None:
    """PR #1611 review r1 (P2): a lock isn't a settings file, so the host taking the project's ``benchhand.toml``
    write leaves the lock's check as it was. A lock edited after the take holds bytes other than its manifest's
    sha256, so the provider's environment isn't built from it: ``infra.provider.environment_failed``, while the
    settings check passes."""
    user = install_synthetic_providers(tmp_path, site)
    lock = tmp_path / "user" / "beta" / "locks" / "requirements.txt"
    lock.parent.mkdir(parents=True)
    lock.write_text("synthpkg==1.0 --hash=sha256:" + "a" * 64 + "\n")
    locked = f'{UV}\nlock = {{ path = "locks/requirements.txt", sha256 = "{sha_of(lock)}" }}'
    write_manifest(tmp_path / "user" / "beta", "beta", environment=locked)
    (tmp_path / "project" / "benchhand.toml").write_text(selecting("alpha", "beta", "gamma"))
    host = host_of(tmp_path, site, user, input_roots=roots_of(tmp_path, site))
    host.discover()
    project = tmp_path / "project" / "benchhand.toml"
    start = sha_of(project)
    project.write_text(f'[project]\nid = "{WRITTEN_ID}"\n\n' + project.read_text())
    adopted = host.adopt_settings(load(tmp_path), start=start, installed=sha_of(project))
    before = host.check_locks(["beta"])
    lock.write_text(lock.read_text() + "# edited\n")

    refused = host.check_locks(["beta"])

    assert adopted is True
    assert before is None
    assert host.check_inputs() is None
    assert refused is not None and refused.code == "infra.provider.environment_failed"


@pytest.mark.usefixtures("nothing_runs")
def test_a_settings_edit_before_the_write_is_not_adopted_and_stays_refused_until_a_restart(
    tmp_path: Path, site: Path
) -> None:
    """PR #1611 review r1 (P2): an editor changes ``benchhand.toml`` after the host read it and before the move reads
    it, with a note that changes no setting. The move starts from bytes the host never held, so its write isn't the
    one change and the host takes nothing."""
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    project = tmp_path / "project" / "benchhand.toml"
    project.write_text(project.read_text() + "\n# a note an editor added\n")
    start = sha_of(project)
    project.write_text(f'[project]\nid = "{WRITTEN_ID}"\n\n' + project.read_text())

    adopted = host.adopt_settings(load(tmp_path), start=start, installed=sha_of(project))

    assert adopted is False
    refused = host.check_inputs()
    assert refused is not None and refused.code == "infra.provider.manifest_changed"


@pytest.mark.usefixtures("nothing_runs")
def test_a_changed_selection_is_not_adopted_and_stays_refused_until_a_restart(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    project = tmp_path / "project" / "benchhand.toml"
    start = sha_of(project)
    project.write_text(f'[project]\nid = "{WRITTEN_ID}"\n\n' + selecting("alpha"))

    adopted = host.adopt_settings(load(tmp_path), start=start, installed=sha_of(project))

    assert adopted is False
    refused = host.check_inputs()
    assert refused is not None and refused.code == "infra.provider.manifest_changed"


# --- bhn-tiz66: the server keeps what discovery found; an edited or a new manifest takes effect after a restart ---


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_an_edited_manifest_takes_effect_only_after_a_restart(tmp_path: Path, site: Path) -> None:
    host = input_host(tmp_path, site)
    manifest = tmp_path / "user" / "beta" / "benchhand-provider.toml"
    discovered = sha_of(manifest)
    manifest.write_text(manifest.read_text().replace('version = "1.0.0"', 'version = "9.9.9"'))
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report_of(tmp_path, site), ["beta"])
    before = {each.name: each.version for each in host.inspect().providers}
    kept = named(host.input_files())
    host.close()
    assert refused.value.code == "infra.provider.manifest_changed"
    assert before["beta"] == "1.0.0"  # the session keeps what discovery found
    assert ("user-config", "beta/benchhand-provider.toml", discovered) in kept
    listing = ("beta/benchhand-provider.toml", "delta/benchhand-provider.toml")
    restarted = host_of(tmp_path, site, settings_text(listing, select=("alpha", "beta", "gamma")))
    report = report_of(tmp_path, site)
    restarted.open_inputs(report, ["beta"])
    after = {each.name: each.version for each in restarted.inspect().providers}
    restarted.close()
    report.freeze()
    assert after["beta"] == "9.9.9"
    assert ("user-config", "beta/benchhand-provider.toml", sha_of(manifest)) in named(report.inputs)
    assert sha_of(manifest) != discovered


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_a_manifest_created_after_discovery_takes_effect_only_after_a_restart(
    tmp_path: Path, site: Path
) -> None:
    register(site, "omega-dist", "omega = omega_pkg:main", "omega_pkg", manifest_text("omega"))
    user = listed("omega/benchhand-provider.toml")  # listed, not there yet
    host = host_of(tmp_path, site, user)
    assert [(each.name, each.source) for each in host.discover().providers] == [("omega", Source.ENTRY_POINT)]
    created = write_manifest(tmp_path / "user" / "omega", "omega")
    report = report_of(tmp_path, site)
    host.open_inputs(report, ["omega"])  # no refusal: the new file is no input of the discovery
    during = [(each.name, each.source) for each in host.discover().providers]
    host.close()
    report.freeze()
    assert during == [("omega", Source.ENTRY_POINT)]
    assert named(report.inputs) == [
        (
            "provider",
            "omega_pkg/benchhand-provider.toml",
            sha_of(site / "omega_pkg" / "benchhand-provider.toml"),
        ),
        ("user-config", "benchhand.toml", sha_of(tmp_path / "user" / "benchhand.toml")),
    ]
    restarted = host_of(tmp_path, site, user)
    after = [(each.name, each.source, each.path) for each in restarted.discover().providers]
    restarted.close()
    assert after == [("omega", Source.SETTINGS, created)]


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_a_call_refused_before_negotiation_still_reports_the_files_read(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site), freecad=AbsentFreeCAD())
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["gamma"])
    try:
        outcome = (
            host.lease("gamma", report=report, inputs=opened).call("solver/solve", {}).result(WAIT_SECONDS)
        )
    finally:
        host.close()
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.external_missing"  # no FreeCAD: refused before any negotiation
    report.freeze()
    assert sorted(named(report.inputs), key=str) == all_files(tmp_path, site)  # every file discovery read


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_a_named_refusal_before_negotiation_reports_every_file_discovery_read(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site)
    for name in ("delta", "omega"):  # unselected, and a name no provider has
        report = report_of(tmp_path, site)
        opened = host.open_inputs(report, [name])
        assert host.lease(name, report=report, inputs=opened).failure is not None
        report.freeze()
        assert sorted(named(report.inputs), key=str) == all_files(tmp_path, site)


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_a_named_call_on_a_collision_reports_both_refused_manifests(
    tmp_path: Path, site: Path
) -> None:
    one = write_manifest(tmp_path / "user" / "one", "twin")
    two = write_manifest(tmp_path / "user" / "two", "twin", hooks=(("renderer", "image"),))
    host = host_of(tmp_path, site, listed("one/benchhand-provider.toml", "two/benchhand-provider.toml"))
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["twin"])
    lease = host.lease("twin", report=report, inputs=opened)
    assert lease.failure is not None
    assert lease.failure.code == "provider.hook_missing"
    report.freeze()
    assert sorted(named(report.inputs), key=str) == sorted(
        [
            ("user-config", "benchhand.toml", sha_of(tmp_path / "user" / "benchhand.toml")),
            ("user-config", "one/benchhand-provider.toml", sha_of(one)),
            ("user-config", "two/benchhand-provider.toml", sha_of(two)),
        ],
        key=str,
    )
