# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every refusal of the check and compile tools (spec 002 CP-6 and CP-7) is a ``Common.Finding`` of the published
schema, as the built binary writes it: a finding with a pointer or a line names its file, and one that names no file
or argument names its subject. The Go tests decode into the generated struct, which can't judge those rules."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import benchhand_contracts
import pytest
import yaml
from benchhand_contracts import violations

REPO_ROOT = Path(__file__).resolve().parents[1]
CELCHECK = REPO_ROOT / "tools" / "celcheck"
CEL_DATA = Path(benchhand_contracts.__file__).parent / "cel"
FINDING = "https://benchhand.dev/contracts/common/finding.schema.json"
CEL_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "cel"
COMPILE_REFUSAL_FOLDERS = ("policy-refusals", "explanations", "toml-refusals")

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="needs go (mise install)")


@pytest.fixture(scope="module")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("celcheck-bin") / "benchhand-celcheck"
    built = subprocess.run(
        ["go", "build", "-o", str(binary), "."],
        cwd=CELCHECK,
        env={**os.environ, "GOTOOLCHAIN": "local"},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    return binary


def _scope(tmp_path: Path, edit: Callable[[str], str] = lambda text: text, descriptor: bytes = b"") -> Path:
    """The gate scope's files in ``tmp_path``, the manifest edited, and ``descriptor`` appended to the set."""
    for suffix in (".declaration.json", ".binpb"):
        data = (CEL_DATA / f"flow.gate{suffix}").read_bytes()
        (tmp_path / f"flow.gate{suffix}").write_bytes(data + (descriptor if suffix == ".binpb" else b""))
    manifest = tmp_path / "flow.gate.profile.json"
    manifest.write_text(
        edit((CEL_DATA / "flow.gate.profile.json").read_text(encoding="utf-8")), encoding="utf-8"
    )
    return manifest


def _drop_options(text: str) -> str:
    return re.sub(r'\s*"options": \{.*?\},', "", text, flags=re.S)


def _version_one_sets(text: str) -> str:
    return re.sub(r'("name": "sets",\s+"version": )0', r"\g<1>1", text)


CASES: dict[str, tuple[Callable[[Path], list[str]], str]] = {
    "descriptor-set-mismatch": (
        lambda p: ["check", "--scope", str(_scope(p, descriptor=b"\x78\x01")), "true"],
        "cel.descriptor_set.mismatch",
    ),
    "extension-unsupported": (
        lambda p: ["check", "--scope", str(_scope(p, _version_one_sets)), "true"],
        "cel.extension.unsupported",
    ),
    "options-omitted": (
        lambda p: ["check", "--scope", str(_scope(p, _drop_options)), "true"],
        "cel.profile.invalid",
    ),
    "float-in-manifest": (
        lambda p: [
            "check",
            "--scope",
            str(_scope(p, lambda t: t.replace('"manifest_version": 1', '"manifest_version": 1.5'))),
            "true",
        ],
        "cel.profile.not_canonical",
    ),
    "unknown-variable-type": (
        lambda p: [
            "check",
            "--scope",
            str(_scope(p, lambda t: t.replace("activation.GateFacts", "activation.NoFacts", 1))),
            "true",
        ],
        "cel.profile.unknown_type",
    ),
    "check-failed": (
        lambda p: ["check", "--scope", str(CEL_DATA / "flow.gate.profile.json"), "true && nothing"],
        "cel.check.failed",
    ),
    "check-output-type": (
        lambda p: ["check", "--scope", str(CEL_DATA / "flow.gate.profile.json"), "1"],
        "cel.check.output_type",
    ),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_refusal_line_is_a_finding_of_the_published_schema(
    celcheck: Path, tmp_path: Path, name: str
) -> None:
    arguments, code = CASES[name]
    ran = subprocess.run(
        [celcheck, *arguments(tmp_path)], capture_output=True, text=True, check=False, timeout=60
    )
    assert ran.returncode == 1, ran.stderr
    lines = [json.loads(line) for line in ran.stdout.splitlines()]
    assert [line["code"] for line in lines] == [code]
    for line in lines:
        assert violations(FINDING, line) == []
        assert line["subject"] == "flow.gate"


def _compile_refusals() -> list[tuple[str, str, str, int]]:
    """Each refusal case of the compile fixtures: its folder, file, kind and the line of the list's TOML that its
    first finding names. An explanations case without a code is a list that compiles."""
    refusals = []
    for folder in COMPILE_REFUSAL_FOLDERS:
        cases = yaml.safe_load((CEL_FIXTURES / folder / "cases.yaml").read_text(encoding="utf-8"))["cases"]
        refusals += [
            (folder, case["file"], case["kind"], case["line"] if "line" in case else case["at"][0]["line"])
            for case in cases
            if "code" in case
        ]
    return refusals


@pytest.mark.parametrize(("folder", "file", "kind", "line_of_toml"), _compile_refusals())
def test_every_compile_refusal_line_is_a_finding_of_the_published_schema_and_names_its_toml_line(
    celcheck: Path, folder: str, file: str, kind: str, line_of_toml: int
) -> None:
    scope = CEL_DATA / f"rule_list.{kind}.profile.json"
    rule_list = CEL_FIXTURES / folder / f"{file}.cel.toml"
    ran = subprocess.run(
        [celcheck, "compile", "--scope", str(scope), "--kind", kind, str(rule_list)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert ran.returncode == 1, ran.stderr
    lines = [json.loads(line) for line in ran.stdout.splitlines()]
    assert lines
    for line in lines:
        assert violations(FINDING, line) == []
        assert line["host_path"] == str(rule_list)
        assert line["subject"] == f"rule_list.{kind}"
    assert (
        lines[0]["line"] == line_of_toml
    )  # the line of the list's own TOML, never of the YAML the tool makes


def test_a_field_the_restricted_profile_excludes_is_refused_before_the_policy_compiler_runs(
    celcheck: Path, tmp_path: Path
) -> None:
    # The condition below names a variable the scope doesn't hold, which the policy compiler would refuse too; the
    # list's only finding is the excluded field's, at its line, so the compiler never ran.
    rule_list = tmp_path / "excluded.cel.toml"
    rule_list.write_text(
        "name = 'dispatch'\n\n[[rule.variables]]\nname = 'family'\nexpression = 'obligation.family'\n\n"
        "[[rule.match]]\ncondition = 'nothing_here == 1'\noutput = '\"x\"'\n\n[[rule.match]]\noutput = '\"y\"'\n",
        encoding="utf-8",
    )
    scope = CEL_DATA / "rule_list.dispatch.profile.json"

    ran = subprocess.run(
        [celcheck, "compile", "--scope", str(scope), "--kind", "dispatch", str(rule_list)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert ran.returncode == 1, ran.stderr
    lines = [json.loads(line) for line in ran.stdout.splitlines()]
    assert [(line["code"], line["line"]) for line in lines] == [("cel.policy.excluded_feature", 3)]
