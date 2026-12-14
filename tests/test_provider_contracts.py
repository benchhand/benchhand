# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider/settings contract, the providers table of benchhand.toml (spec 010, plan Contracts, New 1; FR-019,
FR-042, FR-044), the provider/protocol 1.2.0 changes: codeDigest and the cli/run params (plan Contracts, Changed;
FR-029, FR-052), and the provider/manifest 1.2.0 changes: ProviderName, cli access, the pinned files and the uv lock
(FR-051, FR-053, FR-062, FR-071; lead decision 010-Q2), and provider/cli 0.1.0: the mount's inputs and its two
descriptors (plan Contracts, New 2; FR-051, FR-053; lead decision 010-Q1). Each case runs through the published
schema in Python, the generated model or its checked wrapper, and the generated Ajv validator."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, NamedTuple

import benchhand_contracts
import pytest
from benchhand_contracts import ContractRefusal, ProviderManifest, violations
from benchhand_contracts.models.provider.cli_schema import (
    BenchhandProviderCliArgumentsProvisional,
    ProviderCliAdminInput,
    ProviderCliReadInput,
)
from benchhand_contracts.models.provider.protocol_schema import CliRunParams, InitializeResult
from benchhand_contracts.models.provider.settings_schema import BenchhandProviderSettingsProvisional
from benchhand_core.middleware import Surface, ToolRegistry
from benchhand_core.middleware.descriptors import defined_flags
from pydantic import ValidationError
from registry_bodies import shipped_bodies

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
SETTINGS = f"{CONTRACTS}provider/settings.schema.json"
PROTOCOL = f"{CONTRACTS}provider/protocol.schema.json"
PACKAGE = Path(benchhand_contracts.__file__).parent
VALIDATORS = Path(__file__).resolve().parents[1] / "ui/shared/contracts"
DIGEST = "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a"
MANIFEST = "providers/kernel-local/benchhand-provider.toml"
FLAGS_FILE = Path(__file__).resolve().parents[1] / "packages/benchhand/src/benchhand/flags.yaml"


def _published() -> dict[str, Any]:
    return json.loads((PACKAGE / "schemas/provider/settings.schema.json").read_text())


def _examples() -> list[dict[str, Any]]:
    examples = json.loads((PACKAGE / "examples/provider/settings.examples.json").read_text())
    (case,) = (case for case in examples["cases"] if case["schema_id"] == SETTINGS)
    return case["valid"]


class Refused(NamedTuple):
    """A settings table the contract refuses, where it fails and the keyword that refuses it."""

    instance: dict[str, Any]
    pointer: str  # "" is the table itself
    schema_path: str


HOST_LIMIT_FIELDS = {
    "initialize_timeout_s": (60, 1),
    "shutdown_timeout_s": (5, 1),
    "stderr_ring_bytes": (65_536, 65_536),
    "stderr_tail_bytes": (4_096, 1),
    "build_timeout_s": (900, 1),
    "build_lock_wait_s": (900, 1),
    "download_timeout_s": (600, 1),
    "download_max_bytes": (2_147_483_648, 1),
    "warm_pool_size": (4, 1),
    "build_queue_keys": (16, 1),
    "request_queue_length": (64, 1),
}
"""provider/settings 0.4.0's fields for spec 010's host timers and bounds (FR-004, FR-019, FR-022, FR-075): each
one's default and minimum, from research R9."""

