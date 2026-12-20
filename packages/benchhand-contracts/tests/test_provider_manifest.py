# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand_contracts.ProviderManifest refuses a manifest that breaks a rule of provider/manifest.schema.json
that the generated model drops: a lock path with a .. segment or a drive letter, an addon listed twice, a control
character in a pinned file's url, and a null files list or uv lock."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import benchhand_contracts
import pytest
from benchhand_contracts import ContractRefusal, ProviderManifest
from benchhand_contracts.models.provider.manifest_schema import Manifest

SCHEMA = Path(benchhand_contracts.__file__).parent / "schemas/provider/manifest.schema.json"


def _freecad_example() -> dict[str, Any]:
    (example,) = (
        example
        for example in json.loads(SCHEMA.read_text())["examples"]
        if example["environment"]["kind"] == "freecad"
    )
    return copy.deepcopy(example)


def _with_lock_path(path: str) -> dict[str, Any]:
    manifest = _freecad_example()
    manifest["environment"]["lock"]["path"] = path
    return manifest


def _with_a_repeated_addon() -> dict[str, Any]:
    manifest = _freecad_example()
    addons = manifest["environment"]["addons"]
    addons[1] = dict(addons[0])
    return manifest


def _uv_example(**environment: Any) -> dict[str, Any]:
    (example,) = (
        example
        for example in json.loads(SCHEMA.read_text())["examples"]
        if example["name"] == "solver-calculix"
    )
    manifest = copy.deepcopy(example)
    manifest["environment"].update(environment)
    return manifest


def _with_pinned_file_url(url: str) -> dict[str, Any]:
    manifest = _uv_example()
    manifest["environment"]["files"][0]["url"] = url
    return manifest


DROPPED_RULES = {
    "lock path above the package": _with_lock_path("../requirements.txt"),
    "lock path with an inner .. segment": _with_lock_path("locks/../../requirements.txt"),
    "lock path with a drive letter": _with_lock_path("C:/locks/requirements.txt"),
    "the same addon twice": _with_a_repeated_addon(),
    "pinned file url with a nul": _with_pinned_file_url("https://www.dhondt.de/ccx_2.21.src.tar.bz2\u0000"),
    "files given as none": _uv_example(files=None),
    "uv lock given as none": _uv_example(lock=None),
}


@pytest.mark.parametrize("case", DROPPED_RULES.keys())
def test_building_a_manifest_that_breaks_a_schema_only_rule_is_refused(case: str) -> None:
    # The generated model alone accepts it: datamodel-codegen drops not and uniqueItems, and admits a null.
    Manifest.model_validate(DROPPED_RULES[case])
    with pytest.raises(ContractRefusal, match="manifest.schema.json"):
        ProviderManifest.model_validate(DROPPED_RULES[case])


@pytest.mark.parametrize("example", json.loads(SCHEMA.read_text())["examples"], ids=lambda e: e["name"])
def test_a_manifest_example_builds_and_dumps_back_unchanged(example: dict[str, Any]) -> None:
    manifest = ProviderManifest.model_validate(example)
    assert manifest.model_dump(mode="json", by_alias=True, exclude_unset=True) == example


def test_a_lock_given_as_none_is_refused_and_one_left_out_is_not() -> None:
    # The contract has no null: a lock given as None is not a lock left out.
    manifest = _freecad_example()
    del manifest["environment"]["lock"]
    ProviderManifest.model_validate(manifest)
    manifest["environment"]["lock"] = None
    Manifest.model_validate(manifest)
    with pytest.raises(ContractRefusal, match="manifest.schema.json"):
        ProviderManifest.model_validate(manifest)
