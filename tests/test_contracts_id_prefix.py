# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``$id`` prefix has one hand-written copy, ``contracts/id-prefix.tsp``, and every shipped consumer follows
it (ADR-0017, bead bhn-bimk1).

The proof is a move: a second contracts tree with another prefix is generated, its packaged outputs replace the
checkout's in a Python path and in a copy of the Go tool, and the consumers validate a known-good CEL profile
without being edited. A consumer that still spelled the old prefix could not find its schema."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from built_once_support import built_once, inputs_digest
from contracts_gen.generate import generate
from contracts_gen.go_types import GO_COMMAND
from contracts_gen.id_prefix import ecma_pattern, read_id_prefix
from contracts_gen.sources import (
    CEL_OUT,
    CONTRACTS_DIR,
    EXAMPLES_OUT,
    GO_OUT,
    INTERNAL_TOOLS_OUT,
    MODELS_OUT,
    PACKAGE_DIR,
    REPO_ROOT,
    SCHEMAS_OUT,
    TOOLS_OUT,
)

IN_CI = os.environ.get("CI") == "true"
CONTRACTS = REPO_ROOT / CONTRACTS_DIR
ALT_PREFIX = "https://schemas-example.test/contracts/"
"""A host with a hyphen, which ``re.escape`` would write ``\\-`` and Ajv's Unicode-mode patterns refuse."""
ALT_PATTERN = "https://schemas-example\\\\.test/contracts/"
"""``ALT_PREFIX`` as a TypeSpec string that holds its ECMAScript pattern."""

needs_tsp = pytest.mark.skipif(
    shutil.which("node") is None or not (CONTRACTS / "node_modules" / ".bin" / "tsp").is_file(),
    reason="needs Node.js and the TypeSpec compiler (pnpm --dir contracts install)",
)
needs_go = pytest.mark.skipif(
    shutil.which(GO_COMMAND) is None and not IN_CI,
    reason="go is not on PATH: run `mise install`, as mise.toml pins it",
)

RUNTIME_SCRIPT = textwrap.dedent(
    """
    import importlib, json, pkgutil, sys
    from importlib.resources import files
    from pathlib import Path

    site, alt, old = sys.argv[1:4]
    import benchhand_contracts
    from benchhand_contracts.schema_ids import ID_PREFIX
    assert benchhand_contracts.__file__.startswith(site), benchhand_contracts.__file__
    assert ID_PREFIX == alt, ID_PREFIX

    from benchhand_core.cel.profile import read_scope_declaration, read_scope_profile
    folder = files("benchhand_contracts") / "cel"
    scopes = sorted(p.name.removesuffix(".profile.json") for p in Path(str(folder)).glob("*.profile.json"))
    assert scopes
    for scope in scopes:
        read_scope_profile(folder, scope)
        read_scope_declaration(folder, scope)

    def literals(value, seen=()):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for each in (*value.keys(), *value.values()):
                yield from literals(each)
        elif isinstance(value, (list, tuple, set, frozenset)):
            for each in value:
                yield from literals(each)

    found = []
    for name in ("benchhand_contracts", "benchhand_core", "benchhand_provider"):
        package = importlib.import_module(name)
        for info in pkgutil.walk_packages(package.__path__, f"{name}."):
            module = importlib.import_module(info.name)
            for attribute, value in vars(module).items():
                if attribute.startswith("__"):
                    continue
                if any(old in text for text in literals(value)):
                    found.append(f"{info.name}.{attribute}")
    print(json.dumps({"scopes": len(scopes), "old_prefix": found}))
    """
)

GO_TEST = textwrap.dedent(
    """
    package profile

    import (
    \t"os"
    \t"path/filepath"
    \t"testing"
    )

    func TestLoadEveryProfileUnderTheTreesPrefix(t *testing.T) {
    \tmanifests, err := filepath.Glob(filepath.Join(os.Getenv("ALT_CEL_DIR"), "*.profile.json"))
    \tif err != nil || len(manifests) == 0 {
    \t\tt.Fatalf("no profiles: %v", err)
    \t}
    \tfor _, manifest := range manifests {
    \t\tif _, err := Load(manifest); err != nil {
    \t\t\tt.Errorf("%s: %v", filepath.Base(manifest), err)
    \t\t}
    \t}
    \tif _, _, err := ValidateSchema(BundleSchema, []byte("{}")); err != nil {
    \t\tt.Errorf("the bundle schema doesn't resolve: %v", err)
    \t}
    }
    """
)