REFUSED = {
    "timeout-key-with-a-space": Refused(
        {"timeouts": {"solver solve": 60}},
        "/timeouts/solver solve",
        f"{SETTINGS}#/properties/timeouts/propertyNames/pattern",
    ),
    "timeout-key-with-an-uppercase-method": Refused(
        {"timeouts": {"solver/Solve": 60}},
        "/timeouts/solver~1Solve",
        f"{SETTINGS}#/properties/timeouts/propertyNames/pattern",
    ),
    "timeout-key-with-an-uppercase-provider": Refused(
        {"timeouts": {"Solver-casadi:solver/solve": 60}},
        "/timeouts/Solver-casadi:solver~1solve",
        f"{SETTINGS}#/properties/timeouts/propertyNames/pattern",
    ),
    "timeout-key-without-a-hook-id": Refused(
        {"timeouts": {"solver": 60}},
        "/timeouts/solver",
        f"{SETTINGS}#/properties/timeouts/propertyNames/pattern",
    ),
    "timeout-of-zero": Refused(
        {"timeouts": {"solver/solve": 0}},
        "/timeouts/solver~1solve",
        f"{SETTINGS}#/properties/timeouts/additionalProperties/minimum",
    ),
    "timeout-of-a-fraction": Refused(
        {"timeouts": {"solver/solve": 1.5}},
        "/timeouts/solver~1solve",
        f"{SETTINGS}#/properties/timeouts/additionalProperties/type",
    ),
    "env-passthrough-name-with-an-equals-sign": Refused(
        {"env_passthrough": ["A=B"]},
        "/env_passthrough/0",
        f"{SETTINGS}#/properties/env_passthrough/items/pattern",
    ),
    "env-passthrough-name-starting-with-a-digit": Refused(
        {"env_passthrough": ["1A"]},
        "/env_passthrough/0",
        f"{SETTINGS}#/properties/env_passthrough/items/pattern",
    ),
    "empty-manifest-path": Refused(
        {"manifests": [""]}, "/manifests/0", f"{SETTINGS}#/$defs/ProviderManifestEntry/anyOf/0/pattern"
    ),
    "absolute-plain-manifest-path": Refused(
        {"manifests": ["/home/dev/providers/kernel-local/benchhand-provider.toml"]},
        "/manifests/0",
        f"{SETTINGS}#/$defs/ProviderManifestEntry/anyOf/0/pattern",
    ),
    "empty-pinned-manifest-path": Refused(
        {"manifests": [{"path": "", "sha256": DIGEST}]},
        "/manifests/0/path",
        f"{SETTINGS}#/$defs/PinnedManifest/properties/path/minLength",
    ),
    "pinned-manifest-uppercase-sha256": Refused(
        {"manifests": [{"path": MANIFEST, "sha256": DIGEST.upper()}]},
        "/manifests/0/sha256",
        f"{PROTOCOL}#/$defs/Sha256/pattern",
    ),
    "pinned-manifest-without-sha256": Refused(
        {"manifests": [{"path": MANIFEST}]}, "/manifests/0", f"{SETTINGS}#/$defs/PinnedManifest/required"
    ),
    "hook-timeout-of-zero": Refused(
        {"hook_timeout_s": 0}, "/hook_timeout_s", f"{SETTINGS}#/properties/hook_timeout_s/minimum"
    ),
    "long-hook-timeout-of-zero": Refused(
        {"long_hook_timeout_s": 0},
        "/long_hook_timeout_s",
        f"{SETTINGS}#/properties/long_hook_timeout_s/minimum",
    ),
    **{
        f"{field}-below-its-minimum": Refused(
            {field: minimum - 1}, f"/{field}", f"{SETTINGS}#/properties/{field}/minimum"
        )
        for field, (_, minimum) in HOST_LIMIT_FIELDS.items()
    },
    "unknown-key": Refused({"init_timeout_s": 60}, "", f"{SETTINGS}#/additionalProperties"),
    "select-of-a-bad-name": Refused(
        {"select": ["solver-casadi", "Solver"]},
        "/select/1",
        f"{CONTRACTS}provider/manifest.schema.json#/$defs/ProviderName/pattern",
    ),
    "select-of-a-string": Refused(
        {"select": "solver-casadi"}, "/select", f"{SETTINGS}#/properties/select/type"
    ),
}

DUPLICATE_SELECT = {"select": ["solver-casadi", "kernel-local", "solver-casadi"]}
"""A selection that names one provider twice: the schema refuses it by ``uniqueItems``, which the generated
model doesn't check, so the loader, which validates against the schema, refuses it."""


def test_the_settings_contract_is_provisional_at_0_4_0() -> None:
    published = _published()
    assert (published["x-version"], published["x-status"]) == ("0.4.0", "provisional")


def test_each_host_limit_field_has_its_research_r9_default_and_minimum() -> None:
    properties = _published()["properties"]
    for field, (default, minimum) in HOST_LIMIT_FIELDS.items():
        assert properties[field] == {
            "type": "integer",
            "minimum": minimum,
            "default": default,
            "description": properties[field]["description"],
        }, field
    assert violations(SETTINGS, {field: default for field, (default, _) in HOST_LIMIT_FIELDS.items()}) == []


def test_the_settings_examples_are_valid_in_the_schema_and_the_model() -> None:
    examples = _examples()
    assert examples[0] == {}
    assert examples[1]["select"] == ["solver-casadi", "kernel-local"]
    assert examples[2] == {"select": []}
    assert [type(item) for item in examples[3]["manifests"]] == [str, dict]
    assert set(examples[4]["timeouts"]) == {"solver/solve", "solver-casadi:solver/solve"}
    assert examples[5] == {"env_passthrough": ["HTTPS_PROXY", "SSH_AUTH_SOCK"]}
    assert examples[6]["stderr_ring_bytes"] == 262_144
    for instance in examples:
        assert violations(SETTINGS, instance) == []
        BenchhandProviderSettingsProvisional.model_validate(instance)


