# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The Go types of the compile tool (spec 002, research R7: ``contracts_gen.go_types``), the pinned Go and
golangci-lint (research R16), and the recipes that build and lint ``tools/celcheck/``."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from buf_support import needs_buf
from contracts_gen.emit import TSP
from contracts_gen.generate import drift
from contracts_gen.go_types import (
    GO_COMMAND,
    GO_CONTRACTS,
    GO_VERSION,
    GoTypesError,
    check_go_version,
    format_go,
    go_file_name,
    pinned_gofmt,
    render_go_types,
)
from contracts_gen.sources import (
    CONTRACTS_DIR,
    GO_OUT,
    OUTPUT_DIRS,
    REPO_ROOT,
    SCHEMAS_OUT,
    Contract,
    load_contracts,
)

IN_CI = os.environ.get("CI") == "true"
JUST = shutil.which("just")
GOLANGCI_LINT = shutil.which("golangci-lint")
GOLANGCI_LINT_VERSION = "2.16.0"
CELCHECK = REPO_ROOT / "tools" / "celcheck"

needs_go = pytest.mark.skipif(
    shutil.which(GO_COMMAND) is None and not IN_CI,
    reason=f"go is not on PATH: run `mise install` to get go {GO_VERSION}, as mise.toml pins it",
)
"""Skip a test that runs Go locally when Go is missing; in CI it runs, and fails without it."""
needs_tsp = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / CONTRACTS_DIR / TSP).is_file(),
    reason="needs Node.js and the TypeSpec compiler (pnpm --dir contracts install)",
)
needs_just = pytest.mark.skipif(JUST is None, reason="needs just")
needs_golangci_lint = pytest.mark.skipif(
    GOLANGCI_LINT is None and not IN_CI, reason="golangci-lint is not on PATH: run `mise install`"
)


def _mise(name: str) -> tuple[str, list[dict[str, Any]]]:
    pinned = tomllib.loads((REPO_ROOT / "mise.toml").read_text(encoding="utf-8"))["tools"][name]
    locked = tomllib.loads((REPO_ROOT / "mise.lock").read_text(encoding="utf-8"))["tools"][name]
    return pinned, locked


def _assert_checksummed(locked: list[dict[str, Any]], version: str) -> None:
    assert [entry["version"] for entry in locked] == [version]
    platforms = {key: value for key, value in locked[0].items() if key.startswith("platforms.")}
    assert sorted(platforms) == [
        "platforms.linux-arm64",
        "platforms.linux-arm64-musl",
        "platforms.linux-x64",
        "platforms.linux-x64-musl",
        "platforms.macos-arm64",
        "platforms.macos-x64",
        "platforms.windows-x64",
    ]
    assert all(value["checksum"].startswith("sha256:") for value in platforms.values())


# === the pinned tools ========================================================================================


def test_go_pin_in_mise_is_the_generator_version_and_is_checksummed() -> None:
    pinned, locked = _mise("go")
    assert pinned == GO_VERSION == "1.27.5"
    _assert_checksummed(locked, GO_VERSION)


def test_golangci_lint_pin_in_mise_is_exact_and_checksummed() -> None:
    pinned, locked = _mise("golangci-lint")
    assert pinned == GOLANGCI_LINT_VERSION
    _assert_checksummed(locked, GOLANGCI_LINT_VERSION)


@pytest.mark.parametrize("found", ["go1.27.4", "go1.27.6", "go1.27.5-rc1", "devel go1.28", "1.27.5", ""])
def test_a_go_other_than_the_pinned_version_is_refused(found: str) -> None:
    with pytest.raises(GoTypesError, match="pinned to go1.27.5"):
        check_go_version(found)


def test_the_pinned_go_version_is_accepted() -> None:
    check_go_version("go1.27.5\n")


@needs_go
def test_go_on_path_is_the_pinned_version_with_its_gofmt() -> None:
    assert pinned_gofmt().name == "gofmt"


@needs_golangci_lint
def test_golangci_lint_on_path_is_the_pinned_version() -> None:
    assert GOLANGCI_LINT is not None
    result = subprocess.run(
        [GOLANGCI_LINT, "--version"], capture_output=True, text=True, check=True, timeout=60
    )
    assert result.stdout.startswith(f"golangci-lint has version {GOLANGCI_LINT_VERSION} ")


