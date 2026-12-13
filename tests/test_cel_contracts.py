# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cel/scope, cel/profile, cel/bundle and cel/settings contracts (spec 002, plan Contracts 1 to 4; FR-011 to
FR-013, FR-043, FR-052), and the digest and rule-list path they share with provider/protocol and flow/rules. Each case
runs through the published schema in Python and the generated Ajv validator."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any, NamedTuple

import benchhand_contracts
import pytest
import yaml
from benchhand_contracts import violations
from benchhand_contracts.models.cel.bundle_schema import (
    BenchhandCelRulesBundleProvisional,
    CompiledRuleList,
    RuleListCompile,
)
from benchhand_contracts.models.cel.profile_schema import BenchhandCelEnvironmentProfileManifestProvisional
from benchhand_contracts.models.cel.scope_schema import BenchhandCelRuleScopeFileProvisional
from benchhand_contracts.models.cel.settings_schema import BenchhandCelSettingsProvisional
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ValidationError

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
CEL = f"{CONTRACTS}cel/"
PACKAGE = Path(benchhand_contracts.__file__).parent
EXAMPLES = PACKAGE / "examples/cel"
VALIDATORS = Path(__file__).resolve().parents[1] / "ui/shared/contracts"
DIGEST = "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a"
ROOT_MODELS: dict[str, type[BaseModel]] = {
    f"{CEL}scope.schema.json": BenchhandCelRuleScopeFileProvisional,
    f"{CEL}profile.schema.json": BenchhandCelEnvironmentProfileManifestProvisional,
    f"{CEL}bundle.schema.json": BenchhandCelRulesBundleProvisional,
    f"{CEL}bundle.schema.json#/$defs/RuleListCompile": RuleListCompile,
    f"{CEL}settings.schema.json": BenchhandCelSettingsProvisional,
}
COMPILE_REASONS = [
    "missing",
    "untrusted",
    "malformed",
    "wrong_list",
    "profile_changed",
    "checker_changed",
    "source_changed",
    "payload_mismatch",
    "requested",
]


def _cases() -> list[dict[str, Any]]:
    return [
        case
        for path in sorted(EXAMPLES.glob("*.examples.json"))
        for case in json.loads(path.read_text())["cases"]
    ]


def _example(schema_id: str, index: int = 0) -> dict[str, Any]:
    case = next(case for case in _cases() if case["schema_id"] == schema_id)
    return copy.deepcopy(case["valid"][index])


def _scope_file() -> dict[str, Any]:
    return _example(f"{CEL}scope.schema.json")


def _profile() -> dict[str, Any]:
    return _example(f"{CEL}profile.schema.json")


def _bundle(index: int = 0) -> dict[str, Any]:
    return _example(f"{CEL}bundle.schema.json", index)


def _compile() -> dict[str, Any]:
    return _example(f"{CEL}bundle.schema.json#/$defs/RuleListCompile")


class Case(NamedTuple):
    """One instance of one schema, or of one of its $defs when ``definition`` is set, and whether it is valid. A
    ``stem`` without a slash names a cel schema."""

    stem: str
    definition: str
    instance: Any
    valid: bool
    pointer: str | None = None  # where a refused instance fails; "" is the instance itself

    @property
    def path(self) -> str:
        return self.stem if "/" in self.stem else f"cel/{self.stem}"

    @property
    def schema_id(self) -> str:
        suffix = f"#/$defs/{self.definition}" if self.definition else ""
        return f"{CONTRACTS}{self.path}.schema.json{suffix}"


def _without(instance: dict[str, Any], *path: str) -> dict[str, Any]:
    target = instance
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return instance


def _with(instance: dict[str, Any], value: Any, *path: str | int) -> dict[str, Any]:
    target: Any = instance
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return instance


CELCHECK = {"engine": "benchhand-celcheck", "version": "0.1.0", "cel_go": "v0.33.4"}
CEL_EXPR_PYTHON = {"engine": "cel-expr-python", "version": "0.1.4"}


def _variable_type(value: str) -> dict[str, Any]:
    return {"name": "part", "type": value}