def test_an_empty_providers_table_takes_the_class_defaults() -> None:
    settings = BenchhandProviderSettingsProvisional.model_validate({})
    assert settings.model_dump(exclude_none=True) == {
        "hook_timeout_s": 300,
        "long_hook_timeout_s": 3600,
        "initialize_timeout_s": 60,
        "shutdown_timeout_s": 5,
        "stderr_ring_bytes": 65_536,
        "stderr_tail_bytes": 4_096,
        "build_timeout_s": 900,
        "build_lock_wait_s": 900,
        "download_timeout_s": 600,
        "download_max_bytes": 2_147_483_648,
        "warm_pool_size": 4,
        "build_queue_keys": 16,
        "request_queue_length": 64,
    }


ACCEPTED = {
    "absolute-pinned-manifest-path": {
        "manifests": [{"path": "/home/dev/providers/kernel-local/benchhand-provider.toml", "sha256": DIGEST}]
    },
    "relative-pinned-manifest-path": {"manifests": [{"path": MANIFEST, "sha256": DIGEST}]},
    "plain-manifest-path-above-the-file": {
        "manifests": ["../providers/kernel-local/benchhand-provider.toml"]
    },
    "select-of-unique-names": {"select": ["solver-casadi", "kernel-local"]},
    "select-of-none": {"select": []},
    "env-passthrough-names": {"env_passthrough": ["HTTPS_PROXY", "_private", "A1"]},
    "env-passthrough-of-none": {"env_passthrough": []},
}