# === the generated Go types ==================================================================================

BASE = "https://benchhand.github.io/benchhand/contracts/"
ROOTS = {"x/widget.schema.json": "Widget"}


def _widget(schema: dict[str, Any], defs: dict[str, Any] | None = None) -> list[Contract]:
    root = {"$id": f"{BASE}x/widget.schema.json", **schema}
    if defs is not None:
        root["$defs"] = defs
    return [Contract("x/widget.schema.json", root)]


def _sealed(properties: dict[str, Any], **keywords: Any) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "properties": properties, **keywords}


WIDGET = _widget(
    _sealed(
        {
            "id": {"description": "The widget's id", "$ref": "#/$defs/Id"},
            "kind": {"enum": ["round", "list(string)"]},
            "count": {"type": "integer", "minimum": 0},
            "ratio": {"type": "number"},
            "ready": {"const": True},
            "payload": {"$ref": "#/$defs/Bytes"},
            "tags": {"type": "array", "items": {"type": "string", "pattern": "^[a-z]+$"}},
            "label": {"anyOf": [{"$ref": "#/$defs/Id"}, {"enum": ["none"]}]},
        },
        required=["id", "kind", "tags"],
        description="A widget",
        dependentRequired={"ratio": ["count"]},
        **{"if": {"properties": {"kind": {"const": "round"}}}, "then": {"required": ["ratio"]}},
    ),
    {
        "Id": {"type": "string", "pattern": "^w[0-9]+$", "not": {"pattern": "\n"}},
        "Bytes": {"type": "string", "contentEncoding": "base64"},
    },
)
WIDGET_GO = """\
// Code generated by tools/gen (`just contracts`). DO NOT EDIT.
// Source: contracts/x/widget.tsp

package contracts

// Widget is x/widget.schema.json.
//
// A widget
type Widget struct {
	// The widget's id
	Id      Id         `json:"id"`
	Kind    WidgetKind `json:"kind"`
	Count   *int64     `json:"count,omitempty"`
	Ratio   *float64   `json:"ratio,omitempty"`
	Ready   *bool      `json:"ready,omitempty"`
	Payload *Bytes     `json:"payload,omitempty"`
	Tags    []string   `json:"tags"`
	Label   *string    `json:"label,omitempty"`
}

// Bytes is x/widget.schema.json#/$defs/Bytes.
type Bytes []byte

// Id is x/widget.schema.json#/$defs/Id.
type Id string

// WidgetKind is x/widget.schema.json#/properties/kind.
type WidgetKind string

// The values of WidgetKind.
const (
	WidgetKindRound      WidgetKind = "round"
	WidgetKindListString WidgetKind = "list(string)"
)
"""


@needs_go
def test_go_types_of_a_contract_are_its_structs_enums_and_scalars() -> None:
    files = render_go_types(WIDGET, ROOTS)
    assert sorted(files) == ["doc.go", "schemas.go", "schemas/x/widget.schema.json", "x_widget_schema.go"]
    assert format_go(pinned_gofmt(), "x_widget_schema.go", files["x_widget_schema.go"]) == WIDGET_GO


def test_go_types_put_a_def_of_another_contract_in_that_contract_s_file() -> None:
    contracts = [
        *_widget(_sealed({"digest": {"$ref": "../y/digest.schema.json#/$defs/Sha256"}}, required=["digest"])),
        Contract(
            "y/digest.schema.json",
            {"$id": f"{BASE}y/digest.schema.json", "$defs": {"Sha256": {"type": "string"}}},
        ),
    ]
    files = render_go_types(contracts, ROOTS)
    assert sorted(files) == [
        "doc.go",
        "schemas.go",
        "schemas/x/widget.schema.json",
        "schemas/y/digest.schema.json",
        "x_widget_schema.go",
        "y_digest_schema.go",
    ]
    assert '\tDigest Sha256 `json:"digest"`\n' in files["x_widget_schema.go"]
    assert "// Source: contracts/y/digest.tsp\n" in files["y_digest_schema.go"]
    assert (
        "// Sha256 is y/digest.schema.json#/$defs/Sha256.\ntype Sha256 string\n"
        in files["y_digest_schema.go"]
    )


