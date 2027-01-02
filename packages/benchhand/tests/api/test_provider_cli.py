# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``provider.cli`` and ``provider.cli_admin`` through spec 011's ``Chain.call`` (spec 010 B11; FR-039,
FR-052 to FR-054, FR-066; critique C3, C4; security review S4; bead bhn-mol-psm3.3).

The chain is the registry's own, over the real validation, policy, audit and provenance steps, with the two tools
bound to the one body and the provenance step asking the real ``ProviderHost``. The providers are real processes of
the core tests' ``synthetic_provider.py``, which speaks the protocol and answers ``cli/run`` as its config says; each
manifest is a real file, listed by a real ``benchhand.toml`` the real loader reads. Nothing is mocked but the places
a test must prove were never reached (a spawn, a file open)."""

from __future__ import annotations

import builtins
import dataclasses
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import sysconfig
from collections.abc import Iterator
from importlib import metadata
from pathlib import Path
from typing import Any

import benchhand
import benchhand.cli.edge as edge_module
import benchhand_core
import benchhand_core.providers.process as process_module
import pytest
import typer
from benchhand.cli import _mounted, main
from benchhand.cli.app import CORE_COMMANDS
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand.cli.readonly import READ_ONLY_COMMANDS, V8_READ_ONLY_COMMANDS
from benchhand_contracts import ProvenanceStamp
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_core.cel import rules_compile
from benchhand_core.cel.rules_compile import run_rules_compile
from benchhand_core.middleware import (
    CallContext,
    Chain,
    ChainSlots,
    PlaceholderBody,
    Surface,
    ToolRegistry,
    ToolReport,
    containment,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.containment import (
    InputOutsideRoots,
    NamedRoot,
    check_contained,
    open_contained,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.findings import TOOL_FAILED
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.providers import ProviderHost
from benchhand_core.providers import builtin as builtin_package
from benchhand_core.providers import discovery as discovery_module
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    ResolvedBuild,
)
from benchhand_core.providers.environments.key import EnvironmentKey
from benchhand_core.providers.findings import STDERR_LABEL
from benchhand_core.providers.manifests import MANIFEST_FILE, load_manifest
from benchhand_core.tools import provider_cli as provider_cli_module
from benchhand_core.tools.provider_cli import provider_cli_body
from provider_world import CLI_RUN, SYNTHETIC, World, manifest_text, world
from repo_support import PACKAGES
from typer.testing import CliRunner

FLAGS = defined_flags(Path(benchhand.__file__).parent / "flags.json")
DIGEST = "ab" * 32


@pytest.fixture(autouse=True)
def private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the user's state, cache and home folders in the test's own folder."""
    for name in ("HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home" / name.lower()))
    for name in (
        "BENCHHAND_STATE_DIR",
        "BENCHHAND_CACHE_DIR",
        "BENCHHAND_PREBUILT_ENVS",
        "BENCHHAND_WHEELHOUSE",
    ):
        monkeypatch.delenv(name, raising=False)


def tool_chain(host: ProviderHost, cache: Path) -> Any:
    """The registry's chain with ``provider.cli`` and ``provider.cli_admin`` bound to the one body, and the provenance
    step asking ``host`` for the providers a call used."""
    return tool_chain_over(host, cache=cache)


def tool_chain_over(host: ProviderHost, *, cache: Path | None) -> Any:
    """``tool_chain``, with the platform's cache folder (``BENCHHAND_CACHE_DIR``) when ``cache`` is None."""
    body = provider_cli_body(host, cache=cache)
    entries = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
    bodies: dict[str, Any] = {
        entry["descriptor"]["name"]: PlaceholderBody(entry["descriptor"]["name"]) for entry in entries
    }
    bodies |= {"provider.cli": body, "provider.cli_admin": body}
    registry = ToolRegistry.load(bodies, defined_flags=FLAGS, enabled_flags=())
    return registry.chain(ChainSlots(providers=host))


def run(
    where: World,
    host: ProviderHost,
    *,
    tool: str = "provider.cli",
    provider: str = "probe-prov",
    args: list[str] | None = None,
) -> Any:
    chain = tool_chain(host, where.root / "cache")
    arguments = {"provider": provider, "command": "probe", "args": args or []}
    return chain.call(tool, json.dumps(arguments).encode(), where.context())


def finding_codes(envelope: Any) -> list[str]:
    return [finding.code for finding in envelope.findings]


@pytest.fixture
def hosts() -> Iterator[list[ProviderHost]]:
    """The hosts a test made, closed at its end."""
    made: list[ProviderHost] = []
    yield made
    for host in made:
        host.close()


def spawns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """From now on, a provider process or a build tool that is spawned fails the test; returns the attempts."""
    attempts: list[str] = []

    def forbidden(*args: Any, **_kwargs: Any) -> None:
        attempts.append(str(args))
        raise AssertionError("a provider was started, built or installed")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(process_module.ProviderProcess, "__init__", forbidden)
    return attempts


# ---------------------------------------------------------------------------------------------- the call itself


def test_body_calls_cli_run_with_the_hosts_project_root_an_out_dir_in_the_cache_and_the_input(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    log = tmp_path / "requests.log"
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"log": str(log)})})
    host = where.host()
    hosts.append(host)
    result = run(where, host, args=["--fast", "x"])
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert result.verdict is Verdict.pass_
    requests = [json.loads(line) for line in log.read_text().splitlines()]
    (hook,) = [each for each in requests if each.get("method") == "cli/run"]
    params = hook["params"]
    assert params["projectRoot"] == str(where.project)
    assert Path(params["outDir"]).parent == tmp_path / "cache" / "cli"
    assert params["input"] == {"command": "probe", "args": ["--fast", "x"]}
    assert not Path(params["outDir"]).exists()  # the folder lives for the call only
    assert result.payload["coverage"] == {"status": "pass"}
    assert result.payload["artifacts"] == []


def test_body_an_entry_declaring_admin_run_under_provider_cli_is_refused_and_starts_no_process(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin")})
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["provider.cli_access_mismatch"]
    assert attempts == []


def test_body_a_read_entry_run_under_provider_cli_admin_is_refused_too(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="read")})
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host, tool="provider.cli_admin")
    assert finding_codes(result) == ["provider.cli_access_mismatch"]
    assert attempts == []


def test_body_an_admin_entry_of_a_system_provider_runs_under_provider_cli_admin(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    # The host builds no environment for a system provider, so the subcommand changes none it built (FR-039).
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin")})
    host = where.host()
    hosts.append(host)
    result = run(where, host, tool="provider.cli_admin")
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert result.verdict is Verdict.pass_


UV = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]'
LOCK = "--index-url https://index.test/simple\nsynthpkg==1.0.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
"""A lock of ``synthpkg``, whose key would resolve with no download: an index that is never reached."""


def locked(lock: str = LOCK) -> str:
    """The ``[environment]`` lines of a ``uv`` provider whose lock is ``lock``, in its package folder."""
    return f'{UV}\n[environment.lock]\npath = "requirements.txt"\nsha256 = "{hashlib.sha256(lock.encode()).hexdigest()}"\n'


def uv_world(root: Path, locks: dict[str, str | None], admin: str = "probe-prov") -> World:
    """The ``uv`` providers ``locks`` (by name; None for one with no lock), each with its lock in its package
    folder, and ``admin`` the one whose ``probe`` entry is ``admin``."""
    manifests = {
        name: manifest_text(
            name,
            access="admin" if name == admin else "read",
            environment=UV if lock is None else locked(lock),
        )
        for name, lock in locks.items()
    }
    where = world(root, manifests)
    for name, lock in locks.items():
        if lock is not None:
            (where.user / name / "requirements.txt").write_text(lock)
    return where