ACCEPTED = {
    "settings-empty": Case("settings", "", {}, True),
    "bundle-checker-celcheck": Case("bundle", "BundleChecker", CELCHECK, True),
    **{
        f"variable-type-{value}": Case("profile", "VariableDeclaration", _variable_type(value), True)
        for value in (
            "bool",
            "int",
            "uint",
            "double",
            "string",
            "bytes",
            "duration",
            "timestamp",
            "null_type",
            "dyn",
        )
    },
    "variable-type-message": Case(
        "profile", "VariableDeclaration", _variable_type("benchhand.contracts.record.part.Part"), True
    ),
    "container-empty": Case("profile", "Container", "", True),
    "container-dotted": Case("profile", "Container", "benchhand.contracts", True),
    "digest-lowercase-hex": Case("provider/protocol", "Sha256", DIGEST, True),
    "rule-list-file-nested": Case("flow/rules", "RuleListFile", "fixture/dispatch.celpolicy", True),
    "compile-bundle-under-benchhand-rules": Case(
        "bundle",
        "RuleListCompile",
        _with(_compile(), ".benchhand/rules/a/b/dispatch.celbundle.json", "bundle"),
        True,
    ),
    "checker-celcheck-with-cel-go": Case("profile", "Checker", CELCHECK, True),
    "checker-cel-expr-python-without-cel-go": Case("profile", "Checker", CEL_EXPR_PYTHON, True),
    "compile-bundle-beside-the-list": Case(
        "bundle", "RuleListCompile", _with(_compile(), "dispatch.celbundle.json", "bundle"), True
    ),
    **{
        f"compile-reason-{reason}": Case(
            "bundle", "RuleListCompile", _with(_compile(), reason, "reason"), True
        )
        for reason in COMPILE_REASONS
    },
}

REFUSED = {
    "manifest-without-descriptor-set": Case("profile", "", _without(_profile(), "descriptor_set"), False, ""),
    "bundle-without-source-sha256": Case(
        "bundle", "", _without(_bundle(), "rule_list", "source_sha256"), False, "/rule_list"
    ),
    "manifest-extension-bindings": Case(
        "profile", "", _with(_profile(), "bindings", "extensions", 0, "name"), False, "/extensions/0/name"
    ),
    "scope-file-extension-bindings": Case(
        "scope",
        "",
        _with(_scope_file(), "bindings", "profile", "extensions", 0, "name"),
        False,
        "/profile/extensions/0/name",
    ),
    "manifest-cross-type-numeric-comparisons-true": Case(
        "profile",
        "",
        _with(_profile(), True, "options", "cross_type_numeric_comparisons"),
        False,
        "/options/cross_type_numeric_comparisons",
    ),
    "manifest-homogeneous-aggregate-literals-true": Case(
        "profile",
        "",
        _with(_profile(), True, "options", "homogeneous_aggregate_literals"),
        False,
        "/options/homogeneous_aggregate_literals",
    ),
    "manifest-version-2": Case(
        "profile", "", _with(_profile(), 2, "manifest_version"), False, "/manifest_version"
    ),
    "checker-celcheck-without-cel-go": Case(
        "profile", "Checker", _without(dict(CELCHECK), "cel_go"), False, ""
    ),
    "checker-cel-expr-python-with-cel-go": Case(
        "profile", "Checker", {**CEL_EXPR_PYTHON, "cel_go": "v0.33.4"}, False, ""
    ),
    "variable-name-reserved-word": Case(
        "scope",
        "",
        _with(_scope_file(), "in", "scopes", 0, "variables", 0, "name"),
        False,
        "/scopes/0/variables/0/name",
    ),
    "scope-file-without-scopes": Case("scope", "", _with(_scope_file(), [], "scopes"), False, "/scopes"),
    "scope-name-uppercase": Case(
        "scope", "", _with(_scope_file(), "Flow.Gate", "scopes", 1, "name"), False, "/scopes/1/name"
    ),
    "scope-slot-unknown": Case(
        "scope", "", _with(_scope_file(), "when", "scopes", 1, "slot"), False, "/scopes/1/slot"
    ),
    "scope-file-unknown-key": Case("scope", "", {**_scope_file(), "imports": []}, False, ""),
    "dispatch-list-of-list-type": Case(
        "bundle",
        "",
        _with(_bundle(1), "list(string)", "rule_list", "output_type"),
        False,
        "/rule_list/output_type",
    ),
    "rigor-list-of-string-type": Case(
        "bundle",
        "",
        _with(_with(_bundle(), "rigor", "rule_list", "kind"), "string", "rule_list", "output_type"),
        False,
        "/rule_list/output_type",
    ),
    "payload-not-base64": Case(
        "bundle", "", _with(_bundle(), "not base64!", "output", "payload"), False, "/output/payload"
    ),
    "compile-reason-unknown": Case(
        "bundle", "RuleListCompile", _with(_compile(), "stale", "reason"), False, "/reason"
    ),
    "compile-bundle-outside-root": Case(
        "bundle",
        "RuleListCompile",
        _with(_compile(), "../dispatch.celbundle.json", "bundle"),
        False,
        "/bundle",
    ),
    "settings-relative-celcheck-path": Case(
        "settings", "", {"celcheck_path": "tools/celcheck/benchhand-celcheck"}, False, "/celcheck_path"
    ),
    "settings-unknown-key": Case("settings", "", {"max_bundle_bytes": 1024}, False, ""),
    "bundle-checker-cel-expr-python": Case(
        "bundle",
        "",
        _with(_bundle(), {**CEL_EXPR_PYTHON, "cel_go": "v0.33.4"}, "checker"),
        False,
        "/checker/engine",
    ),
    "bundle-checker-without-cel-go": Case(
        "bundle", "", _without(_bundle(), "checker", "cel_go"), False, "/checker"
    ),
    "bundle-checker-without-version": Case(
        "bundle", "", _without(_bundle(), "checker", "version"), False, "/checker"
    ),
    **{
        f"variable-type-{name}": Case("profile", "VariableDeclaration", _variable_type(value), False, "/type")
        for name, value in {
            "bare-message-name": "Part",
            "unknown-primitive": "integer",
            "list": "list(string)",
            "trailing-dot": "benchhand.Part.",
            "trailing-newline": "int\n",
            "message-trailing-newline": "benchhand.Part\n",
        }.items()
    },
    "container-leading-digit": Case("profile", "Container", "1benchhand", False, ""),
    "container-empty-segment": Case("profile", "Container", "benchhand..contracts", False, ""),
    "container-trailing-newline": Case("profile", "Container", "benchhand\n", False, ""),
    "digest-uppercase": Case("provider/protocol", "Sha256", DIGEST.upper(), False, ""),
    "digest-short": Case("provider/protocol", "Sha256", DIGEST[:-1], False, ""),
    "digest-trailing-newline": Case("provider/protocol", "Sha256", DIGEST + "\n", False, ""),
    "bundle-digest-trailing-newline": Case(
        "bundle", "", _with(_bundle(), DIGEST + "\n", "profile_sha256"), False, "/profile_sha256"
    ),
    "rule-list-file-trailing-newline": Case("flow/rules", "RuleListFile", "dispatch.celpolicy\n", False, ""),
    "compile-file-trailing-newline": Case(
        "bundle", "RuleListCompile", _with(_compile(), "dispatch.celpolicy\n", "file"), False, "/file"
    ),
    "compile-bundle-absolute": Case(
        "bundle",
        "RuleListCompile",
        _with(_compile(), "/tmp/dispatch.celbundle.json", "bundle"),
        False,
        "/bundle",
    ),
    "compile-bundle-mac-file": Case(
        "bundle", "RuleListCompile", _with(_compile(), "dispatch.celbundle.mac", "bundle"), False, "/bundle"
    ),
    "compile-bundle-uppercase": Case(
        "bundle", "RuleListCompile", _with(_compile(), "Dispatch.celbundle.json", "bundle"), False, "/bundle"
    ),
    "compile-bundle-trailing-newline": Case(
        "bundle",
        "RuleListCompile",
        _with(_compile(), "dispatch.celbundle.json\n", "bundle"),
        False,
        "/bundle",
    ),
}