@pytest.mark.parametrize("instance", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_the_settings_schema_and_model_accept(instance: dict[str, Any]) -> None:
    assert violations(SETTINGS, instance) == []
    BenchhandProviderSettingsProvisional.model_validate(instance)


@pytest.mark.parametrize("case", REFUSED.values(), ids=REFUSED.keys())
def test_the_settings_schema_refuses(case: Refused) -> None:
    found = violations(SETTINGS, case.instance)
    assert {(violation.pointer, violation.schema_path) for violation in found} == {
        (case.pointer, case.schema_path)
    }


@pytest.mark.parametrize("case", REFUSED.values(), ids=REFUSED.keys())
def test_the_settings_model_refuses(case: Refused) -> None:
    with pytest.raises(ValidationError):
        BenchhandProviderSettingsProvisional.model_validate(case.instance)


def test_the_settings_schema_refuses_a_selection_that_names_a_provider_twice() -> None:
    found = violations(SETTINGS, DUPLICATE_SELECT)
    assert {(violation.pointer, violation.schema_path) for violation in found} == {
        ("/select", f"{SETTINGS}#/properties/select/uniqueItems")
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema(tmp_path: Path) -> None:
    valid = [*_examples(), *ACCEPTED.values()]
    instances = [*valid, *(case.instance for case in REFUSED.values()), DUPLICATE_SELECT]
    runner = tmp_path / "run.mjs"
    runner.write_text(
        f"const {{ validate }} = await import({json.dumps((VALIDATORS / 'provider/settings.validate.js').as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    output = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True).stdout
    assert json.loads(output) == [True] * len(valid) + [False] * (len(REFUSED) + 1)


# --- provider/protocol 1.2.0 ---------------------------------------------------------------------------------

INITIALIZE_RESULT = f"{PROTOCOL}#/$defs/InitializeResult"
CLI_RUN_PARAMS = f"{PROTOCOL}#/$defs/CliRunParams"
SHA256_PATTERN = f"{PROTOCOL}#/$defs/Sha256/pattern"


def _initialize_result(**provider: Any) -> dict[str, Any]:
    return {
        "protocolVersion": 1,
        "provider": {"name": "benchhand-build123d", "version": "0.1.0", **provider},
        "hooks": [{"kind": "kernel", "id": "build123d"}],
        "features": {"required": [], "optional": []},
        "limits": {},
        "needs": {"freecad": False, "chromium": False, "network": False},
    }


def _cli_run_params(**input_: Any) -> dict[str, Any]:
    return {"projectRoot": "/work/lamp", "outDir": "/work/lamp/out", "input": input_}


def _cli_run_request(params: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 8, "method": "cli/run", "params": params}


def test_the_protocol_contract_is_at_1_2_0_and_protocol_version_1() -> None:
    published = json.loads((PACKAGE / "schemas/provider/protocol.schema.json").read_text())
    assert (published["x-version"], published["x-protocol-version"]) == ("1.2.1", 1)


PROTOCOL_ACCEPTED = {
    "initialize-reply-without-code-digest": (INITIALIZE_RESULT, _initialize_result()),
    "initialize-reply-with-code-digest": (INITIALIZE_RESULT, _initialize_result(codeDigest=DIGEST)),
    "cli-run-params-without-args": (CLI_RUN_PARAMS, _cli_run_params(command="probe", args=[])),
    "cli-run-params-with-args": (CLI_RUN_PARAMS, _cli_run_params(command="env-sync", args=["--dry-run", ""])),
}


@pytest.mark.parametrize(("schema_id", "instance"), PROTOCOL_ACCEPTED.values(), ids=PROTOCOL_ACCEPTED.keys())
def test_the_protocol_schema_and_model_accept(schema_id: str, instance: dict[str, Any]) -> None:
    assert violations(schema_id, instance) == []
    model = InitializeResult if schema_id == INITIALIZE_RESULT else CliRunParams
    assert (
        model.model_validate(instance).model_dump(mode="json", by_alias=True, exclude_none=True) == instance
    )


def test_a_cli_run_request_for_probe_without_arguments_is_a_protocol_message() -> None:
    params = _cli_run_params(command="probe", args=[])
    assert violations(PROTOCOL, _cli_run_request(params)) == []
    assert violations(CLI_RUN_PARAMS, params) == []


class ProtocolRefused(NamedTuple):
    """A protocol shape the contract refuses, where it fails and the keyword that refuses it."""

    schema_id: str
    instance: dict[str, Any]
    pointer: str
    schema_path: str


PROTOCOL_REFUSED = {
    "code-digest-in-uppercase": ProtocolRefused(
        INITIALIZE_RESULT,
        _initialize_result(codeDigest=DIGEST.upper()),
        "/provider/codeDigest",
        SHA256_PATTERN,
    ),
    "code-digest-too-short": ProtocolRefused(
        INITIALIZE_RESULT, _initialize_result(codeDigest=DIGEST[:63]), "/provider/codeDigest", SHA256_PATTERN
    ),
    "cli-run-command-in-uppercase": ProtocolRefused(
        CLI_RUN_PARAMS,
        _cli_run_params(command="Probe", args=[]),
        "/input/command",
        f"{PROTOCOL}#/$defs/CliCommandName/pattern",
    ),
    "cli-run-arg-not-a-string": ProtocolRefused(
        CLI_RUN_PARAMS,
        _cli_run_params(command="probe", args=["--parts", 3]),
        "/input/args/1",
        f"{PROTOCOL}#/$defs/CliRunInput/properties/args/items/type",
    ),
    "cli-run-without-args": ProtocolRefused(
        CLI_RUN_PARAMS, _cli_run_params(command="probe"), "/input", f"{PROTOCOL}#/$defs/CliRunInput/required"
    ),
    "cli-run-with-an-open-input": ProtocolRefused(
        CLI_RUN_PARAMS,
        _cli_run_params(command="probe", args=[], parts=["LMP-0003"]),
        "/input",
        f"{PROTOCOL}#/$defs/CliRunInput/additionalProperties",
    ),
}

# The generated model types an optional field as `X | None`, so only the published schema and Ajv refuse a null:
# a reader validates the raw message with `benchhand_contracts.violations` at the boundary.
NULL_CODE_DIGEST = _initialize_result(codeDigest=None)


def test_hook_params_base_example_is_no_longer_cli_run_params() -> None:
    """1.1.1's CliRunParams was HookParamsBase; 1.2.0 refuses its example, an open input without command and args."""
    (example,) = json.loads((PACKAGE / "schemas/provider/protocol.schema.json").read_text())["$defs"][
        "HookParamsBase"
    ]["examples"]
    assert violations(f"{PROTOCOL}#/$defs/HookParamsBase", example) == []
    found = violations(CLI_RUN_PARAMS, example)
    assert {(violation.pointer, violation.schema_path) for violation in found} == {
        ("/input", f"{PROTOCOL}#/$defs/CliRunInput/required"),
        ("/input", f"{PROTOCOL}#/$defs/CliRunInput/additionalProperties"),
    }


@pytest.mark.parametrize("case", PROTOCOL_REFUSED.values(), ids=PROTOCOL_REFUSED.keys())
def test_the_protocol_schema_refuses(case: ProtocolRefused) -> None:
    found = violations(case.schema_id, case.instance)
    assert {(violation.pointer, violation.schema_path) for violation in found} == {
        (case.pointer, case.schema_path)
    }


@pytest.mark.parametrize("case", PROTOCOL_REFUSED.values(), ids=PROTOCOL_REFUSED.keys())
def test_the_protocol_model_refuses(case: ProtocolRefused) -> None:
    model = InitializeResult if case.schema_id == INITIALIZE_RESULT else CliRunParams
    with pytest.raises(ValidationError):
        model.model_validate(case.instance)


def test_the_protocol_schema_refuses_a_null_code_digest() -> None:
    found = violations(INITIALIZE_RESULT, NULL_CODE_DIGEST)
    assert {(violation.pointer, violation.schema_path) for violation in found} == {
        ("/provider/codeDigest", f"{PROTOCOL}#/$defs/Sha256/type"),
        ("/provider/codeDigest", f"{PROTOCOL}#/$defs/Sha256/not"),
    }


def test_the_initialize_result_model_admits_a_null_code_digest() -> None:
    """Why the boundary runs the published schema: the generated model doesn't refuse a null codeDigest."""
    InitializeResult.model_validate(NULL_CODE_DIGEST)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_protocol_validators_agree_with_the_schema(tmp_path: Path) -> None:
    cases = [
        *((schema_id, instance, True) for schema_id, instance in PROTOCOL_ACCEPTED.values()),
        *((case.schema_id, case.instance, False) for case in PROTOCOL_REFUSED.values()),
        (INITIALIZE_RESULT, NULL_CODE_DIGEST, False),
    ]
    calls = [[schema_id.rsplit("/", 1)[-1], instance] for schema_id, instance, _ in cases]
    runner = tmp_path / "run.mjs"
    runner.write_text(
        f"const validators = await import({json.dumps((VALIDATORS / 'provider/protocol.validate.js').as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(calls)}.map(([name, instance]) =>"
        f" validators[`validate${{name}}`](instance))));\n"
    )
    output = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True).stdout
    assert json.loads(output) == [expected for _, _, expected in cases]


# --- provider/manifest 1.2.0 ---------------------------------------------------------------------------------

PROVIDER_MANIFEST = f"{CONTRACTS}provider/manifest.schema.json"
ENVIRONMENT = f"{PROVIDER_MANIFEST}#/properties/environment/oneOf"
PINNED_FILE = f"{PROVIDER_MANIFEST}#/$defs/PinnedFile"
PINNED_FILE_NAME = f"{PROVIDER_MANIFEST}#/$defs/PinnedFileName"
FILE_SHA256 = "3770188f2b2afb697c0c5238caca76ea9483d244170012cf614925b476f22a7d"


def _manifest_schema() -> dict[str, Any]:
    return json.loads((PACKAGE / "schemas/provider/manifest.schema.json").read_text())


def _manifest_example(name: str) -> dict[str, Any]:
    (example,) = (example for example in _manifest_schema()["examples"] if example["name"] == name)
    return copy.deepcopy(example)


def _calculix(**environment: Any) -> dict[str, Any]:
    manifest = _manifest_example("solver-calculix")
    manifest["environment"].update(environment)
    return manifest


def _without_lock() -> dict[str, Any]:
    manifest = _calculix()
    del manifest["environment"]["lock"]
    return manifest


def _pinned_file(**fields: Any) -> dict[str, Any]:
    manifest = _calculix()
    manifest["environment"]["files"][0].update(fields)
    return manifest


def _with_admin_access(access: str) -> dict[str, Any]:
    manifest = _calculix()
    manifest["cli"][1]["access"] = access
    return manifest


def _freecad_with_files(files: list[dict[str, Any]]) -> dict[str, Any]:
    manifest = _manifest_example("cad-app-freecad")
    manifest["environment"]["files"] = files
    return manifest


def test_the_manifest_contract_is_at_1_2_1_with_its_shapes_by_reference() -> None:
    published = _manifest_schema()
    assert published["x-version"] == "1.2.1"
    assert published["$defs"]["HttpsUrl"] == {"$ref": "../common/url.schema.json#/$defs/https_url"}
    uv = published["properties"]["environment"]["oneOf"][0]["properties"]
    assert uv["lock"]["$ref"] == "#/$defs/EnvironmentLock"
    assert uv["files"]["items"] == {"$ref": "#/$defs/PinnedFile"}
    assert published["properties"]["name"] == {"$ref": "#/$defs/ProviderName"}
    cli = published["properties"]["cli"]["items"]["properties"]
    assert cli["name"] == {"$ref": "protocol.schema.json#/$defs/CliCommandName"}
    assert (cli["access"]["enum"], cli["access"]["default"]) == (["read", "admin"], "read")


def test_the_calculix_example_has_a_lock_two_pinned_files_and_an_admin_entry() -> None:
    example = _manifest_example("solver-calculix")
    assert example["environment"]["kind"] == "uv"
    assert set(example["environment"]["lock"]) == {"path", "sha256"}
    assert len(example["environment"]["files"]) == 2
    assert [entry["access"] for entry in example["cli"]] == ["read", "admin"]


def test_a_cli_entry_without_access_is_read() -> None:
    # The 1.1.0 kernel example's probe entry gives no access.
    kernel = _manifest_example("kernel-build123d")
    assert "access" not in kernel["cli"][0]
    cli = ProviderManifest.model_validate(kernel).cli
    assert cli is not None
    assert cli[0].access.value == "read"


MANIFEST_ACCEPTED = {
    "freecad-with-a-pinned-file": _freecad_with_files(
        [{"name": "FCGear.zip", "url": "https://example.org/fcgear/FCGear.zip", "sha256": FILE_SHA256}]
    ),
    "uv-with-files-and-no-lock": _without_lock(),
    "pinned-file-name-of-128-characters": _pinned_file(name="a" * 128),
    "pinned-file-name-with-a-digit-dots-dashes-and-underscores": _pinned_file(name="2.21_ccx-src.tar.bz2"),
}


@pytest.mark.parametrize("instance", MANIFEST_ACCEPTED.values(), ids=MANIFEST_ACCEPTED.keys())
def test_the_manifest_schema_and_wrapper_accept(instance: dict[str, Any]) -> None:
    assert violations(PROVIDER_MANIFEST, instance) == []
    ProviderManifest.model_validate(instance)


MANIFEST_REFUSED = {
    "pinned-file-url-over-http": (
        _pinned_file(url="http://www.dhondt.de/ccx_2.21.src.tar.bz2"),
        "/environment/files/0/url",
        f"{CONTRACTS}common/url.schema.json#/$defs/https_url/pattern",
    ),
    "pinned-file-sha256-of-8-hex": (
        _pinned_file(sha256="3770188f"),
        "/environment/files/0/sha256",
        SHA256_PATTERN,
    ),
    "pinned-file-sha256-in-uppercase": (
        _pinned_file(sha256=FILE_SHA256.upper()),
        "/environment/files/0/sha256",
        SHA256_PATTERN,
    ),
    "pinned-file-name-with-a-slash": (
        _pinned_file(name="bin/ccx"),
        "/environment/files/0/name",
        f"{PINNED_FILE_NAME}/pattern",
    ),
    "pinned-file-name-of-two-dots": (
        _pinned_file(name=".."),
        "/environment/files/0/name",
        f"{PINNED_FILE_NAME}/pattern",
    ),
    "pinned-file-name-with-a-leading-dot": (
        _pinned_file(name=".ccx"),
        "/environment/files/0/name",
        f"{PINNED_FILE_NAME}/pattern",
    ),
    "pinned-file-name-of-129-characters": (
        _pinned_file(name="a" * 129),
        "/environment/files/0/name",
        f"{PINNED_FILE_NAME}/pattern",
    ),
    "pinned-file-name-with-a-final-newline": (
        _pinned_file(name="ccx\n"),
        "/environment/files/0/name",
        f"{PINNED_FILE_NAME}/pattern",
    ),
    "pinned-file-without-sha256": (
        _calculix(files=[{"name": "ccx", "url": "https://www.dhondt.de/ccx"}]),
        "/environment/files/0",
        f"{PINNED_FILE}/required",
    ),
    "pinned-file-with-a-size-field": (
        _pinned_file(size=4096),
        "/environment/files/0",
        f"{PINNED_FILE}/additionalProperties",
    ),
    "empty-uv-files-list": (
        _calculix(files=[]),
        "/environment/files",
        f"{ENVIRONMENT}/0/properties/files/minItems",
    ),
    "empty-freecad-files-list": (
        _freecad_with_files([]),
        "/environment/files",
        f"{ENVIRONMENT}/1/properties/files/minItems",
    ),
    # A valid system environment but for files, so only the files rule refuses it.
    "files-on-a-system-environment": (
        {**_calculix(), "environment": {"kind": "system", "files": _calculix()["environment"]["files"]}},
        "/environment",
        f"{ENVIRONMENT}/2/additionalProperties",
    ),
    "uv-lock-path-above-the-package": (
        _calculix(lock={"path": "../requirements.txt", "sha256": FILE_SHA256}),
        "/environment/lock/path",
        f"{CONTRACTS}common/finding.schema.json#/$defs/ProjectPath/not",
    ),
    "cli-access-of-write": (
        _with_admin_access("write"),
        "/cli/1/access",
        f"{PROVIDER_MANIFEST}#/properties/cli/items/properties/access/enum",
    ),
    "provider-name-in-uppercase": (
        {**_calculix(), "name": "Solver-CalculiX"},
        "/name",
        f"{PROVIDER_MANIFEST}#/$defs/ProviderName/pattern",
    ),
}


@pytest.mark.parametrize(
    ("instance", "pointer", "schema_path"), MANIFEST_REFUSED.values(), ids=MANIFEST_REFUSED.keys()
)
def test_the_manifest_schema_and_wrapper_refuse(
    instance: dict[str, Any], pointer: str, schema_path: str
) -> None:
    assert [(found.pointer, found.schema_path) for found in violations(PROVIDER_MANIFEST, instance)] == [
        (pointer, schema_path)
    ]
    with pytest.raises(ContractRefusal, match="manifest.schema.json"):
        ProviderManifest.model_validate(instance)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_manifest_validator_agrees_with_the_schema(tmp_path: Path) -> None:
    accepted = [*_manifest_schema()["examples"], *MANIFEST_ACCEPTED.values()]
    instances = [*accepted, *(instance for instance, _, _ in MANIFEST_REFUSED.values())]
    runner = tmp_path / "run.mjs"
    runner.write_text(
        f"const {{ validate }} = await import({json.dumps((VALIDATORS / 'provider/manifest.validate.js').as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    output = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True).stdout
    assert json.loads(output) == [True] * len(accepted) + [False] * len(MANIFEST_REFUSED)


def _with_cli_name(name: str) -> dict[str, Any]:
    manifest = _calculix()
    manifest["cli"][0]["name"] = name
    return manifest


class NameParity(NamedTuple):
    """A name with a final newline, refused alike by the whole manifest, its name's definition and Ajv."""

    manifest: dict[str, Any]
    pointer: str
    definition: str  # the $defs entry, in the contract file named by ``contract``
    contract: str
    value: str


NAME_PARITY = {
    "provider-name": NameParity(
        {**_calculix(), "name": "solver-calculix\n"}, "/name", "ProviderName", "manifest", "solver-calculix\n"
    ),
    "cli-command-name": NameParity(
        _with_cli_name("probe\n"), "/cli/0/name", "CliCommandName", "protocol", "probe\n"
    ),
}


@pytest.mark.parametrize("case", NAME_PARITY.values(), ids=NAME_PARITY.keys())
def test_a_name_with_a_final_newline_is_refused_in_the_whole_manifest_as_in_its_definition(
    case: NameParity,
) -> None:
    # Past the root $ref the document's $schema used to select jsonschema's stock validator and Python's re.
    definition = f"{CONTRACTS}provider/{case.contract}.schema.json#/$defs/{case.definition}"
    assert [(found.pointer, found.schema_path) for found in violations(PROVIDER_MANIFEST, case.manifest)] == [
        (case.pointer, f"{definition}/pattern")
    ]
    assert [(found.pointer, found.schema_path) for found in violations(definition, case.value)] == [
        ("", f"{definition}/pattern")
    ]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validators_refuse_a_name_with_a_final_newline(tmp_path: Path) -> None:
    calls = [
        *(["manifest", "validate", case.manifest] for case in NAME_PARITY.values()),
        *([case.contract, f"validate{case.definition}", case.value] for case in NAME_PARITY.values()),
    ]
    modules = {
        contract: (VALIDATORS / f"provider/{contract}.validate.js").as_uri()
        for contract in ("manifest", "protocol")
    }
    runner = tmp_path / "run.mjs"
    runner.write_text(
        f"const modules = {json.dumps(modules)};\n"
        "for (const [contract, uri] of Object.entries(modules)) modules[contract] = await import(uri);\n"
        f"console.log(JSON.stringify({json.dumps(calls)}.map(([contract, name, instance]) =>"
        " modules[contract][name](instance))));\n"
    )
    output = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True).stdout
    assert json.loads(output) == [False] * len(calls)


# --- provider/cli 0.1.0 --------------------------------------------------------------------------------------

CLI = f"{CONTRACTS}provider/cli.schema.json"
CLI_INPUTS = {
    "arguments": CLI,
    "read": f"{CLI}#/$defs/ProviderCliReadInput",
    "admin": f"{CLI}#/$defs/ProviderCliAdminInput",
}
CLI_MODELS = {
    "arguments": BenchhandProviderCliArgumentsProvisional,
    "read": ProviderCliReadInput,
    "admin": ProviderCliAdminInput,
}


def _cli_schema() -> dict[str, Any]:
    return json.loads((PACKAGE / "schemas/provider/cli.schema.json").read_text())


def _cli_examples() -> list[tuple[str, dict[str, Any]]]:
    schema = _cli_schema()
    nodes = {"arguments": schema} | {
        access: schema["$defs"][CLI_INPUTS[access].rsplit("/", 1)[1]] for access in ("read", "admin")
    }
    return [(input_, example) for input_, node in nodes.items() for example in node["examples"]]


def test_the_cli_contract_is_provisional_at_0_1_1() -> None:
    schema = _cli_schema()

    assert (schema["x-version"], schema["x-status"]) == ("0.1.1", "provisional")


def test_the_cli_examples_validate_in_their_input() -> None:
    examples = _cli_examples()

    assert {input_ for input_, _ in examples} == set(CLI_INPUTS)
    assert [violations(CLI_INPUTS[input_], example) for input_, example in examples] == [[]] * len(examples)


@pytest.mark.parametrize("input_", CLI_INPUTS)
def test_a_cli_input_of_provider_command_and_args_validates(input_: str) -> None:
    instance = {"provider": "solver-calculix", "command": "probe", "args": ["--verbose", "part.step"]}

    assert violations(CLI_INPUTS[input_], instance) == []
    assert CLI_MODELS[input_].model_validate(instance).args == ["--verbose", "part.step"]


@pytest.mark.parametrize("input_", CLI_INPUTS)
@pytest.mark.parametrize("host_owned", ["outDir", "projectRoot"])
def test_a_cli_input_that_names_a_host_owned_path_is_refused(input_: str, host_owned: str) -> None:
    # FR-053, lead decision 010-Q1: the host chooses the cli/run request's projectRoot and outDir.
    instance = {"provider": "solver-calculix", "command": "probe", host_owned: "/work/lamp"}
    rule = CLI_INPUTS[input_] if "#" in CLI_INPUTS[input_] else f"{CLI}#"

    assert [(found.pointer, found.schema_path) for found in violations(CLI_INPUTS[input_], instance)] == [
        ("", f"{rule}/additionalProperties")
    ]
    with pytest.raises(ValidationError):
        CLI_MODELS[input_].model_validate(instance)


@pytest.mark.parametrize("input_", CLI_INPUTS)
def test_a_cli_input_whose_provider_has_an_uppercase_letter_is_refused(input_: str) -> None:
    instance = {"provider": "Solver-calculix", "command": "probe"}

    assert [(found.pointer, found.schema_path) for found in violations(CLI_INPUTS[input_], instance)] == [
        ("/provider", f"{PROVIDER_MANIFEST}#/$defs/ProviderName/pattern")
    ]
    with pytest.raises(ValidationError):
        CLI_MODELS[input_].model_validate(instance)


@pytest.mark.parametrize("input_", CLI_INPUTS)
def test_a_cli_input_without_args_runs_the_entry_with_no_words(input_: str) -> None:
    instance = {"provider": "solver-calculix", "command": "probe"}
    schema = _cli_schema()
    node = schema if input_ == "arguments" else schema["$defs"][CLI_INPUTS[input_].rsplit("/", 1)[1]]

    assert violations(CLI_INPUTS[input_], instance) == []
    assert node["properties"]["args"]["default"] == []
    assert CLI_MODELS[input_].model_validate(instance).args == []


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_cli_validators_agree_with_the_schema(tmp_path: Path) -> None:
    accepted = {"provider": "solver-calculix", "command": "probe"}
    refused = [
        {**accepted, "outDir": "/work/lamp/out"},
        {**accepted, "projectRoot": "/work/lamp"},
        {**accepted, "provider": "Solver-calculix"},
    ]
    names = ["validate", "validateProviderCliReadInput", "validateProviderCliAdminInput"]
    calls = [[name, instance] for name in names for instance in [accepted, *refused]]
    runner = tmp_path / "run.mjs"
    runner.write_text(
        f"const cli = await import({json.dumps((VALIDATORS / 'provider/cli.validate.js').as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(calls)}.map(([name, instance]) => cli[name](instance))));\n"
    )
    output = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True).stdout
    assert json.loads(output) == [True, False, False, False] * len(names)


def test_provider_cli_is_offered_everywhere_and_cli_admin_on_the_cli_only() -> None:
    # Spec 011 FR-007 and spec 010 FR-053: an admin entry has no MCP tool. No flag gates either descriptor.
    flags = defined_flags(FLAGS_FILE)
    registry = ToolRegistry.load(shipped_bodies(), defined_flags=flags, enabled_flags=())

    assert {"provider.cli", "provider.cli_admin"} <= set(registry.view(Surface.cli))
    assert "provider.cli" in registry.view(Surface.mcp)
    assert "provider.cli" in registry.view(Surface.debug)
    assert "provider.cli_admin" not in registry.view(Surface.mcp)
    assert "provider.cli_admin" not in registry.view(Surface.debug)