@pytest.mark.parametrize(
    "locks",
    [
        pytest.param({"probe-prov": LOCK}, id="private-with-no-peer"),
        pytest.param({"probe-prov": None}, id="unlocked"),
        pytest.param({"probe-prov": LOCK, "other-prov": LOCK}, id="shared"),
    ],
)
def test_body_an_admin_entry_of_an_environment_the_host_builds_is_refused_and_nothing_is_resolved_or_started(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch, locks: dict[str, str | None]
) -> None:
    # Environment-changing admin commands aren't supported yet (FR-039, bead bhn-oc3v9): even a locked environment
    # that no other provider shares is refused, before any key is resolved, any cache folder is made or cli/run is
    # sent.
    where = uv_world(tmp_path, locks)
    host = where.host(builder=EnvironmentBuilder("uv", tmp_path / "cache"))
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host, tool="provider.cli_admin")
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["provider.cli_admin_shared_env"]
    assert "environment-changing admin commands aren't supported yet" in result.findings[0].message
    assert "bhn-oc3v9" in result.findings[0].message
    assert attempts == []
    assert not (tmp_path / "cache").exists()
    assert stamped_providers(result) == []


OLDER_KEY = EnvironmentKey("d" * 64)
"""The key a resident process was launched in, as before a newer Python was installed."""
NEWER_KEY = EnvironmentKey("e" * 64)
"""The key a lookup of the same lock gives now, after the newer Python was installed."""


def resident_uv_world(root: Path, log: Path, lock: str = LOCK) -> World:
    """A resident, locked ``uv`` provider ``probe-prov`` run as ``python`` from its environment, whose ``probe`` entry
    is ``admin`` and whose ``status`` entry is ``read``, logging its requests to ``log``."""
    given = {"log": str(log), "reply": CLI_RUN}
    text = manifest_text(
        "probe-prov",
        access="admin",
        command=["python", str(SYNTHETIC), json.dumps(given)],
        environment=locked(lock),
    ).replace("resident = false", "resident = true")
    text += '\n[[cli]]\nname = "status"\nsummary = "Reads the provider"\naccess = "read"\n'
    root.mkdir(exist_ok=True)
    where = world(root, {"probe-prov": text})
    (where.user / "probe-prov" / "requirements.txt").write_text(lock)
    return where


def fake_environment(root: Path) -> Path:
    """A folder that passes for a built environment: its ``bin/python`` runs the tests' own interpreter."""
    folder = root / "fake-env"
    (folder / "bin").mkdir(parents=True)
    python = folder / "bin" / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    return folder


def launched_in_older_key(root: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """From now on, every launch builds ``OLDER_KEY``'s environment and every lookup gives ``NEWER_KEY``, as after a
    newer Python is installed under a process launched before it; returns each build and lookup by provider."""
    folder = fake_environment(root)
    calls: list[str] = []

    def build(_self: Any, request: BuildRequest, **_kwargs: Any) -> BuiltEnvironment:
        calls.append(f"build {request.provider}")
        return BuiltEnvironment(OLDER_KEY, folder, True)

    def resolve(_self: Any, request: BuildRequest, **_kwargs: Any) -> ResolvedBuild:
        calls.append(f"resolve {request.provider}")
        return ResolvedBuild(request, NEWER_KEY, request.lock or "", "python", ())

    monkeypatch.setattr(EnvironmentBuilder, "build", build)
    monkeypatch.setattr(EnvironmentBuilder, "resolve", resolve)
    return calls


def cli_runs(log: Path) -> list[str]:
    """The ``command`` of each ``cli/run`` the provider logging to ``log`` received."""
    requests = [json.loads(line) for line in log.read_text().splitlines()]
    return [each["params"]["input"]["command"] for each in requests if each.get("method") == "cli/run"]


def run_entry(
    chain: Any, where: World, command: str, *, tool: str = "provider.cli", call_id: str = "call-1"
) -> Any:
    """One call of ``probe-prov``'s entry ``command`` under ``tool`` through ``chain``."""
    arguments = {"provider": "probe-prov", "command": command, "args": []}
    return chain.call(tool, json.dumps(arguments).encode(), where.context(call_id))


@pytest.mark.parametrize("resident", [False, True], ids=["cold-launch", "resident-process"])
def test_body_an_admin_entry_is_refused_when_the_launch_builds_another_key_than_a_lookup_gives_now(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch, resident: bool
) -> None:
    # Delta2 P1 1: a check approved the key a lookup gave, then the lease launched the provider, or found it up, in
    # the older key's environment, and the subcommand ran there. The admin call looks no key up and leases nothing,
    # so no approved key can differ from the leased one and no cli/run is sent (FR-039; bhn-oc3v9).
    log = tmp_path / "requests.log"
    where = resident_uv_world(tmp_path, log)
    calls = launched_in_older_key(tmp_path, monkeypatch)
    host = where.host(builder=EnvironmentBuilder("uv", tmp_path / "cache"))
    hosts.append(host)
    chain = tool_chain(host, tmp_path / "cache")
    launched = []
    if resident:
        read = run_entry(chain, where, "status", call_id="call-read")
        assert read.status is EnvelopeStatus.ok, [(each.code, each.message) for each in read.findings]
        launched = ["build probe-prov"]  # the resident process runs in the older key's environment
    for attempt in ("call-admin-1", "call-admin-2"):
        refused = run_entry(chain, where, "probe", tool="provider.cli_admin", call_id=attempt)
        assert refused.status is EnvelopeStatus.error
        assert finding_codes(refused) == ["provider.cli_admin_shared_env"]
        assert stamped_providers(refused) == []
    assert calls == launched  # neither admin call looked a key up or launched anything
    assert (cli_runs(log) if resident else log.exists()) == (["status"] if resident else False)


def test_body_an_admin_entry_is_refused_while_a_host_of_another_project_keeps_the_environment_resident(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Delta2 P1 2: project B's host keeps probe-prov resident in the older key's environment, and B's lock now
    # resolves to the newer key. A check comparing B's current lookup with A's key found them different and admitted
    # A's subcommand into the environment B still uses. The cache is the user's, shared by both projects (A-3), and
    # the admin call is refused whatever B's lock resolves to now (FR-039; bhn-oc3v9).
    cache = tmp_path / "cache"
    peer_log, own_log = tmp_path / "peer.log", tmp_path / "own.log"
    peer = resident_uv_world(tmp_path / "b", peer_log, lock=LOCK.replace("1.0.0", "2.0.0"))
    own = resident_uv_world(tmp_path / "a", own_log)
    calls = launched_in_older_key(tmp_path, monkeypatch)
    peer_host = peer.host(builder=EnvironmentBuilder("uv", cache))
    own_host = own.host(builder=EnvironmentBuilder("uv", cache))
    hosts.extend([peer_host, own_host])
    assert run_entry(tool_chain(peer_host, cache), peer, "status").status is EnvelopeStatus.ok
    assert calls == ["build probe-prov"]  # B's resident process, in the older key's environment
    refused = run_entry(tool_chain(own_host, cache), own, "probe", tool="provider.cli_admin")
    assert refused.status is EnvelopeStatus.error
    assert finding_codes(refused) == ["provider.cli_admin_shared_env"]
    assert "another provider, session or project" in refused.findings[0].message
    assert calls == ["build probe-prov"]  # A looked no key up and launched nothing
    assert not own_log.exists()
    assert cli_runs(peer_log) == ["status"]


# ----------------------------------------------------------------------------------- start and transport failures


def test_body_a_provider_that_cannot_start_gives_error_with_spawn_failed_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    missing = manifest_text("probe-prov", command=[str(tmp_path / "no-such-program")])
    where = world(tmp_path, {"probe-prov": missing})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.spawn_failed"
    assert result.verdict is None
    assert result.payload is None


def test_body_a_provider_that_does_not_answer_initialize_gives_error_with_timeout_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    hang = manifest_text("probe-prov", config={"fault": "hang"})
    where = world(tmp_path, {"probe-prov": hang}, settings="initialize_timeout_s = 1")
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.timeout"


def test_body_a_provider_that_breaks_the_protocol_gives_error_with_protocol_violation_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"fault": "stray"})})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.protocol_violation"


