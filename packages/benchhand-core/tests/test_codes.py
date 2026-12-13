# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding code registry (bead bhn-67c): `benchhand_core.codes` holds each code once, with its summary, and the
scan that the docs-site build runs finds a code the package uses and the registry doesn't hold."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import benchhand_core
import pytest
from benchhand_contracts.models.common.finding_schema import BenchhandFinding
from benchhand_core import codes

PACKAGE = Path(benchhand_core.__file__).parent


def test_the_registry_holds_the_decision_codes_with_their_summaries() -> None:
    assert codes.CODES["decision.duplicate"] == "two decision files have the same id"
    assert codes.CODES["decision.ids_exhausted"] == "no free decision id is left to number a new decision"


def test_the_registry_holds_the_migrate_codes_with_their_summaries() -> None:
    assert (
        codes.CODES["migrate.cleanup_failed"]
        == "the migration is done, but a file it replaced couldn't be removed"
    )
    assert codes.CODES["migrate.current"] == (
        "the record is already at the current record version, so there is nothing to migrate"
    )


def test_the_flow_engines_catalogue_is_part_of_the_registry() -> None:
    assert codes.CODES["flow.load.not_yaml"] == "the file can't be read as YAML"
    assert codes.CODES["flow.load.duplicate_key"] == "a mapping of the file gives the same key twice"


@pytest.mark.parametrize("code", sorted(codes.CODES))
def test_every_registered_code_is_a_finding_code_of_the_contract(code: str) -> None:
    finding = BenchhandFinding.model_validate(
        {"code": code, "severity": "info", "message": "m", "subject": "s"}
    )
    assert finding.code == code
    assert codes.CODES[code].strip() == codes.CODES[code] != ""


def test_the_package_uses_no_code_the_registry_lacks() -> None:
    assert codes.unregistered() == []


def test_every_code_of_the_registry_but_the_flow_catalogues_is_used() -> None:
    own = set(codes.CODES) - {code for code in codes.CODES if code in codes.flow_findings.SUMMARIES}
    assert sorted(own - codes.used_codes(PACKAGE)) == []


def _write(root: Path, name: str, source: str) -> None:
    (root / name).write_text(textwrap.dedent(source), encoding="utf-8")


def test_a_code_used_but_not_registered_is_found(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        def undo(path):
            return error("migrate.undo_skipped", path, "the undo was skipped")
        """,
    )
    assert codes.unregistered(tmp_path) == ["migrate.undo_skipped"]


def test_a_code_passed_as_code_or_set_as_code_is_found_in_any_family(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        class Refusal(Exception):
            code = "newarea.refused"

        def fail(path):
            raise RecordError(path, "no", code="other.failed")
            raise RecordError(path, "no", code="NotACode")
        """,
    )
    assert codes.unregistered(tmp_path) == ["NotACode", "newarea.refused", "other.failed"]


def test_a_registered_code_and_a_name_that_is_no_code_are_not_found(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "emitter.py",
        """
        FILE = "flow.yaml"
        LIMIT = "record.link_files"
        OTHER_FAMILY = "assembly.access"
        MESSAGE = "the decision.duplicate code names this"

        def ok(path):
            return error("decision.duplicate", path, "two files")
        """,
    )
    assert codes.unregistered(tmp_path) == []


def test_the_module_prints_the_registry_and_the_unregistered_codes_as_json() -> None:
    run = subprocess.run(
        [sys.executable, "-m", "benchhand_core.codes"], capture_output=True, text=True, check=True, timeout=60
    )
    report = json.loads(run.stdout)
    assert report["unregistered"] == []
    assert report["codes"]["decision.duplicate"] == "two decision files have the same id"