def test_go_schemas_hold_every_schema_a_typed_contract_refers_to() -> None:
    # flow/rules refers to common/cel and has no Go type of it; the validator can't compile flow/rules without it
    contracts = [
        *_widget(
            _sealed({"name": {"type": "string"}}),
            {"Unused": {"$ref": "../z/expr.schema.json#/$defs/Expr"}},
        ),
        Contract(
            "z/expr.schema.json",
            {
                "$id": f"{BASE}z/expr.schema.json",
                "$defs": {"Expr": {"$ref": "../w/deep.schema.json#/$defs/D"}},
            },
        ),
        Contract(
            "w/deep.schema.json", {"$id": f"{BASE}w/deep.schema.json", "$defs": {"D": {"type": "string"}}}
        ),
        Contract("v/unreferenced.schema.json", {"$id": f"{BASE}v/unreferenced.schema.json"}),
    ]
    files = render_go_types(contracts, ROOTS)
    schemas = sorted(name for name in files if name.startswith("schemas/"))
    assert schemas == [
        "schemas/w/deep.schema.json",
        "schemas/x/widget.schema.json",
        "schemas/z/expr.schema.json",
    ]


REFUSALS = {
    "open-object": (
        {"type": "object", "properties": {"a": {"type": "string"}}},
        "x/widget.schema.json: an object has a Go type only when it is sealed (additionalProperties false)",
    ),
    "property-only-in-then": (
        _sealed({"a": {"type": "string"}}, **{"if": {"required": ["a"]}, "then": {"properties": {"b": {}}}}),
        "x/widget.schema.json/then: names property 'b', which the object doesn't declare",
    ),
    "property-only-in-all-of": (
        _sealed({"a": {"type": "string"}}, allOf=[{"required": ["b"]}]),
        "x/widget.schema.json/allOf: names property 'b', which the object doesn't declare",
    ),
    "required-without-property": (
        _sealed({"a": {"type": "string"}}, required=["b"]),
        "x/widget.schema.json: required names a property the object doesn't declare",
    ),
    "pattern-properties": (
        _sealed({}, patternProperties={"^a": {"type": "string"}}),
        "x/widget.schema.json: the Go target doesn't handle patternProperties",
    ),
    "type-list": (
        _sealed({"a": {"type": ["string", "null"]}}),
        "x/widget.schema.json#/properties/a: type ['string', 'null'] has no Go type here",
    ),
    "integer-enum": (
        _sealed({"a": {"enum": [1, 2]}}),
        "x/widget.schema.json#/properties/a: only an enum of strings has a Go type",
    ),
    "any-of-string-and-integer": (
        _sealed({"a": {"anyOf": [{"type": "string"}, {"type": "integer"}]}}),
        "x/widget.schema.json#/properties/a: only an anyOf of strings has a Go type",
    ),
    "float-const": (
        _sealed({"a": {"const": 1.5}}),
        "x/widget.schema.json#/properties/a: a const of float has no Go type",
    ),
    "ref-beside-type": (
        _sealed({"a": {"$ref": "#/$defs/A", "type": "string"}}),
        "x/widget.schema.json#/properties/a: a $ref beside another shape keyword has no one Go type",
    ),
    "ref-to-a-property": (
        _sealed({"a": {"type": "string"}, "b": {"$ref": "#/properties/a"}}),
        "x/widget.schema.json#/properties/a: a $ref reaches only a $def, or the root of x/widget.schema.json",
    ),
    "base32-string": (
        _sealed({"a": {"type": "string", "contentEncoding": "base32"}}),
        "x/widget.schema.json#/properties/a: contentEncoding 'base32' has no Go type",
    ),
    "array-without-items": (
        _sealed({"a": {"type": "array"}}),
        "x/widget.schema.json#/properties/a: an array has a Go type only with one items schema",
    ),
    "two-fields-one-go-name": (
        _sealed({"a_b": {"type": "string"}, "aB": {"type": "string"}}),
        "x/widget.schema.json: properties a_b and aB share the Go field AB",
    ),
}