# --------------------------------------------------------------------------------------------- results and verdicts


def test_body_a_failing_result_gives_verdict_fail(tmp_path: Path, hosts: list[ProviderHost]) -> None:
    config = {"result": {"coverage": {"status": "fail", "reason": "the probe failed"}}}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok
    assert result.verdict is Verdict.fail
    assert result.payload["coverage"] == {"status": "fail", "reason": "the probe failed"}


def test_body_an_unknown_result_gives_verdict_unknown_with_no_infra_finding_first(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    config = {"result": {"coverage": {"status": "unknown", "reason": "no probe ran"}}}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok
    assert result.verdict is Verdict.unknown
    assert not any(code.startswith("infra.") for code in finding_codes(result)[:1])


def test_body_a_providers_own_error_keeps_the_unknown_verdict_and_is_no_infrastructure_failure(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    error = {
        "code": -32007,
        "message": "FreeCAD is missing",
        "data": {"code": "external-missing", "fix": "install it"},
    }
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"hook_error": error})})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok
    assert result.verdict is Verdict.unknown
    assert finding_codes(result) == ["provider.external_missing"]


# --------------------------------------------------------------------------------------------------- the stamp


def stamp_of(result: Any) -> dict[str, Any]:
    """The result's stamp as the contract has it, checked against the published schema."""
    return ProvenanceStamp.model_validate(result.provenance).to_wire()


def stamped_providers(result: Any) -> list[dict[str, Any]]:
    return stamp_of(result)["providers"]


def test_body_the_stamp_lists_the_provider_with_its_manifest_name_version_and_code_digest(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    reply = {**CLI_RUN, "provider": {"name": "reply-name", "version": "9.9.9", "codeDigest": DIGEST}}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"reply": reply})})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert stamped_providers(result) == [{"name": "probe-prov", "version": "1.2.3", "code_sha256": DIGEST}]