def _contract_sources() -> list[Path]:
    """Every file of ``contracts/`` the generation reads, but the installed packages."""
    found: list[Path] = []
    for folder, directories, files in os.walk(CONTRACTS):
        directories[:] = [each for each in directories if each != "node_modules"]
        found += [Path(folder) / name for name in files]
    return found


def _generate_moved(root: Path) -> None:
    """Generate into ``root``, from a copy of ``contracts/`` that holds ``ALT_PREFIX``."""
    root.mkdir()
    contracts = root / "contracts"
    shutil.copytree(CONTRACTS, contracts, ignore=shutil.ignore_patterns("node_modules"))
    (contracts / "node_modules").symlink_to(CONTRACTS / "node_modules")
    old = read_id_prefix(CONTRACTS)
    (contracts / "id-prefix.tsp").write_text(
        f'const ID_PREFIX = "{ALT_PREFIX}";\nconst ID_PREFIX_PATTERN = "{ALT_PATTERN}";\n', encoding="utf-8"
    )
    scopes = contracts / "cel" / "scopes.yaml"
    scopes.write_text(scopes.read_text(encoding="utf-8").replace(old, ALT_PREFIX), encoding="utf-8")
    generate(root / "out", contracts)


@pytest.fixture(scope="module")
def moved(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The outputs generated from a copy of ``contracts/`` whose prefix, and whose scope file's schema ids, are
    ``ALT_PREFIX``. Generation takes the prefix from that copy and nothing else: the version metadata (``x-version``
    and ``x-history``) is the tree's own, since generation checks only that each contract's history is coherent.

    Built once per run, not once per xdist worker: the tests of this module land on different workers, and each
    worker's own generation (the TypeSpec compile, datamodel-codegen, the tool registry) took about 90 s when four
    of them shared a four-core runner, past the 120 s limit. The outputs are read-only; the tests only read them."""
    digest = inputs_digest(CONTRACTS, _contract_sources())
    return built_once(tmp_path_factory, f"moved-prefix-{digest}", _generate_moved) / "out"


@needs_tsp
def test_generation_takes_the_prefix_from_the_tree_it_compiles(moved: Path) -> None:
    ids = [
        json.loads(path.read_text(encoding="utf-8"))["$id"]
        for path in sorted((moved / SCHEMAS_OUT).rglob("*.schema.json"))
    ]
    assert ids
    assert all(schema_id.startswith(ALT_PREFIX) for schema_id in ids)
    bundles = [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted((moved / TOOLS_OUT).glob("*.json"))
    ]
    tool_ids = [bundle["$id"] for bundle in bundles if "$id" in bundle]
    assert tool_ids
    assert all(schema_id.startswith(f"{ALT_PREFIX}tools/") for schema_id in tool_ids)
    assert f'ID_PREFIX = "{ALT_PREFIX}"' in (moved / MODELS_OUT / "_id_prefix.py").read_text(encoding="utf-8")
    assert f'const SchemaBase = "{ALT_PREFIX}"' in (moved / GO_OUT / "schemas.go").read_text(encoding="utf-8")
    declaration = (moved / CEL_OUT / "flow.gate.declaration.json").read_text(encoding="utf-8")
    assert ALT_PREFIX in declaration


@needs_tsp
def test_the_patterns_that_name_the_prefix_compile_in_ecmascript_unicode_mode(moved: Path) -> None:
    """The three patterns hold the hyphenated host as ``ecma_pattern`` writes it, and Ajv's dialect compiles them."""
    pattern = ecma_pattern(ALT_PREFIX)
    held = []
    for path in sorted((moved / SCHEMAS_OUT).rglob("*.schema.json")):
        held += [text for text in _patterns(json.loads(path.read_text(encoding="utf-8"))) if pattern in text]
    assert len(held) == 3  # cel/scope, server/contracts-describe, tool/registry
    node = shutil.which("node")
    assert node is not None
    script = "for (const p of JSON.parse(process.argv[1])) new RegExp(p, 'u')"
    assert subprocess.run([node, "-e", script, json.dumps(held)], check=False).returncode == 0


def _patterns(node: object) -> list[str]:
    if isinstance(node, dict):
        own = [node["pattern"]] if isinstance(node.get("pattern"), str) else []
        return own + [text for value in node.values() for text in _patterns(value)]
    if isinstance(node, list):
        return [text for value in node for text in _patterns(value)]
    return []


@needs_tsp
def test_the_python_runtime_reads_every_profile_under_the_moved_prefix_without_an_edit(
    moved: Path, tmp_path: Path
) -> None:
    """``benchhand_core``'s CEL profile reader, and every module of the shipped packages, follow the packaged
    contracts: the schemas of the moved tree resolve, and no module holds the old prefix."""
    site = tmp_path / "site"
    shutil.copytree(
        REPO_ROOT / PACKAGE_DIR, site / "benchhand_contracts", ignore=shutil.ignore_patterns("__pycache__")
    )
    for rel in (MODELS_OUT, SCHEMAS_OUT, EXAMPLES_OUT, TOOLS_OUT, INTERNAL_TOOLS_OUT, CEL_OUT):
        target = site / "benchhand_contracts" / Path(rel).name
        shutil.rmtree(target)
        shutil.copytree(moved / rel, target)
    old = read_id_prefix(CONTRACTS)
    env = {**os.environ, "PYTHONPATH": str(site), "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(
        [sys.executable, "-c", RUNTIME_SCRIPT, str(site), ALT_PREFIX, old.removeprefix("https://")],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.splitlines()[-1])
    assert report["scopes"] > 0
    assert report["old_prefix"] == []


@needs_tsp
@needs_go
def test_the_go_tool_loads_every_profile_under_the_moved_prefix_without_an_edit(
    moved: Path, tmp_path: Path
) -> None:
    tool = tmp_path / "celcheck"
    shutil.copytree(REPO_ROOT / "tools" / "celcheck", tool, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.rmtree(tool / "internal" / "contracts")
    shutil.copytree(moved / GO_OUT, tool / "internal" / "contracts")
    (tool / "internal" / "profile" / "moved_prefix_test.go").write_text(GO_TEST, encoding="utf-8")
    go = shutil.which(GO_COMMAND)
    assert go is not None
    env = {**os.environ, "ALT_CEL_DIR": str(moved / CEL_OUT)}
    command = [
        go,
        "test",
        "./internal/profile",
        "-run",
        "TestLoadEveryProfileUnderTheTreesPrefix",
        "-count=1",
    ]
    result = subprocess.run(command, cwd=tool, capture_output=True, text=True, check=False, env=env)
    assert result.returncode == 0, result.stdout + result.stderr


def test_no_shipped_module_or_tool_spells_the_published_prefix() -> None:
    """Outside the generated models, the tests and the contracts' own sources, no Python module of a package, a
    provider or a tool names the prefix: each builds its ``$id`` from ``benchhand_contracts.schema_ids``."""
    prefix = read_id_prefix(CONTRACTS).removeprefix("https://")
    roots = [*REPO_ROOT.glob("packages/*/src"), *REPO_ROOT.glob("providers/*/src"), REPO_ROOT / "tools"]
    spelled = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            parts = path.relative_to(REPO_ROOT).parts
            generated = path.is_relative_to(REPO_ROOT / MODELS_OUT)
            if generated or {"tests", "host_tests", ".venv", "node_modules"} & set(parts):
                continue
            if prefix in path.read_text(encoding="utf-8"):
                spelled.append(path.relative_to(REPO_ROOT).as_posix())
    assert spelled == []