@pytest.mark.parametrize(("schema", "message"), REFUSALS.values(), ids=REFUSALS.keys())
def test_go_types_refuse_a_schema_a_go_type_would_misstate(schema: dict[str, Any], message: str) -> None:
    with pytest.raises(GoTypesError) as refused:
        render_go_types(_widget(schema, {"A": {"type": "string"}}), ROOTS)
    assert str(refused.value) == message


def test_go_types_refuse_two_types_with_one_go_name() -> None:
    contracts = _widget(_sealed({"a": {"$ref": "#/$defs/a_b"}, "b": {"$ref": "#/$defs/aB"}}), {})
    contracts[0].schema["$defs"] = {"a_b": {"type": "string"}, "aB": {"type": "integer"}}
    with pytest.raises(GoTypesError) as refused:
        render_go_types(contracts, ROOTS)
    assert (
        str(refused.value)
        == "x/widget.schema.json#/$defs/aB: the Go name AB is x/widget.schema.json#/$defs/a_b's already"
    )


@pytest.mark.parametrize(
    ("rel_path", "name"),
    [
        ("cel/bundle.schema.json", "cel_bundle_schema.go"),
        ("common/finding.schema.json", "common_finding_schema.go"),
        ("x/linux-test.schema.json", "x_linux_test_schema.go"),
    ],
)
def test_a_go_file_name_is_never_a_test_file_or_a_build_constraint(rel_path: str, name: str) -> None:
    assert go_file_name(rel_path) == name


def test_go_types_cover_the_four_contracts_the_tool_reads_and_writes() -> None:
    assert dict(GO_CONTRACTS) == {
        "cel/scope.schema.json": "RuleScopeFile",
        "cel/profile.schema.json": "EnvironmentProfile",
        "cel/bundle.schema.json": "RulesBundle",
        "common/finding.schema.json": "Finding",
    }
    files = render_go_types(load_contracts(REPO_ROOT / SCHEMAS_OUT))
    files["scope_slots.go"] = ""
    assert sorted(files) == [
        "cel_bundle_schema.go",
        "cel_profile_schema.go",
        "cel_scope_schema.go",
        "common_finding_schema.go",
        "common_quantity_schema.go",
        "doc.go",
        "flow_rules_schema.go",
        "provider_protocol_schema.go",
        "schemas.go",
        "schemas/cel/bundle.schema.json",
        "schemas/cel/profile.schema.json",
        "schemas/cel/scope.schema.json",
        "schemas/common/cel.schema.json",
        "schemas/common/finding.schema.json",
        "schemas/common/quantity.schema.json",
        "schemas/common/runtime.schema.json",
        "schemas/common/url.schema.json",
        "schemas/flow/rules.schema.json",
        "schemas/model/diff.schema.json",
        "schemas/provider/protocol.schema.json",
        "schemas/record/common.schema.json",
        "scope_slots.go",
    ]
    for rel_path in (name for name in files if name.startswith("schemas/")):
        published = (REPO_ROOT / SCHEMAS_OUT / rel_path.removeprefix("schemas/")).read_text(encoding="utf-8")
        assert files[rel_path] == published
    committed = sorted(
        path.relative_to(REPO_ROOT / GO_OUT).as_posix()
        for path in (REPO_ROOT / GO_OUT).rglob("*")
        if path.is_file()
    )
    assert committed == sorted(files)


@needs_tsp
@needs_buf
@needs_go
@pytest.mark.timeout(300)  # recorded 108 s in a full run
def test_go_types_drift_reports_a_hand_edited_and_a_stray_go_file(tmp_path: Path) -> None:
    """``just contracts-drift`` fails on a hand edit under ``tools/celcheck/internal/contracts/`` (the drift check
    it shares with ``contracts_gen check``), and a fresh generation is clean."""
    tree = tmp_path / "tree"
    for rel_dir in OUTPUT_DIRS:
        shutil.copytree(REPO_ROOT / rel_dir, tree / rel_dir)
    assert drift(tree) == []
    edited = tree / GO_OUT / "cel_bundle_schema.go"
    edited.write_text(edited.read_text().replace('`json:"profile_sha256"`', '`json:"profile_digest"`'))
    (tree / GO_OUT / "extra.go").write_text("package contracts\n")
    assert drift(tree) == [f"extra    {GO_OUT}/extra.go", f"changed  {GO_OUT}/cel_bundle_schema.go"]