def test_every_cel_example_is_valid_in_the_schema_and_the_model() -> None:
    cases = _cases()
    assert {case["schema_id"] for case in cases} == set(ROOT_MODELS)
    for case in cases:
        for instance in case["valid"]:
            assert violations(case["schema_id"], instance) == []
            ROOT_MODELS[case["schema_id"]].model_validate(instance)


@pytest.mark.parametrize("case", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_the_schema_accepts(case: Case) -> None:
    assert violations(case.schema_id, case.instance) == []


@pytest.mark.parametrize("case", REFUSED.values(), ids=REFUSED.keys())
def test_the_schema_refuses(case: Case) -> None:
    assert {violation.pointer for violation in violations(case.schema_id, case.instance)} == {case.pointer}


def test_an_empty_cel_settings_object_holds_no_compile_tool() -> None:
    settings = BenchhandCelSettingsProvisional.model_validate({})
    assert settings.model_dump(exclude_none=True) == {}
    assert settings.celcheck_path is None


@pytest.mark.parametrize(
    "instance",
    [{"celcheck_path": "relative/celcheck"}, {"max_source_bytes": 1024}],
    ids=["relative-celcheck-path", "retired-limit-key"],
)
def test_the_settings_model_refuses(instance: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match=next(iter(instance))):
        BenchhandCelSettingsProvisional.model_validate(instance)


def test_the_profile_model_refuses_a_manifest_without_its_descriptor_set() -> None:
    with pytest.raises(ValidationError, match="descriptor_set"):
        BenchhandCelEnvironmentProfileManifestProvisional.model_validate(
            _without(_profile(), "descriptor_set")
        )


def test_the_bundle_model_refuses_a_checker_that_isnt_the_compile_tool() -> None:
    with pytest.raises(ValidationError, match="checker"):
        BenchhandCelRulesBundleProvisional.model_validate(_with(_bundle(), CEL_EXPR_PYTHON, "checker"))


@pytest.mark.parametrize(
    "value", ["Part", "integer", "int\n"], ids=["bare-message-name", "unknown-primitive", "newline"]
)
def test_the_profile_model_refuses_a_variable_type(value: str) -> None:
    manifest = _with(_profile(), value, "variables", 0, "type")
    with pytest.raises(ValidationError, match="type"):
        BenchhandCelEnvironmentProfileManifestProvisional.model_validate(manifest)


# Python's re.search, which the stock jsonschema library uses for `pattern`, lets `$` match before a final newline.
# The schema's `not` refuses the control character, so a stock validator refuses it too.
@pytest.mark.parametrize(
    ("schema", "definition", "value"),
    [
        ("provider/protocol", "Sha256", DIGEST),
        ("flow/rules", "RuleListFile", "dispatch.celpolicy"),
        ("cel/profile", "ScopeName", "flow.gate"),
    ],
)
def test_the_stock_jsonschema_library_refuses_a_final_newline(
    schema: str, definition: str, value: str
) -> None:
    published = json.loads((PACKAGE / f"schemas/{schema}.schema.json").read_text())
    validator = Draft202012Validator(published["$defs"][definition])
    assert validator.is_valid(value)
    assert not validator.is_valid(value + "\n")


def test_the_generated_models_refuse_a_digest_or_list_path_with_a_final_newline() -> None:
    with pytest.raises(ValidationError, match="profile_sha256"):
        BenchhandCelRulesBundleProvisional.model_validate(_with(_bundle(), DIGEST + "\n", "profile_sha256"))
    rule_list = _bundle()["rule_list"]
    CompiledRuleList.model_validate(rule_list)
    with pytest.raises(ValidationError, match="file"):
        CompiledRuleList.model_validate({**rule_list, "file": rule_list["file"] + "\n"})


def test_the_bundle_model_refuses_a_rule_list_without_its_source_hash() -> None:
    with pytest.raises(ValidationError, match="source_sha256"):
        BenchhandCelRulesBundleProvisional.model_validate(_without(_bundle(), "rule_list", "source_sha256"))


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validators_agree_with_the_schema(tmp_path: Path) -> None:
    cases = [*ACCEPTED.values(), *REFUSED.values()]
    calls = [
        [(VALIDATORS / f"{case.path}.validate.js").as_uri(), case.definition, case.instance] for case in cases
    ]
    runner = tmp_path / "run.mjs"
    runner.write_text(
        f"const calls = {json.dumps(calls)};\n"
        "const results = [];\n"
        "for (const [module, definition, instance] of calls) {\n"
        "  results.push((await import(module))['validate' + definition](instance));\n"
        "}\n"
        "console.log(JSON.stringify(results));\n"
    )
    output = subprocess.run(["node", str(runner)], capture_output=True, text=True, check=True).stdout
    assert json.loads(output) == [case.valid for case in cases]


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_the_scope_files_checkers_of_record_equal_the_tool_and_engine_pins() -> None:
    """Research R3: the scope file's checkers of record are the compile tool's version constant, the cel-go
    version in its go.mod, and the cel-expr-python pin of benchhand-core, so a version bump that forgets the scope
    file fails here."""
    scopes = yaml.safe_load((REPO_ROOT / "contracts/cel/scopes.yaml").read_text(encoding="utf-8"))
    tool_version = re.search(
        r'^const toolVersion = "([^"]+)"$',
        (REPO_ROOT / "tools/celcheck/version.go").read_text(encoding="utf-8"),
        re.M,
    )
    cel_go = re.search(
        r"^\s*cel\.dev/cel-go (v\S+)$",
        (REPO_ROOT / "tools/celcheck/go.mod").read_text(encoding="utf-8"),
        re.M,
    )
    pyproject = tomllib.loads(
        (REPO_ROOT / "packages/benchhand-core/pyproject.toml").read_text(encoding="utf-8")
    )
    python_pins = [
        dependency.removeprefix("cel-expr-python==")
        for dependency in pyproject["project"]["dependencies"]
        if dependency.startswith("cel-expr-python==")
    ]
    assert tool_version is not None
    assert cel_go is not None
    assert len(python_pins) == 1
    assert scopes["profile"]["checkers_of_record"] == [
        {"engine": "benchhand-celcheck", "version": tool_version[1], "cel_go": cel_go[1]},
        {"engine": "cel-expr-python", "version": python_pins[0]},
    ]