def test_body_a_provider_that_reports_no_code_digest_is_stamped_with_no_digest(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    result = run(where, host)
    assert stamped_providers(result) == [{"name": "probe-prov", "version": "1.2.3"}]


def test_body_a_call_that_started_the_provider_says_so_in_its_warm_report(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    first = run(where, host)
    assert (first.warm, first.warm_reason) == (False, "the probe-prov provider started cold")


def test_body_a_cold_call_whose_out_dir_cleanup_raises_after_the_hook_ends_cold_naming_the_provider(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1910 review r1: the outDir's removal raises once the hook answered, so the body raises before it
    returns; the use reported as the request went out still makes the result cold."""
    remove = provider_cli_module._removal_failure

    def breaking(folder: Path, name: str) -> list[Any]:
        remove(folder, name)
        raise RuntimeError("the cleanup broke")

    monkeypatch.setattr(provider_cli_module, "_removal_failure", breaking)
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)

    result = run(where, host)

    assert (result.status, finding_codes(result)) == (EnvelopeStatus.error, [TOOL_FAILED])
    wire = json.loads(result.to_wire_json())
    assert (wire["warm"], wire["warm_reason"]) == (False, "the probe-prov provider started cold")


# ------------------------------------------------------------------------------- the files of the call (FR-066)


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reported(result: Any) -> list[tuple[str | None, str]]:
    return sorted(((entry.get("root"), entry["path"]) for entry in stamp_of(result)["inputs"]), key=str)


def test_body_opens_every_file_the_host_read_through_the_step_interface_and_never_opens_one_itself(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    (where.project / "benchhand.toml").write_text("[providers]\nselect = []\n")
    host = where.host()
    hosts.append(host)
    host.discover()
    manifest_sha = sha256_of(where.providers["probe-prov"])
    watched = {where.user / "benchhand.toml", where.project / "benchhand.toml", where.providers["probe-prov"]}
    blocked = {str(path) for path in watched} | {str(path.resolve()) for path in watched}
    attempts: list[str] = []

    def guarded(real: Any) -> Any:
        def wrapper(file: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(file, (str, Path)) and str(file) in blocked:
                attempts.append(str(file))
                raise AssertionError(f"{file} was opened by the host")
            return real(file, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(builtins, "open", guarded(builtins.open))
    monkeypatch.setattr(io, "open", guarded(io.open))
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert attempts == []
    assert reported(result) == sorted(
        [
            (None, "benchhand.toml"),
            ("user-config", "benchhand.toml"),
            ("user-config", "probe-prov/benchhand-provider.toml"),
        ],
        key=str,
    )
    stamped = {(entry.get("root"), entry["path"]): entry["sha256"] for entry in stamp_of(result)["inputs"]}
    assert stamped[("user-config", "probe-prov/benchhand-provider.toml")] == manifest_sha


def test_body_a_manifest_changed_after_discovery_is_refused_before_negotiation_and_the_stamp_lists_the_files_read(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "requests.log"
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"log": str(log)})})
    host = where.host()
    hosts.append(host)
    host.discover()
    manifest = where.providers["probe-prov"]
    manifest.write_text(manifest.read_text().replace('version = "1.2.3"', 'version = "1.2.4"'))
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result)[0] == "infra.provider.manifest_changed"
    assert attempts == []  # no process, so no initialize was sent and nothing was built
    assert not log.exists()
    assert reported(result) == [
        ("user-config", "benchhand.toml"),
        ("user-config", "probe-prov/benchhand-provider.toml"),
    ]
    assert stamped_providers(result) == []


def test_body_checks_the_entry_s_access_and_leases_its_provider_inside_one_admission(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1804 review r1 (P2): the body checks the entry's access on the provider it then leases, under one admission
    of the host held from before the check to the call's end, so no launch change is adopted between the launch it
    checked and the one it runs. The r0 code read the provider for the check outside any admission, between the
    admission that opened its inputs and the lease's own."""
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    held: dict[str, object] = {}
    real_provider, real_lease = host.provider, host.lease

    def provider(name: str) -> Any:
        held.setdefault("check", host._held())  # noqa: SLF001 - the admission the running context holds
        return real_provider(name)

    def lease(name: str, **kwargs: Any) -> Any:
        held.setdefault("lease", host._held())  # noqa: SLF001 - as above
        return real_lease(name, **kwargs)

    monkeypatch.setattr(host, "provider", provider)
    monkeypatch.setattr(host, "lease", lease)
    result = run(where, host)
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert held["check"] is not None
    assert held["check"] is held["lease"]


def test_body_a_manifest_changed_after_discovery_gives_a_finding_whose_action_says_to_call_again(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    host.discover()
    manifest = where.providers["probe-prov"]
    manifest.write_text(manifest.read_text().replace('version = "1.2.3"', 'version = "1.2.4"'))
    spawns(monkeypatch)
    result = run(where, host)
    assert [(each.code, each.action) for each in result.findings] == [
        (
            "infra.provider.manifest_changed",
            "Call again: the next call loads the changed file, checks it and takes it when it is valid.",
        )
    ]


def test_body_the_lock_of_a_uv_provider_is_reported_as_a_tool_input_when_its_environment_is_missing(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = f'{UV}\n[environment.lock]\npath = "locks/requirements.txt"\nsha256 = "{"0" * 64}"\n'
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", environment=environment)})
    (tmp_path / "user" / "probe-prov" / "locks").mkdir()
    (tmp_path / "user" / "probe-prov" / "locks" / "requirements.txt").write_text("# the lock\n")
    host = where.host(builder=EnvironmentBuilder("uv", tmp_path / "cache"))
    hosts.append(host)
    attempts = spawns(monkeypatch)
    result = run(where, host)
    # The lock's bytes don't match the manifest's sha256, so the start stops before any uv command: it was opened
    # through the step interface all the same, and the stamp names the bytes it read.
    assert finding_codes(result)[0] == "infra.provider.environment_failed"
    assert attempts == []
    assert ("user-config", "probe-prov/locks/requirements.txt") in reported(result)


def test_body_a_settings_link_switched_to_another_file_after_discovery_is_refused_before_any_start(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    settings = where.user / "benchhand.toml"
    (where.user / "full.toml").write_text(settings.read_text())
    (where.user / "none.toml").write_text(
        settings.read_text().replace("[providers]\n", "[providers]\nselect = []\n")
    )
    settings.unlink()
    settings.symlink_to("full.toml")
    host = where.host()
    hosts.append(host)
    assert [each.name for each in host.discover().providers] == ["probe-prov"]
    settings.unlink()
    settings.symlink_to("none.toml")  # the profile that selects no provider
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.manifest_changed"]
    assert "a benchhand.toml" in result.findings[0].message
    assert (
        result.findings[0].action
        == "Call again: the next call loads the changed file, checks it and takes it when it is valid."
    )
    assert attempts == []


def test_body_a_cli_folder_that_is_a_link_out_of_the_cache_is_refused_before_the_provider_starts(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "cli").symlink_to(elsewhere)
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host)
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.out_dir_refused"]
    assert attempts == []
    assert list(elsewhere.iterdir()) == []


def test_body_a_cache_folder_inside_the_project_is_refused_before_the_provider_starts(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(where.project / ".cache"))
    host = where.host()
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    chain = tool_chain_over(host, cache=None)
    arguments = {"provider": "probe-prov", "command": "probe", "args": []}
    result = chain.call("provider.cli", json.dumps(arguments).encode(), where.context())
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.out_dir_refused"]
    assert attempts == []
    assert not (where.project / ".cache" / "cli").exists()


def call_with_cache(where: World, host: ProviderHost, cache: Path) -> Any:
    arguments = {"provider": "probe-prov", "command": "probe", "args": []}
    return tool_chain(host, cache).call("provider.cli", json.dumps(arguments).encode(), where.context())


def test_body_a_cache_spelled_through_a_missing_project_folder_is_made_where_it_resolves_and_nothing_in_the_project(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    host = where.host()
    hosts.append(host)
    result = call_with_cache(where, host, where.project / "build" / ".." / ".." / "bench-cache")
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert (tmp_path / "bench-cache" / "cli").is_dir()
    assert not (where.project / "build").exists()


def test_body_a_cache_whose_folder_is_the_project_by_identity_is_refused_whatever_its_spelling(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a case-insensitive volume, Project and project are one folder: the stat of the variant gives the project's
    # device and inode, which is what this test makes it give on any file system.
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    variant = tmp_path / "Project"
    variant.mkdir(exist_ok=True)  # on a case-insensitive volume it is the project's folder already
    host = where.host()
    hosts.append(host)
    host.discover()
    real_stat, same = os.stat, os.stat(where.project)

    def stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(path, (str, os.PathLike)) and os.fspath(path) == str(variant):
            return same
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    attempts = spawns(monkeypatch)
    result = call_with_cache(where, host, variant / ".cache")
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["infra.provider.out_dir_refused"]
    assert attempts == []
    assert not (variant / ".cache").exists()


@pytest.mark.parametrize("ending", ["result", "hook-error"])
def test_body_an_out_folder_the_host_cannot_remove_is_reported_after_the_calls_own_findings(
    tmp_path: Path, hosts: list[ProviderHost], ending: str
) -> None:
    # The provider leaves a folder it took the write bit off, so the empty folder inside it can't be removed.
    setup = [
        {"op": "mkdir", "path": "@out/kept/inner"},
        {"op": "chmod", "path": "@out/kept", "mode": 0o500},
    ]
    error = {
        "code": -32007,
        "message": "FreeCAD is missing",
        "data": {"code": "external-missing", "fix": "install it"},
    }
    config: dict[str, Any] = {"setup": setup, **({"hook_error": error} if ending == "hook-error" else {})}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)})
    host = where.host()
    hosts.append(host)
    try:
        result = run(where, host)
        left = [path for path in (tmp_path / "cache" / "cli").rglob("kept")]
    finally:
        for folder in (tmp_path / "cache" / "cli").rglob("kept"):
            os.chmod(folder, 0o700)
    codes = finding_codes(result)
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    if ending == "result":
        assert (result.verdict, codes) == (Verdict.pass_, ["provider.cli_out_dir_kept"])
    else:
        assert (result.verdict, codes) == (
            Verdict.unknown,
            ["provider.external_missing", "provider.cli_out_dir_kept"],
        )
    assert result.findings[-1].severity.value == "warning"
    assert len(left) == 1


# ---------------------------------------------------------------------------------------- the CLI mount (B11)
# ``benchhand <provider> <command>`` over the real ``main()``: the edge builds the host from the user's and the
# project's ``benchhand.toml``, the mount reads its inspection, and a command runs the tool through ``Chain.call``.

SEEDED = "SEEDED-SECRET-MARKER-7f3a"
"""A marker the synthetic provider writes to its standard error."""


@pytest.fixture
def at(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Make ``where`` the run's host: its project the working directory, its user folder the user configuration,
    and its ``builtin`` folder where the built-in providers' module lies, which ``Host.current`` reads, and the only
    built-in folder: the checkout's other built-in manifests aren't read."""

    def place(where: World) -> None:
        where.project.mkdir(parents=True, exist_ok=True)
        (where.project / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
        monkeypatch.chdir(where.project)
        monkeypatch.setattr(builtin_package, "__file__", str(where.root / "builtin" / "__init__.py"))
        real = Host.current
        monkeypatch.setattr(
            Host,
            "current",
            lambda: dataclasses.replace(real(), user_config_dir=where.user),
        )

    return place


def cli(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """The exit code, stdout and stderr of ``main(args)``."""
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def chain_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Surface]]:
    """Every ``Chain.call`` from now on, as its tool and the surface of its context, and then the real call."""
    seen: list[tuple[str, Surface]] = []
    real = Chain.call

    def recording(self: Chain, tool: str, raw: bytes, context: CallContext) -> Any:
        seen.append((tool, context.surface))
        return real(self, tool, raw, context)

    monkeypatch.setattr(Chain, "call", recording)
    return seen


def audit_entries(where: World) -> int:
    """How many audit entries the project holds."""
    folder = where.project / AUDIT_PATH
    return (
        sum(len(path.read_text().splitlines()) for path in folder.glob("*.jsonl")) if folder.exists() else 0
    )


def test_mount_a_read_entry_is_in_help_with_its_summary_and_runs_through_chain_call_on_the_cli_surface(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], chain_calls: list[tuple[str, Surface]]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    at(where)
    # `--help` has no `--json` form: the help is the only place a mounted command and its summary show.
    code, out, _ = cli(["--help"], capsys)
    assert code == 0
    assert "probe-prov" in out
    assert "probe: Checks the provider" in out
    code, out, _ = cli(["probe-prov", "--help"], capsys)
    assert code == 0
    assert "Checks the provider" in out
    assert chain_calls == []
    code, out, err = cli(["probe-prov", "probe", "--json"], capsys)
    assert (code, err) == (0, "probe-prov probe: pass\n")
    assert json.loads(out)["verdict"] == "pass"
    assert chain_calls == [("provider.cli", Surface.cli)]


def test_mount_an_admin_entry_runs_under_provider_cli_admin_and_is_absent_from_the_mcp_surface(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], chain_calls: list[tuple[str, Surface]]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin")})
    at(where)
    code, out, _ = cli(["probe-prov", "probe", "--json"], capsys)
    assert code == 0, out
    assert chain_calls == [("provider.cli_admin", Surface.cli)]
    edge = build_edge(where.project, Host.current())
    try:
        assert "provider.cli_admin" in edge.registry.view(Surface.cli)
        assert "provider.cli_admin" not in edge.registry.view(Surface.mcp)
        assert "provider.cli" in edge.registry.view(Surface.mcp)
    finally:
        edge.providers.close()  # type: ignore[union-attr]


def test_mount_the_descriptors_cli_command_of_provider_cli_admin_names_a_command_the_mount_registers(
    tmp_path: Path, at: Any
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin")})
    at(where)
    edge = build_edge(where.project, Host.current())
    try:
        form = edge.registry.view(Surface.cli)["provider.cli_admin"].cli_command
        assert form == "benchhand <provider> <admin-cmd>"
        words = form.replace("<provider>", "probe-prov").replace("<admin-cmd>", "probe").split()
        group = typer.main.get_group(_mounted(edge))
        provider = group.commands[words[1]]
        assert words[0] == "benchhand"
        assert provider.commands[words[2]].help == "Checks the provider"  # type: ignore[attr-defined]
    finally:
        edge.providers.close()  # type: ignore[union-attr]


def test_mount_a_provider_named_like_a_core_command_does_not_shadow_it(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], chain_calls: list[tuple[str, Surface]]
) -> None:
    where = world(tmp_path, {"config": manifest_text("config")})
    at(where)
    code, _, _ = cli(["config", "probe"], capsys)
    assert code == 2
    code, out, _ = cli(["config", "list", "--json"], capsys)
    assert code == 0
    assert "chain.max_arguments_bytes" in {limit["name"] for limit in json.loads(out)["payload"]["limits"]}
    assert chain_calls == [("config.list", Surface.cli)]


def test_mount_arguments_over_the_chains_budget_are_refused_before_the_provider_starts(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    at(where)
    attempts = spawns(monkeypatch)
    before = audit_entries(where)
    code, out, _ = cli(
        ["probe-prov", "probe", "--limit", "chain.max_arguments_bytes=100", "--json", "--", "x" * 200], capsys
    )
    envelope = json.loads(out)
    assert code == 1
    assert envelope["status"] == "error"
    assert envelope["findings"][0]["code"].startswith("chain.")
    assert attempts == []
    assert audit_entries(where) == before + 1
    assert envelope["provenance"]["tool"] == "provider.cli"


def test_mount_a_refused_call_with_the_provider_resident_takes_no_lease_and_dispatches_nothing(
    tmp_path: Path, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "requests.log"
    manifest = manifest_text("probe-prov", config={"log": str(log)}, resident=True)
    where = world(tmp_path, {"probe-prov": manifest})
    at(where)
    leases: list[str] = []
    real = ProviderHost.lease

    def counting(self: ProviderHost, name: str, **options: Any) -> Any:
        leases.append(name)
        return real(self, name, **options)

    monkeypatch.setattr(ProviderHost, "lease", counting)
    edge = build_edge(None, Host.current(), {"chain.max_arguments_bytes": 100})
    app = _mounted(edge)
    try:
        first = CliRunner().invoke(app, ["probe-prov", "probe", "--json"], obj=edge)
        assert first.exit_code == 0, first.output
        assert leases == ["probe-prov"]
        requests = log.read_text()
        entries = audit_entries(where)
        attempts = spawns(monkeypatch)
        second = CliRunner().invoke(app, ["probe-prov", "probe", "--json", "--", "x" * 200], obj=edge)
        assert second.exit_code == 1
        assert json.loads(second.stdout)["status"] == "error"
        assert leases == ["probe-prov"]
        assert log.read_text() == requests
        assert attempts == []
        assert audit_entries(where) == entries + 1
    finally:
        edge.providers.close()  # type: ignore[union-attr]


def test_mount_each_run_gets_one_audit_entry_and_one_stamp(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    at(where)
    before = audit_entries(where)
    code, out, _ = cli(["probe-prov", "probe", "--json"], capsys)
    assert code == 0
    assert audit_entries(where) == before + 1
    envelope = json.loads(out)
    assert envelope["provenance"]["tool"] == "provider.cli"
    assert [each["name"] for each in envelope["provenance"]["providers"]] == ["probe-prov"]


EXITS = [
    pytest.param(({"result": {"coverage": {"status": "pass"}}}, "", 0, None), id="pass"),
    pytest.param(({"result": {"coverage": {"status": "fail", "reason": "no"}}}, "", 1, None), id="fail"),
    pytest.param(
        ({"result": {"coverage": {"status": "unknown", "reason": "no"}}}, "", 1, None), id="unknown"
    ),
    pytest.param(({"fault": "hang"}, "initialize_timeout_s = 1", 2, "infra.provider.timeout"), id="timeout"),
    pytest.param(({"fault": "stray"}, "", 2, "infra.provider.protocol_violation"), id="protocol-error"),
]


@pytest.mark.parametrize("case", EXITS)
def test_mount_the_exit_code_comes_from_the_shared_table(
    tmp_path: Path,
    at: Any,
    capsys: pytest.CaptureFixture[str],
    case: tuple[dict[str, Any], str, int, str | None],
) -> None:
    config, settings, expected, first = case
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)}, settings=settings)
    at(where)
    code, out, _ = cli(["probe-prov", "probe", "--json"], capsys)
    assert code == expected
    envelope = json.loads(out)
    assert envelope["status"] == ("ok" if expected < 2 else "error")
    assert [each["code"] for each in envelope["findings"]][:1] == ([first] if first else [])


def test_mount_a_provider_that_cannot_start_exits_2(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = manifest_text("probe-prov", command=[str(tmp_path / "no-such-program")])
    where = world(tmp_path, {"probe-prov": missing})
    at(where)
    code, out, _ = cli(["probe-prov", "probe", "--json"], capsys)
    assert code == 2
    assert json.loads(out)["findings"][0]["code"] == "infra.provider.spawn_failed"


@pytest.mark.parametrize("as_json", [False, True])
def test_mount_a_seeded_stderr_marker_never_reaches_the_terminal(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], as_json: bool
) -> None:
    where = world(
        tmp_path, {"probe-prov": manifest_text("probe-prov", config={"stderr_text": SEEDED + "\n"})}
    )
    at(where)
    code, out, err = cli(["probe-prov", "probe", *(["--json"] if as_json else [])], capsys)
    assert code == 0
    assert SEEDED not in out
    assert SEEDED not in err


def test_mount_a_failures_stderr_tail_reaches_the_terminal_as_written_cut_at_the_4_kib_tail_limit(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    # T031 (FR-073): the provider exits on the hook after writing its standard error, about 11 KB that end with the
    # marker; the failure's finding carries the last 4 KiB of it, as written, and the CLI prints that finding.
    written = "".join(f"stderr line {number:05d}\n" for number in range(600)) + SEEDED + "\n"
    config = {"fault": "exit-on-hook", "stderr_text": written}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config=config)})
    at(where)
    tail = written.encode()[-4096:].decode()
    assert len(tail.encode()) == 4096 and tail.endswith(SEEDED + "\n")
    code, out, _ = cli(["probe-prov", "probe", "--json"], capsys)
    assert code == 2
    first = json.loads(out)["findings"][0]
    assert first["code"].startswith("infra.provider.")
    assert first["message"].endswith(f"\n{STDERR_LABEL}:\n{tail}")
    assert written.encode()[-4097:].decode() not in first["message"]
    # The human text on purpose: FR-073 says the CLI prints that finding's tail as written, so the text is the behaviour.
    code, out, _ = cli(["probe-prov", "probe"], capsys)
    assert code == 2
    assert f"\n{STDERR_LABEL}:\n{tail}" in out
    assert written.encode()[-4097:].decode() not in out


# ------------------------------------------------------------------------------- the names of the core commands


def test_mount_every_registered_and_read_only_command_name_is_reserved() -> None:
    registered = set(typer.main.get_group(cli_app).commands)
    assert registered | {words[0] for words in (*READ_ONLY_COMMANDS, *V8_READ_ONLY_COMMANDS)} <= CORE_COMMANDS
    assert {"doctor", "setup", "mcp", "serve", "install", "policy", "rules", "debug"} <= CORE_COMMANDS


@pytest.mark.parametrize("name", sorted(CORE_COMMANDS))
def test_mount_a_provider_named_like_any_core_command_is_never_mounted(
    tmp_path: Path, at: Any, name: str
) -> None:
    where = world(tmp_path, {name: manifest_text(name)})
    at(where)
    edge = build_edge(None, Host.current())
    try:
        group = typer.main.get_group(_mounted(edge))
        command = group.commands.get(name)
        assert command is None or "probe" not in getattr(command, "commands", {})
    finally:
        edge.providers.close()  # type: ignore[union-attr]


def test_mount_a_provider_named_doctor_is_never_mounted_so_doctor_probe_is_a_usage_error_before_dispatch(
    tmp_path: Path,
    at: Any,
    capsys: pytest.CaptureFixture[str],
    chain_calls: list[tuple[str, Surface]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # doctor is a core command (spec 009, FR-001), exempt from the settings checks; a provider of that name is never
    # mounted, so ``doctor probe`` is the doctor command's own usage error, before any call or start.
    where = world(tmp_path, {"doctor": manifest_text("doctor")})
    at(where)
    (where.project / "benchhand.toml").write_text("[chain]\nmax_arguments_bytes = 987654321\n")
    attempts = spawns(monkeypatch)
    code, out, err = cli(["doctor", "probe", "--json"], capsys)
    assert code == 2
    assert err.startswith("Usage: benchhand doctor"), err
    assert "unexpected extra argument" in err.lower(), err
    assert out == ""
    assert attempts == []
    assert chain_calls == []


# ------------------------------------------------------------------------------ the host the edge builds


def test_mount_a_listed_provider_runs_beside_an_installed_one_whose_manifest_is_under_the_provider_root(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # An installed provider's manifest lies in the server environment's site-packages. The edge gives the host and
    # the call's context that folder as the provider root, so every call opens it, a listed provider's included.
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    site = tmp_path / "site"
    info = site / "inst_dist-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: inst-dist\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[benchhand.providers]\ninst-prov = inst_pkg:main\n")
    (site / "inst_pkg").mkdir()
    (site / "inst_pkg" / "benchhand-provider.toml").write_text(manifest_text("inst-prov"))
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setattr(discovery_module, "provider_roots", lambda: (site.resolve(),))
    at(where)
    for provider in ("probe-prov", "inst-prov"):
        code, out, _ = cli([provider, "probe", "--json"], capsys)
        envelope = json.loads(out)
        assert code == 0, envelope["findings"]
        assert envelope["verdict"] == "pass"
        inputs = {(each.get("root"), each["path"]) for each in envelope["provenance"]["inputs"]}
        assert ("provider", "inst_pkg/benchhand-provider.toml") in inputs
        assert ("user-config", "probe-prov/benchhand-provider.toml") in inputs


def test_mount_an_installed_provider_under_a_distinct_platlib_is_mounted_and_its_manifest_is_stamped(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # bead bhn-92fxb: a server environment whose platlib differs from its purelib has providers in both. The edge
    # gives the host and the call's context each folder as a provider root, and no folder above them.
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    purelib, platlib = tmp_path / "lib" / "purelib", tmp_path / "lib" / "platlib"
    info = platlib / "plat_dist-1.0.dist-info"
    info.mkdir(parents=True)
    purelib.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: plat-dist\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[benchhand.providers]\nplat-prov = plat_pkg:main\n")
    (platlib / "plat_pkg").mkdir()
    (platlib / "plat_pkg" / "benchhand-provider.toml").write_text(manifest_text("plat-prov"))
    monkeypatch.syspath_prepend(str(platlib))
    real = sysconfig.get_paths
    monkeypatch.setattr(
        sysconfig,
        "get_paths",
        lambda *a, **k: {**real(*a, **k), "purelib": str(purelib), "platlib": str(platlib)},
    )
    at(where)
    assert Host.current().provider_dirs == (purelib.resolve(), platlib.resolve())
    code, out, _ = cli(["plat-prov", "probe", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 0, envelope["findings"]
    assert envelope["verdict"] == "pass"
    inputs = {(each.get("root"), each["path"]) for each in envelope["provenance"]["inputs"]}
    assert ("provider", "plat_pkg/benchhand-provider.toml") in inputs


def installed(site: Path, dist: str, package: str, manifest: str, *, record: bool = True) -> Path:
    """A distribution ``dist`` installed under ``site`` that registers its provider ``package:main``, with the
    manifest ``manifest`` in the package folder and, with ``record``, a ``RECORD`` that lists it. Gives the folder."""
    info = site / f"{dist.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(f"[benchhand.providers]\n{dist} = {package}:main\n")
    folder = site / package
    folder.mkdir()
    (folder / "benchhand-provider.toml").write_text(manifest)
    if record:
        (info / "RECORD").write_text(f"{package}/__init__.py,,\n{package}/benchhand-provider.toml,,\n")
    return folder


def split_sites(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A server environment whose ``purelib`` and ``platlib`` differ: both on ``sys.path`` and named so by
    ``sysconfig``, as ``Host.current`` reads them."""
    purelib, platlib = tmp_path / "lib" / "purelib", tmp_path / "lib" / "platlib"
    for site in (purelib, platlib):
        site.mkdir(parents=True)
        monkeypatch.syspath_prepend(str(site))
    real = sysconfig.get_paths
    monkeypatch.setattr(
        sysconfig,
        "get_paths",
        lambda *a, **k: {**real(*a, **k), "purelib": str(purelib), "platlib": str(platlib)},
    )
    return purelib, platlib


def test_edge_authorizes_io_only_in_the_verified_provider_packages_never_their_site_packages_or_a_sibling(
    tmp_path: Path, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # bead bhn-92fxb (spec 002, FR-046): purelib and platlib are where discovery searches; a call reads, names and
    # compiles only inside the provider package folders discovery verified below them
    where = world(tmp_path, {})
    purelib, platlib = split_sites(tmp_path, monkeypatch)
    pure = installed(purelib, "pure-dist", "pure_pkg", manifest_text("pure-prov"))
    plat = installed(platlib, "plat-dist", "plat_pkg", manifest_text("plat-prov"), record=False)
    for site in (purelib, platlib):
        (site / "top.toml").write_text("site")
        (site / "sibling").mkdir()
        (site / "sibling" / "data.toml").write_text("sibling")
        (site / "sibling" / "dispatch.cel.toml").write_text("# a sibling's list\n")
    at(where)
    edge = build_edge(None, Host.current())
    assert edge.providers is not None
    try:
        context = edge.context()
        assert [each.name for each in edge.providers.inspect().providers] == ["plat-prov", "pure-prov"]
        assert context.provider_roots == (plat.resolve(), pure.resolve())  # in the order of the entry points
        for folder in (pure, plat):
            accepted = open_contained(folder / "benchhand-provider.toml", context)
            accepted.handle.close()
            assert (accepted.root, accepted.path) == (
                NamedRoot.provider,
                f"{folder.name}/benchhand-provider.toml",
            )
            check_contained(NamedRoot.provider, f"{folder.name}/benchhand-provider.toml", context)
        opens: list[Path] = []
        walks: list[str] = []
        monkeypatch.setattr(containment, "_open_for_read", lambda path: opens.append(path) or -1)
        monkeypatch.setattr(rules_compile.os, "walk", lambda top, **_: walks.append(str(top)) or iter(()))
        for site in (purelib, platlib):
            for refused in (site / "top.toml", site / "sibling" / "data.toml"):
                with pytest.raises(InputOutsideRoots):
                    open_contained(refused, context)
            for name in ("top.toml", "sibling/data.toml", f"{site.name}/top.toml"):
                with pytest.raises(InputOutsideRoots):
                    check_contained(NamedRoot.provider, name, context)
            for root in (site, site / "sibling"):
                envelope = run_rules_compile(str(root), context, ToolReport(context))
                assert [each.code for each in envelope.findings] == ["rules.compile.root_invalid"]
        assert (opens, walks) == ([], [])
    finally:
        edge.providers.close()


BUILT_PROVIDER = SYNTHETIC.parent / "built_provider.py"
"""A provider that runs under a built environment's Python on the standard library alone."""
NO_DEPENDENCIES = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = []'


def test_mount_a_uv_providers_read_entry_builds_its_environment_and_runs_while_its_admin_entry_stays_refused(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The edge's host has the environment builder, with the uv on PATH and the user cache, so a uv provider's read
    # entry builds its environment, offline, and runs under that environment's Python. An admin entry of a uv
    # provider is still refused before anything is built (FR-039, bead bhn-oc3v9).
    for name in [name for name in os.environ if name.startswith("UV_")]:
        monkeypatch.delenv(name)
    for name, value in {"UV_OFFLINE": "1", "UV_NO_CONFIG": "1", "UV_PYTHON_DOWNLOADS": "never"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(tmp_path / "cache"))
    command = ["python", str(BUILT_PROVIDER), "json", "cli/run"]
    manifests = {
        "uv-prov": manifest_text("uv-prov", command=command, environment=NO_DEPENDENCIES),
        "uv-admin": manifest_text("uv-admin", access="admin", command=command, environment=NO_DEPENDENCIES),
    }
    where = world(tmp_path, manifests)
    at(where)
    code, out, _ = cli(["uv-prov", "probe", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 0, envelope["findings"]
    assert envelope["verdict"] == "pass"
    output = envelope["payload"]["output"]
    prefix = Path(output["prefix"])
    assert prefix.parent == (tmp_path / "cache" / "envs").resolve()
    assert output["env_key"] == prefix.name
    built = sorted((tmp_path / "cache" / "envs").iterdir())
    code, out, _ = cli(["uv-admin", "probe", "--json"], capsys)
    assert code == 1
    assert [each["code"] for each in json.loads(out)["findings"]] == ["provider.cli_admin_shared_env"]
    assert sorted((tmp_path / "cache" / "envs").iterdir()) == built


# ---------------------------------------------------------------------------------------- the host's cleanup

REFUSED_BEFORE_DISPATCH = [
    pytest.param(("[chain]\nmax_arguments_bytes = 987654321\n", []), id="refused-limit-setting"),
    pytest.param(("[chain\n", []), id="unreadable-settings"),
    pytest.param(("", ["--limit", "chain.no_such_limit=1"]), id="unknown-limit-option"),
]


@pytest.mark.parametrize("case", REFUSED_BEFORE_DISPATCH)
def test_mount_a_run_the_edge_refuses_before_dispatch_still_closes_the_host(
    tmp_path: Path,
    at: Any,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, list[str]],
) -> None:
    settings, options = case
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    at(where)
    (where.project / "benchhand.toml").write_text(settings)
    closed: list[ProviderHost] = []
    real = ProviderHost.close

    def recording(self: ProviderHost) -> None:
        closed.append(self)
        real(self)

    monkeypatch.setattr(ProviderHost, "close", recording)
    code, _, err = cli(["probe-prov", "probe", *options], capsys)
    assert code == 2, err
    assert err.startswith("error "), err
    assert len(closed) == 1


# ------------------------------------------------------------------------------ the cache the builder writes in


@pytest.mark.parametrize("target", ["project", "elsewhere"])
def test_mount_an_envs_folder_linked_into_the_project_or_out_of_the_cache_is_refused_before_any_build_or_start(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    # spec 010 A-3: environments live outside every project. A <cache>/envs that is a link into the project, or out
    # of the cache, gets no build lock and no environment, and no uv command or provider runs (delta1 P1).
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(tmp_path / "cache"))
    command = ["python", str(BUILT_PROVIDER), "json", "cli/run"]
    where = world(
        tmp_path, {"uv-prov": manifest_text("uv-prov", command=command, environment=NO_DEPENDENCIES)}
    )
    at(where)
    placed = Host.current
    monkeypatch.setattr(
        Host, "current", lambda: dataclasses.replace(placed(), uv=str(tmp_path / "bin" / "uv"))
    )
    linked = where.project / "envs" if target == "project" else tmp_path / "elsewhere"
    linked.mkdir()
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "envs").symlink_to(linked)
    attempts = spawns(monkeypatch)
    code, out, _ = cli(["uv-prov", "probe", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 2, envelope["findings"]
    assert [each["code"] for each in envelope["findings"]] == ["infra.provider.out_dir_refused"]
    assert "envs folder" in envelope["findings"][0]["message"]
    assert attempts == []
    assert list(linked.iterdir()) == []


def test_edge_the_builder_gets_the_cache_with_its_links_resolved(
    tmp_path: Path, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The tool body checks <cache>/envs under the cache's resolved path, so the builder must write under that path.
    real = tmp_path / "real-cache"
    real.mkdir()
    (tmp_path / "cache-link").symlink_to(real)
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    at(where)
    caches: list[Path] = []

    def recording(uv: str, cache: Path, **options: Any) -> EnvironmentBuilder:
        caches.append(cache)
        return EnvironmentBuilder(uv, cache, **options)

    monkeypatch.setattr(edge_module, "EnvironmentBuilder", recording)
    environ = {"BENCHHAND_CACHE_DIR": str(tmp_path / "cache-link")}
    host = dataclasses.replace(Host.current(), uv=str(tmp_path / "bin" / "uv"), environ=environ)
    edge = build_edge(None, host)
    edge.providers.close()  # type: ignore[union-attr]
    assert caches == [real.resolve()]


def test_edge_the_builder_gets_benchhand_wheelhouse_from_the_working_folder_with_its_links_resolved(
    tmp_path: Path, at: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An installed candidate's lock pins wheels no index has; the build takes them from this folder by their sha256
    # (docs/release/candidates.md). uv runs in the cache's envs folder, so a relative value is resolved here.
    real = tmp_path / "bh-rc1"
    real.mkdir()
    (tmp_path / "wheels-link").symlink_to(real)
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    at(where)
    wheelhouses: list[Path | None] = []

    def recording(uv: str, cache: Path, **options: Any) -> EnvironmentBuilder:
        wheelhouses.append(options.get("wheelhouse"))
        return EnvironmentBuilder(uv, cache, **options)

    monkeypatch.setattr(edge_module, "EnvironmentBuilder", recording)
    uv = str(tmp_path / "bin" / "uv")
    for environ in ({"BENCHHAND_WHEELHOUSE": "wheels-link"}, {}):
        host = dataclasses.replace(Host.current(), cwd=tmp_path, uv=uv, environ=environ)
        edge = build_edge(where.project, host)
        edge.providers.close()  # type: ignore[union-attr]
    assert wheelhouses == [real.resolve(), None]


def test_edge_a_uv_found_through_a_relative_path_entry_is_made_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The builder runs uv in the cache's envs folder, where a relative PATH entry names nothing (delta1 P2).
    program = tmp_path / "bin" / "uv"
    program.parent.mkdir()
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "bin")
    found = Host.current().uv
    assert found is not None
    assert Path(found).is_absolute()
    assert Path(found) == program


# ------------------------------------------------------------------------------ acceptance (bead bhn-gxh5)

ECHO_DIR = PACKAGES / "benchhand-provider" / "examples" / "echo"
"""The reference provider: the only built-in provider until the Phase 4 providers exist."""
STAND_IN_CLI = [("echo", "probe", "read")]
"""The ``cli`` entries of the reference provider, which the acceptance tests install as the built-in provider so
that a built-in command runs without a FreeCAD (``as_builtin``)."""


def builtin_manifests() -> list[Path]:
    """The manifest of each built-in provider: those packaged under ``benchhand_core.providers.builtin``, or the
    reference provider's while that folder is empty."""
    packaged = sorted(Path(builtin_package.__file__).parent.glob(f"*/{MANIFEST_FILE}"))
    return packaged or [ECHO_DIR / MANIFEST_FILE]


def as_builtin(builtin: Path) -> Path:
    """The reference provider's real manifest as the built-in folder ``builtin`` holds it, in ``echo/``, its command
    and its environment the only change: the system's Python runs the real ``provider.py``, so nothing is built."""
    text = (ECHO_DIR / MANIFEST_FILE).read_text()
    text = re.sub(
        r"(?m)^command = .*$",
        f"command = {json.dumps([sys.executable, str(ECHO_DIR / 'provider.py')])}",
        text,
    )
    text = re.sub(r"(?s)\[environment\].*?(?=\[needs\])", '[environment]\nkind = "system"\n\n', text)
    manifest = builtin / "echo" / MANIFEST_FILE
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(text)
    return manifest


def installed_benchhand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install benchhand as a wheel installs it, into a site-packages folder that is the server environment's
    ``purelib`` and ``platlib``: the ``benchhand`` package beside ``benchhand_core``, the ``package`` root's first
    folder, whose ``providers/builtin/`` discovery reads the built-in providers from. The modules' own ``__file__``
    places them, so ``Host.current`` gives the production roots. Gives the built-in folder, which holds no provider
    yet."""
    site = tmp_path / "site-packages"
    builtin = site / "benchhand_core" / "providers" / "builtin"
    builtin.mkdir(parents=True)
    (site / "benchhand").mkdir()
    monkeypatch.setattr(benchhand_core, "__file__", str(site / "benchhand_core" / "__init__.py"))
    monkeypatch.setattr(builtin_package, "__file__", str(builtin / "__init__.py"))
    real_paths = sysconfig.get_paths
    monkeypatch.setattr(
        sysconfig,
        "get_paths",
        lambda *a, **k: {**real_paths(*a, **k), "purelib": str(site), "platlib": str(site)},
    )
    current = Host.current()
    assert (current.package_dir, current.builtin_dir, current.provider_dirs) == (
        site / "benchhand_core",
        builtin,
        (site.resolve(),),
    )
    return builtin


def mount_inputs(envelope: dict[str, Any]) -> dict[tuple[str | None, str], str]:
    """The files a printed envelope's stamp lists, by ``(root, path)``, with their sha256."""
    return {(each.get("root"), each["path"]): each["sha256"] for each in envelope["provenance"]["inputs"]}


def test_acceptance_a_mount_calls_stamp_lists_the_provider_with_its_code_digest_and_every_file_read_with_its_root(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    reply = {**CLI_RUN, "provider": {"name": "reply-name", "version": "9.9.9", "codeDigest": DIGEST}}
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", config={"reply": reply})})
    (where.project / "benchhand.toml").write_text("[providers]\ninitialize_timeout_s = 30\n")
    at(where)
    code, out, err = cli(["probe-prov", "probe", "--json"], capsys)
    assert out, err
    envelope = json.loads(out)
    assert code == 0, envelope["findings"]
    assert envelope["provenance"]["providers"] == [
        {"name": "probe-prov", "version": "1.2.3", "code_sha256": DIGEST}
    ]
    assert mount_inputs(envelope) == {
        (None, "benchhand.toml"): sha256_of(where.project / "benchhand.toml"),
        ("user-config", "benchhand.toml"): sha256_of(where.user / "benchhand.toml"),
        ("user-config", "probe-prov/benchhand-provider.toml"): sha256_of(where.providers["probe-prov"]),
        **{
            ("provider", f"benchhand_kernel/{kernel}/benchhand-provider.toml"): sha256_of(
                Path(
                    str(
                        metadata.distribution("benchhand-kernel").locate_file(
                            f"benchhand_kernel/{kernel}/benchhand-provider.toml"
                        )
                    )
                )
            )
            for kernel in ("build123d", "cadquery")
        },  # this environment's registered providers, which discovery read too
    }


def test_acceptance_a_mount_call_of_a_built_in_provider_stamps_its_manifest_under_the_package_root(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {})
    at(where)
    manifest = as_builtin(installed_benchhand(tmp_path, monkeypatch))
    code, out, _ = cli(["echo", "probe", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 0, envelope["findings"]
    assert [(each["name"], each["version"]) for each in envelope["provenance"]["providers"]] == [
        ("echo", "1.0.0")
    ]
    inputs = mount_inputs(envelope)
    assert inputs[("package", "providers/builtin/echo/benchhand-provider.toml")] == sha256_of(manifest)
    assert [
        path for root, path in inputs if root == "provider"
    ] == []  # its site-packages is no provider's package


def test_acceptance_a_refused_mount_call_stamps_the_files_read_before_the_refusal(
    tmp_path: Path, at: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov")})
    at(where)
    manifest = where.providers["probe-prov"]
    real = Edge.call

    def after_discovery(self: Edge, tool: str, raw: bytes) -> Any:
        """The mount has discovered the provider by now; break its manifest before the call runs, so the reload
        refuses it (bead bhn-krsec)."""
        manifest.write_text(manifest.read_text().replace('version = "1.2.3"', "version = [1.2.3"))
        return real(self, tool, raw)

    monkeypatch.setattr(Edge, "call", after_discovery)
    attempts = spawns(monkeypatch)
    code, out, _ = cli(["probe-prov", "probe", "--json"], capsys)
    envelope = json.loads(out)
    assert code == 2
    assert envelope["findings"][0]["code"] == "infra.provider.manifest_changed"
    assert attempts == []
    assert set(mount_inputs(envelope)) == {
        (None, "benchhand.toml"),  # the project's own, which marks it (design-v8.7 §1)
        ("user-config", "benchhand.toml"),
        ("user-config", "probe-prov/benchhand-provider.toml"),
    }
    assert envelope["provenance"]["providers"] == []


def test_acceptance_every_built_in_provider_declares_a_read_only_probe() -> None:
    """The inventory is the shipped manifests, not a list kept here (PR #1816 review r1): it isn't empty, and each
    built-in provider declares a ``probe`` whose access is ``read``, whatever other entries it declares.
    ``test_cli_providers_list.py`` holds that the listing names each of them."""
    manifests = [load_manifest(path) for path in builtin_manifests()]
    probes = {
        manifest.name: [entry.access.value for entry in (manifest.cli or []) if entry.name == "probe"]
        for manifest in manifests
    }

    assert "freecad" in probes and len(probes) == len(manifests)
    assert probes == dict.fromkeys(probes, ["read"])


def record_files(project: Path) -> dict[str, str]:
    """The sha256 of each file of the design record, the sealed output, the releases and the flow state."""
    zones = ("parts", "decisions", "releases", ".benchhand/recovered")
    return {
        path.relative_to(project).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for zone in zones
        for path in sorted((project / zone).rglob("*"))
        if path.is_file()
    }


def fixture_record(project: Path) -> None:
    """A project with something in each zone: a part, a decision, a release and a recovered file."""
    files = {
        "parts/bracket/part.toml": 'title = "Bracket"\n',
        "decisions/D-001.md": '+++\nid = "D-001"\n+++\nThe bracket holds 20 kg.\n',
        "releases/A/bracket.step": "ISO-10303-21;\nEND-ISO-10303-21;\n",
        ".benchhand/recovered/notes.txt": "kept\n",
    }
    for relative, text in files.items():
        (project / relative).parent.mkdir(parents=True, exist_ok=True)
        (project / relative).write_text(text)


@pytest.mark.parametrize("entry", STAND_IN_CLI, ids=lambda entry: " ".join(entry[:2]))
def test_acceptance_a_built_in_providers_subcommand_leaves_the_record_sealed_output_releases_and_flow_unchanged(
    tmp_path: Path,
    at: Any,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    entry: tuple[str, str, str],
) -> None:
    provider, command, access = entry
    where = world(tmp_path, {})
    at(where)
    as_builtin(installed_benchhand(tmp_path, monkeypatch))
    fixture_record(where.project)
    before = record_files(where.project)
    assert len(before) == 4
    code, out, _ = cli([provider, command, "--json"], capsys)
    envelope = json.loads(out)
    assert envelope["provenance"]["tool"] == TOOLS_BY_ACCESS[access]
    assert code == 0, envelope["findings"]
    assert record_files(where.project) == before


TOOLS_BY_ACCESS = {"read": "provider.cli", "admin": "provider.cli_admin"}
