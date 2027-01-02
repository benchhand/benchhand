# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD runtime's contracts: env/freecad-versions, env/freecad-install and env/freecad-probe (spec 015, F1;
data-model.md, Supported-version list, Install record and Probe report; FR-001 to FR-004, FR-037, FR-054, FR-063)."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations

BASE = "https://benchhand.dev/contracts"
VERSIONS_ID = f"{BASE}/env/freecad-versions.schema.json"
INSTALL_ID = f"{BASE}/env/freecad-install.schema.json"
PROBE_ID = f"{BASE}/env/freecad-probe.schema.json"
CONTRACTS = files("benchhand_contracts")
SHA = "f6dc6ba676e5ac96a565ebc8d657232f94c6158e85b4352141bd1a46f6b43434"

LINUX = {
    "name": "linux-x86_64",
    "kind": "appimage",
    "url": "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage",
    "sha256": SHA,
}
VERSIONS: dict[str, Any] = {
    "versions": [
        {
            "version": "1.1.4",
            "status": "supported",
            "release_url": "https://github.com/FreeCAD/FreeCAD/releases/tag/1.1.4",
            "checksums_url": "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-SHA256.txt",
            "platforms": [LINUX],
        }
    ]
}
INSTALL: dict[str, Any] = {
    "version": "1.1.4",
    "platform": "linux-x86_64",
    "kind": "appimage",
    "url": LINUX["url"],
    "sha256": SHA,
    "freecadcmd": "squashfs-root/usr/bin/freecadcmd",
    "installed_at": "2026-11-30T09:14:02Z",
}
PROBE: dict[str, Any] = {
    "verdict": "supported",
    "executable": "/usr/bin/freecadcmd",
    "found_via": "path",
    "version": "1.2.0",
    "version_status": "supported",
    "python": "3.11.13",
    "modules": {"Part": True, "TechDraw": True, "Assembly": True, "JointObject": True, "UtilsAssembly": True},
    "round_trip": True,
    "facts": [{"name": "version", "value": "1.2.0"}],
}


def _examples(contract: str) -> list[tuple[str, Any]]:
    document = json.loads((CONTRACTS / "examples" / "env" / f"{contract}.examples.json").read_text())
    return [(case["schema_id"], instance) for case in document["cases"] for instance in case["valid"]]


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


def _versions() -> dict[str, Any]:
    return copy.deepcopy(VERSIONS)


def _entry(versions: dict[str, Any]) -> dict[str, Any]:
    return versions["versions"][0]


@pytest.mark.parametrize("contract", ["freecad-versions", "freecad-install", "freecad-probe"])
def test_the_examples_validate(contract: str) -> None:
    examples = _examples(contract)
    assert examples, f"{contract} ships examples"
    assert [violations(schema_id, instance) for schema_id, instance in examples] == [[]] * len(examples)


def test_each_contract_is_provisional() -> None:
    for contract in ("freecad-versions", "freecad-install", "freecad-probe"):
        schema = json.loads((CONTRACTS / "schemas" / "env" / f"{contract}.schema.json").read_text())
        assert schema["x-status"] == "provisional", contract


def test_a_list_entry_with_each_status_validates_candidate_included() -> None:
    for status in ("candidate", "supported", "deprecated", "removed"):
        versions = _versions()
        _entry(versions)["status"] = status
        assert _pointers(VERSIONS_ID, versions) == [], status


def test_a_status_outside_the_four_is_refused() -> None:
    versions = _versions()
    _entry(versions)["status"] = "beta"
    assert _pointers(VERSIONS_ID, versions) == ["/versions/0/status"]


def test_a_platform_named_twice_is_refused() -> None:
    versions = _versions()
    _entry(versions)["platforms"] = [LINUX, {**LINUX, "url": LINUX["url"] + "?mirror=1"}]
    assert _pointers(VERSIONS_ID, versions) == ["/versions/0/platforms"]


def test_three_different_platforms_validate() -> None:
    versions = _versions()
    _entry(versions)["platforms"] = [
        LINUX,
        {**LINUX, "name": "linux-aarch64"},
        {**LINUX, "name": "macos-arm64", "kind": "dmg"},
    ]
    assert _pointers(VERSIONS_ID, versions) == []


def test_an_unknown_platform_is_refused() -> None:
    versions = _versions()
    _entry(versions)["platforms"] = [{**LINUX, "name": "macos-x86_64", "kind": "dmg"}]
    assert "/versions/0/platforms/0/name" in _pointers(VERSIONS_ID, versions)


