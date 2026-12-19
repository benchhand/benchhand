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
import hashlib
import io
import json
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import benchhand
import benchhand_core.providers.process as process_module
import pytest
from benchhand_contracts import ProvenanceStamp
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.middleware import CallContext, ChainSlots, PlaceholderBody, Surface, ToolRegistry
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.key import EnvironmentKey
from benchhand_core.providers.environments.warmer import EnvironmentState, EnvironmentWarmer
from benchhand_core.tools.provider_cli import provider_cli_body

SYNTHETIC = (
    Path(__file__).resolve().parents[3] / "benchhand-core" / "tests" / "fixtures" / "synthetic_provider.py"
)
FLAGS = defined_flags(Path(benchhand.__file__).parent / "flags.yaml")
DIGEST = "ab" * 32
CLI_RUN = {"hooks": [{"kind": "cli", "id": "run"}]}
"""The ``initialize`` reply keys that make the synthetic provider declare ``cli/run``."""
INFRA = "infra.provider."


@pytest.fixture(autouse=True)
def private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the user's state, cache and home folders in the test's own folder."""
    for name in ("HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home" / name.lower()))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_CACHE_DIR", "BENCHHAND_PREBUILT_ENVS"):
        monkeypatch.delenv(name, raising=False)


def manifest_text(
    name: str,
    *,
    access: str = "read",
    config: dict[str, Any] | None = None,
    command: list[str] | None = None,
    environment: str = 'kind = "system"',
) -> str:
    """A manifest of one ``cli`` entry, ``probe``, whose provider is the synthetic one run with ``config``."""
    given = {"log": "/dev/null", "reply": CLI_RUN, **(config or {})}
    program = command or [sys.executable, str(SYNTHETIC), json.dumps(given)]
    return "\n".join(
        [
            f'name = "{name}"',
            'version = "1.2.3"',
            'kinds = ["cli"]',
            f"command = {json.dumps(program)}",
            "resident = false",
            "",
            "[protocol]",
            "min = 1",
            "max = 1",
            "",
            "[[hooks]]",
            'kind = "cli"',
            'id = "run"',
            "",
            "[[cli]]",
            'name = "probe"',
            'summary = "Checks the provider"',
            f'access = "{access}"',
            "",
            "[environment]",
            environment,
            "",
            "[needs]",
            "freecad = false",
            "chromium = false",
            "network = false",
            "",
        ]
    )


@dataclass
class World:
    """A project, a user folder with a ``benchhand.toml`` that lists each provider, and the host over them."""

    root: Path
    providers: dict[str, Path]

    @property
    def project(self) -> Path:
        return self.root / "project"

    @property
    def user(self) -> Path:
        return self.root / "user"

    def roots(self) -> InputRoots:
        return InputRoots(
            project=self.project,
            user_config=self.user,
            package=self.root / "builtin",
            provider=self.root / "site",
        )

    def host(self, extra: str = "", **options: Any) -> ProviderHost:
        loaded = load_config(
            ConfigPaths(
                user_file=self.user / "benchhand.toml",
                project_file=self.project / "benchhand.toml",
                home=self.root / "home",
            )
        )
        return ProviderHost(
            loaded,
            project_root=self.project,
            builtin_root=self.root / "builtin",
            roots=[self.root / "site"],
            input_roots=self.roots(),
            **options,
        )

    def context(self, call_id: str = "call-1", surface: Surface = Surface.cli) -> CallContext:
        roots = self.roots()
        return CallContext(
            project_root=roots.project,
            session_id="session",
            call_id=call_id,
            benchhand_version="0.0.0",
            surface=surface,
            user_config_root=roots.user_config,
            package_root=roots.package,
            provider_root=roots.provider,
        )


def world(root: Path, manifests: dict[str, str], settings: str = "") -> World:
    """The providers ``manifests`` (by name) listed by the user's ``benchhand.toml``, whose ``[providers]`` table
    also holds the lines of ``settings``."""
    for folder in ("project", "builtin", "site"):
        (root / folder).mkdir(exist_ok=True)
    paths: dict[str, Path] = {}
    for name, text in manifests.items():
        (root / "user" / name).mkdir(parents=True, exist_ok=True)
        paths[name] = root / "user" / name / "benchhand-provider.toml"
        paths[name].write_text(text)
    listing = json.dumps([f"{name}/benchhand-provider.toml" for name in manifests])
    (root / "user" / "benchhand.toml").write_text(f"[providers]\n{settings}\nmanifests = {listing}\n")
    return World(root, paths)


def tool_chain(host: ProviderHost, cache: Path) -> Any:
    """The registry's chain with ``provider.cli`` and ``provider.cli_admin`` bound to the one body, and the provenance
    step asking ``host`` for the providers a call used."""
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


def test_body_an_admin_entry_of_a_private_environment_runs_under_provider_cli_admin(
    tmp_path: Path, hosts: list[ProviderHost]
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin")})
    host = where.host()
    hosts.append(host)
    result = run(where, host, tool="provider.cli_admin")
    assert result.status is EnvelopeStatus.ok, [(f.code, f.message) for f in result.findings]
    assert result.verdict is Verdict.pass_


class KeyedWarmer(EnvironmentWarmer):
    """A warmer whose providers have resolved to the environment keys it is given, as after a warm-up."""

    def __init__(self, cache: Path, keys: dict[str, str]) -> None:
        super().__init__(EnvironmentBuilder("uv", cache), lambda _provider: None)
        self._keys = keys

    def state(self, provider: str) -> EnvironmentState:
        digest = self._keys.get(provider)
        key = None if digest is None else EnvironmentKey(digest)
        return EnvironmentState(provider, "finished", "ready", key=key)


UV = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]'
OTHER = "c" * 64


@pytest.mark.parametrize("sharing", ["shared", "prebuilt"])
def test_body_an_admin_entry_on_a_shared_or_prebuilt_environment_is_refused_and_starts_no_process(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch, sharing: str
) -> None:
    manifests = {
        "probe-prov": manifest_text("probe-prov", access="admin", environment=UV),
        "other-prov": manifest_text("other-prov", environment=UV),
    }
    where = world(tmp_path, manifests)
    keys = {"probe-prov": DIGEST, "other-prov": DIGEST if sharing == "shared" else OTHER}
    if sharing == "prebuilt":
        (tmp_path / "image" / DIGEST).mkdir(parents=True)
        monkeypatch.setenv("BENCHHAND_PREBUILT_ENVS", str(tmp_path / "image"))
    host = where.host(
        warmer=KeyedWarmer(tmp_path / "cache", keys), builder=EnvironmentBuilder("uv", tmp_path)
    )
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host, tool="provider.cli_admin")
    assert result.status is EnvelopeStatus.error
    assert finding_codes(result) == ["provider.cli_admin_shared_env"]
    assert attempts == []


def test_body_an_admin_entry_whose_environment_key_is_not_known_is_refused_too(
    tmp_path: Path, hosts: list[ProviderHost], monkeypatch: pytest.MonkeyPatch
) -> None:
    where = world(tmp_path, {"probe-prov": manifest_text("probe-prov", access="admin", environment=UV)})
    host = where.host(warmer=KeyedWarmer(tmp_path / "cache", {}), builder=EnvironmentBuilder("uv", tmp_path))
    hosts.append(host)
    host.discover()
    attempts = spawns(monkeypatch)
    result = run(where, host, tool="provider.cli_admin")
    assert finding_codes(result) == ["provider.cli_admin_shared_env"]
    assert attempts == []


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