# === the recipes =============================================================================================


def _just_dump() -> dict[str, Any]:
    assert JUST is not None
    result = subprocess.run(
        [JUST, "--dump", "--dump-format", "json"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    return json.loads(result.stdout)


@needs_just
def test_the_go_lint_and_go_tests_are_part_of_just_check() -> None:
    dump = _just_dump()
    assert [dependency["recipe"] for dependency in dump["recipes"]["lint"]["dependencies"]] == ["lint-go"]
    checks = dump["assignments"]["checks"]["value"].split()
    assert "lint" in checks
    assert "test-go" in checks


@needs_just
def test_the_extension_proofs_run_both_engines_and_are_part_of_just_check() -> None:
    dump = _just_dump()
    assert "cel-extensions" in dump["assignments"]["checks"]["value"].split()
    lines = [
        "".join(part for part in line if isinstance(part, str))
        for line in dump["recipes"]["cel-extensions"]["body"]
    ]
    assert len(lines) == 2
    assert lines[0].endswith("&& GOTOOLCHAIN=local go test -count=1 -run '^TestExtensions' .")
    assert lines[1] == "uv run pytest packages/benchhand-core/tests/cel/test_extensions.py"


@needs_just
def test_the_conformance_run_has_both_engines_and_is_part_of_just_check() -> None:
    dump = _just_dump()
    assert "cel-conformance" in dump["assignments"]["checks"]["value"].split()
    lines = [
        "".join(part for part in line if isinstance(part, str))
        for line in dump["recipes"]["cel-conformance"]["body"]
    ]
    assert len(lines) == 2
    assert lines[0].endswith("&& GOTOOLCHAIN=local go test -count=1 -run '^TestConformance' .")
    assert lines[1] == "uv run pytest packages/benchhand-core/tests/cel/test_conformance.py"


@needs_just
@needs_go
def test_just_cel_tool_builds_the_compile_tool(tmp_path: Path) -> None:
    assert JUST is not None
    binary = tmp_path / "benchhand-celcheck"
    built = subprocess.run(
        [JUST, "cel-tool", str(binary)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([binary, "version"], capture_output=True, text=True, check=False, timeout=60)
    assert (ran.returncode, ran.stderr) == (0, "")
    assert json.loads(ran.stdout) == {"engine": "benchhand-celcheck", "version": "0.1.0", "cel_go": "v0.33.4"}


PROBE = """\
// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import "fmt"

func probe(a int) int {
{branches}{extra}\treturn 0
}

var _ = probe
"""
"""A function of a chosen complexity, plus an optional extra line (a ``go vet`` finding or a ``gofmt`` change)."""

CLEAN_PRINT = '\tfmt.Println("ok")\n'
VET_PRINT = '\tfmt.Printf("%d\\n")\n'
UNFORMATTED = '\tfmt.Println( "ok" )\n'


LINT_TIMEOUT_SECONDS = 300


def run_golangci_lint(module: Path, cache: Path) -> subprocess.CompletedProcess[str]:
    """Lint ``module`` and return the run, or fail naming exit code, stdout and stderr when it did not lint.

    Exit 0 (clean) and 1 (issues) are results; anything else (3 is golangci-lint's generic failure, 4 a timeout)
    is a failed run that says why on stderr only, so the failure carries that. ``--allow-serial-runners``
    queues behind a golangci-lint another test (pytest-xdist) has running, instead of failing on its lock, and
    the cache is the test's own so no run reads a cache another is writing.
    """
    assert GOLANGCI_LINT is not None
    env = {**os.environ, "GOTOOLCHAIN": "local", "GOLANGCI_LINT_CACHE": str(cache)}
    result = subprocess.run(
        [GOLANGCI_LINT, "run", "--allow-serial-runners", f"--timeout={LINT_TIMEOUT_SECONDS}s", "./..."],
        cwd=module,
        env=env,
        capture_output=True,
        text=True,
        timeout=LINT_TIMEOUT_SECONDS * 2,
        check=False,
    )
    assert result.returncode in (0, 1), (
        f"golangci-lint failed to run: exit {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    return result


@pytest.fixture
def lint_probe(tmp_path: Path) -> Callable[[int, str], subprocess.CompletedProcess[str]]:
    """Run the lint of ``tools/celcheck/.golangci.yml`` on a copy of the module holding one probe function."""
    module = tmp_path / "celcheck"
    shutil.copytree(CELCHECK, module)

    def lint(complexity: int, extra: str) -> subprocess.CompletedProcess[str]:
        branches = "".join(f"\tif a == {n} {{\n\t\treturn {n}\n\t}}\n" for n in range(1, complexity))
        (module / "probe.go").write_text(PROBE.replace("{branches}", branches).replace("{extra}", extra))
        return run_golangci_lint(module, tmp_path / "golangci-cache")

    return lint


@needs_go
@needs_golangci_lint
def test_a_golangci_lint_that_fails_to_run_prints_its_exit_code_and_stderr(tmp_path: Path) -> None:
    module = tmp_path / "broken"
    module.mkdir()
    (module / "go.mod").write_text("module broken\n\ngo 99.0.0\n")
    (module / "main.go").write_text("package main\n\nfunc main() {}\n")
    with pytest.raises(AssertionError) as failure:
        run_golangci_lint(module, tmp_path / "golangci-cache")
    message = str(failure.value)
    assert "golangci-lint failed to run: exit 3" in message
    assert "targeted Go version (99.0.0)" in message


@needs_go
@needs_golangci_lint
def test_the_go_lint_passes_a_function_of_cyclomatic_complexity_10(
    lint_probe: Callable[[int, str], subprocess.CompletedProcess[str]],
) -> None:
    """PR-tier: runs the real golangci-lint (about 3 s), the only check of the Go lint gate, which must keep a function at the limit passing."""
    result = lint_probe(10, CLEAN_PRINT)
    assert (result.returncode, result.stdout) == (0, "0 issues.\n"), result.stderr


@needs_go
@needs_golangci_lint
def test_the_go_lint_fails_a_function_of_cyclomatic_complexity_11_naming_gocyclo(
    lint_probe: Callable[[int, str], subprocess.CompletedProcess[str]],
) -> None:
    """PR-tier: runs the real golangci-lint (about 3 s), the only check of the Go lint gate, which must keep a function over the limit failing."""
    result = lint_probe(11, CLEAN_PRINT)
    assert result.returncode == 1
    assert "cyclomatic complexity 11 of func `probe` is high (> 10) (gocyclo)" in result.stdout
    assert "(gofmt)" not in result.stdout
    assert "(govet)" not in result.stdout


@needs_go
@needs_golangci_lint
def test_the_go_lint_fails_an_unformatted_file_naming_gofmt(
    lint_probe: Callable[[int, str], subprocess.CompletedProcess[str]],
) -> None:
    """PR-tier: runs the real golangci-lint (about 3 s), the only check of the Go lint gate, which must keep an unformatted file failing."""
    result = lint_probe(2, UNFORMATTED)
    assert result.returncode == 1
    assert "File is not properly formatted (gofmt)" in result.stdout
    assert "(gocyclo)" not in result.stdout
    assert "(govet)" not in result.stdout


@needs_go
@needs_golangci_lint
def test_the_go_lint_fails_a_go_vet_finding_naming_govet(
    lint_probe: Callable[[int, str], subprocess.CompletedProcess[str]],
) -> None:
    """PR-tier: runs the real golangci-lint (about 3 s), the only check of the Go lint gate, which must keep a go vet finding failing."""
    result = lint_probe(2, VET_PRINT)
    assert result.returncode == 1
    assert "fmt.Printf format %d reads arg #1, but call has 0 args (govet)" in result.stdout
    assert "(gocyclo)" not in result.stdout
    assert "(gofmt)" not in result.stdout