def test_an_unknown_kind_is_refused() -> None:
    versions = _versions()
    _entry(versions)["platforms"] = [{**LINUX, "kind": "7z"}]
    assert "/versions/0/platforms/0/kind" in _pointers(VERSIONS_ID, versions)


def test_a_kind_that_does_not_fit_the_platform_is_refused() -> None:
    versions = _versions()
    _entry(versions)["platforms"] = [{**LINUX, "kind": "dmg"}]
    assert _pointers(VERSIONS_ID, versions) == ["/versions/0/platforms/0/kind"]


@pytest.mark.parametrize(
    ("field", "pointer"),
    [
        ("url", "/versions/0/platforms/0/url"),
        ("release_url", "/versions/0/release_url"),
        ("checksums_url", "/versions/0/checksums_url"),
    ],
)
def test_a_non_https_url_is_refused(field: str, pointer: str) -> None:
    versions = _versions()
    target = _entry(versions)["platforms"][0] if field == "url" else _entry(versions)
    target[field] = target[field].replace("https://", "http://")
    assert _pointers(VERSIONS_ID, versions) == [pointer]


def test_an_entry_without_checksums_url_is_refused() -> None:
    versions = _versions()
    del _entry(versions)["checksums_url"]
    assert _pointers(VERSIONS_ID, versions) == ["/versions/0"]


def test_an_upper_case_sha256_is_refused() -> None:
    versions = _versions()
    _entry(versions)["platforms"][0]["sha256"] = SHA.upper()
    assert _pointers(VERSIONS_ID, versions) == ["/versions/0/platforms/0/sha256"]


def test_a_two_part_version_is_refused() -> None:
    versions = _versions()
    _entry(versions)["version"] = "1.1"
    assert _pointers(VERSIONS_ID, versions) == ["/versions/0/version"]


def test_the_install_record_validates_and_its_executable_stays_in_the_install() -> None:
    assert _pointers(INSTALL_ID, INSTALL) == []
    for escaping in ("/usr/bin/freecadcmd", "../bin/freecadcmd", "squashfs-root/../../freecadcmd", "C:/x"):
        assert _pointers(INSTALL_ID, {**INSTALL, "freecadcmd": escaping}) == ["/freecadcmd"], escaping


def test_the_install_record_refuses_an_unknown_field() -> None:
    assert _pointers(INSTALL_ID, {**INSTALL, "owner_uid": 1000}) == [""]


def test_the_install_record_refuses_a_kind_that_does_not_fit_the_platform() -> None:
    """FR-065 reuses or refuses an install by its record, so it holds the list's platform and kind pairs."""
    assert _pointers(INSTALL_ID, {**INSTALL, "kind": "dmg"}) == ["/kind"]
    assert _pointers(INSTALL_ID, {**INSTALL, "platform": "macos-arm64"}) == ["/kind"]
    assert _pointers(INSTALL_ID, {**INSTALL, "platform": "macos-arm64", "kind": "dmg"}) == []


def test_a_supported_probe_needs_every_module_imported() -> None:
    assert _pointers(PROBE_ID, PROBE) == []
    failed_import = {**PROBE, "modules": {**PROBE["modules"], "TechDraw": False}}
    assert _pointers(PROBE_ID, failed_import) == ["/modules/TechDraw"]


@pytest.mark.parametrize(("verdict", "status"), [("supported", "supported"), ("deprecated", "deprecated")])
@pytest.mark.parametrize(
    "missing",
    [
        ["Part", "TechDraw", "Assembly", "JointObject", "UtilsAssembly"],
        ["Part"],
        ["Assembly"],
        ["TechDraw"],
        ["JointObject"],
        ["UtilsAssembly"],
    ],
)
def test_a_passing_probe_needs_part_techdraw_and_assembly_reported(
    verdict: str, status: str, missing: list[str]
) -> None:
    """FR-037, FR-039: a module the job didn't report is false, so a pass needs all five keys: the base cases'
    Part, TechDraw and Assembly, and the document export's JointObject and UtilsAssembly."""
    modules = {name: True for name in PROBE["modules"] if name not in missing}
    report = {**PROBE, "verdict": verdict, "version_status": status, "modules": modules, "fix": "Upgrade."}
    assert set(_pointers(PROBE_ID, report)) == {"/modules"}, missing
    assert _pointers(PROBE_ID, {**report, "modules": PROBE["modules"]}) == [], verdict


