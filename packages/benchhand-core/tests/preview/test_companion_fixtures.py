# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The companion's fixtures are bodies of ``contracts/serve/`` (design-v8.8-m6 §M6.2; bead bhn-bn3w.9.5).

``ui/companion/fixtures/api`` is what the page's browser and unit tests read in place of ``benchhand serve``. A fixture
that drifted from the contract would let the page pass its tests and fail on the real server, so each body is checked
here against its published schema, and the facts the schemas can't state are checked across the files: a version's
counts are the tally of its build's check rows, a compare names the versions it is between, and a version has a model
exactly when it has a kept build."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from repo_support import CHECKOUT

FIXTURES = CHECKOUT / "ui" / "companion" / "fixtures"
SERVE = "https://benchhand.dev/contracts/serve/"


def _read(name: str) -> Any:
    return json.loads((FIXTURES / "api" / f"{name}.json").read_text())


def _schema(name: str) -> str:
    """The contract of the fixture at ``api/<name>.json``: its route's own."""
    head = name.split("/")[0]
    return f"{SERVE}{'parts-index' if head == 'parts' else head}.schema.json"


def _names() -> list[str]:
    root = FIXTURES / "api"
    return sorted(each.relative_to(root).with_suffix("").as_posix() for each in root.rglob("*.json"))


def test_the_fixtures_cover_every_route_the_page_reads() -> None:
    heads = {name.split("/")[0] for name in _names()}
    assert heads == {"project", "versions", "flow", "parts", "files", "checks", "diff"}


@pytest.mark.parametrize("name", _names())
def test_each_fixture_is_a_valid_body_of_its_route_s_contract(name: str) -> None:
    assert violations(_schema(name), _read(name)) == [], name


def test_a_version_s_counts_are_the_tally_of_its_build_s_check_rows_and_a_model_means_a_build() -> None:
    versions = _read("versions")["versions"]
    built = [each for each in versions if each["build"] is not None]
    assert 0 < len(built) < len(versions)
    for each in versions:
        model = FIXTURES / "data" / "glb" / f"{each['version']}.glb"
        checks = FIXTURES / "api" / "checks" / f"{each['version']}.json"
        assert model.is_file() == checks.is_file() == (each["build"] is not None), each["version"]
        if each["build"] is None:
            continue
        body = _read(f"checks/{each['version']}")
        assert body["build_commit"] == each["build"]["build_commit"]
        tally = Counter(row["status"] for row in body["checks"]["checks"])
        assert each["build"]["counts"] == {
            name: tally.get(name, 0) for name in ("pass", "fail", "warn", "unknown", "not_applicable")
        }


def test_each_compare_names_its_two_versions_and_each_version_s_commits() -> None:
    versions = {each["version"]: each for each in _read("versions")["versions"]}
    names = [name for name in _names() if name.startswith("diff/")]
    assert len(names) == len(versions) * (len(versions) - 1) // 2
    for name in names:
        body = _read(name)
        assert name == f"diff/{body['a']['version']}-{body['b']['version']}"
        for side in ("a", "b"):
            ours = versions[body[side]["version"]]
            assert body[side]["version_commit"] == ours["version_commit"]
            assert body[side]["build_commit"] == (ours["build"] or {}).get("build_commit")


def test_a_compare_with_a_version_that_has_no_build_says_unknown_for_the_parts_it_holds_never_unchanged() -> (
    None
):
    for name in (each for each in _names() if each.startswith("diff/")):
        body = _read(name)
        built = body["a"]["build_commit"] is not None and body["b"]["build_commit"] is not None
        states = {row["state"] for row in body["parts"]}
        if not built:
            assert not states & {"unchanged", "changed"}, name
            assert body["complete"] is False, name


def test_the_parts_of_each_version_are_those_its_files_hold() -> None:
    for each in _read("versions")["versions"]:
        parts = {
            row["pn"] for row in _read(f"parts/index@{each['version']}")["parts"] if row["supply"] == "make"
        }
        made = {
            Path(row["path"]).parts[1]
            for row in _read(f"files/{each['version']}")["files"]
            if "/" in row["path"]
        }
        assert parts == made, each["version"]
    assert _read("parts/index") == _read(f"parts/index@{_read('versions')['versions'][-1]['version']}")