@pytest.mark.parametrize(("verdict", "status"), [("supported", "supported"), ("deprecated", "deprecated")])
@pytest.mark.parametrize("field", ["python", "round_trip"])
def test_a_passing_probe_needs_the_python_version_and_a_document_round_trip(
    verdict: str, status: str, field: str
) -> None:
    """bhn-3ed7c: a pass reports the Python FreeCAD runs with and a document that was saved, reopened and read back."""
    report = {**PROBE, "verdict": verdict, "version_status": status, "fix": "Upgrade."}
    without = {name: value for name, value in report.items() if name != field}
    assert _pointers(PROBE_ID, without) == [""], field
    assert _pointers(PROBE_ID, report) == []
    if field == "round_trip":
        assert _pointers(PROBE_ID, {**report, "round_trip": False}) == ["/round_trip"]


@pytest.mark.parametrize("verdict", ["supported", "deprecated", "unsupported"])
def test_an_unlisted_probe_is_always_unknown(verdict: str) -> None:
    """FR-009, FR-057: an unlisted selection gives unknown, never a pass or a plain failure."""
    report = {
        **PROBE,
        "verdict": verdict,
        "version_status": "unlisted",
        "fix": "Install a supported FreeCAD.",
    }
    assert "/verdict" in _pointers(PROBE_ID, report)
    assert _pointers(PROBE_ID, {**report, "verdict": "unknown"}) == []


@pytest.mark.parametrize("verdict", ["unsupported", "unknown"])
def test_a_removed_version_gets_no_probe_report(verdict: str) -> None:
    """FR-009, FR-037: the lookup refuses a removed version, so no report holds it; the list still does."""
    report = {**PROBE, "verdict": verdict, "version_status": "removed", "fix": "Upgrade FreeCAD."}
    assert "/version_status" in _pointers(PROBE_ID, report)


def test_the_probe_examples_offer_no_1_1_4_download_and_hold_it_only_as_unlisted() -> None:
    """FR-054: 1.1.4 ships as a candidate, so no example lists it as supported or offers setup's download of it."""
    for _, report in _examples("freecad-probe"):
        if report.get("version") == "1.1.4":
            assert (report["version_status"], report["verdict"]) == ("unlisted", "unknown")
        assert "download FreeCAD 1.1.4" not in report.get("fix", "")


def test_no_probe_example_promises_a_download() -> None:
    """FR-014: setup offers a download only for a supported version that has one for the platform, which a probe
    report doesn't know, so no example's fix promises one."""
    fixes = [report["fix"] for _, report in _examples("freecad-probe") if "fix" in report]
    assert fixes
    assert [fix for fix in fixes if "download" in fix.lower()] == []


def test_a_supported_probe_needs_a_supported_listed_status() -> None:
    assert "/version_status" in _pointers(PROBE_ID, {**PROBE, "version_status": "unlisted"})
    assert _pointers(PROBE_ID, {**PROBE, "version_status": "deprecated"}) == ["/version_status"]


def test_a_deprecated_unsupported_or_unknown_probe_needs_a_fix() -> None:
    for verdict, status in (
        ("deprecated", "deprecated"),
        ("unsupported", "supported"),
        ("unknown", "unlisted"),
    ):
        report = {**PROBE, "verdict": verdict, "version_status": status}
        assert _pointers(PROBE_ID, report) == [""], verdict
        assert _pointers(PROBE_ID, {**report, "fix": "Run benchhand setup."}) == [], verdict


def test_the_probe_has_no_absent_verdict_and_reuses_doctors_facts() -> None:
    """Ruling D3: an absent FreeCAD gets no report. facts are env/doctor's DoctorFact (FR-037)."""
    assert _pointers(PROBE_ID, {**PROBE, "verdict": "absent"}) == ["/verdict"]
    schema = json.loads((CONTRACTS / "schemas" / "env" / "freecad-probe.schema.json").read_text())
    assert schema["properties"]["facts"]["items"] == {"$ref": "doctor.schema.json#/$defs/DoctorFact"}
    assert _pointers(PROBE_ID, {**PROBE, "facts": [{"name": "version"}]}) == ["/facts/0"]


def test_versioning_lists_the_three_contracts_at_0_1_0_provisional() -> None:
    versions = Path(__file__).resolve().parents[1] / "docs" / "contract" / "generated" / "versions" / "env"
    for contract in ("freecad-versions", "freecad-install", "freecad-probe"):
        text = (versions / f"{contract}.md").read_text(encoding="utf-8")
        assert f"`env/{contract}.schema.json` (version `0.2.0`) is provisional" in text, contract
