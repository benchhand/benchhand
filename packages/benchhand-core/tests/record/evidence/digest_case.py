# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A real, non-empty acceptance-inventory case: the lamp-arm record with a ledger entry, its cited artifact,
bundle, source and criterion-source artifacts, files under manufacturing/sources/, a built v1 and a sealed
check packet bound to it. The golden case's packet is the prototype capture's, whose outcomes contradict its result:
the assessment refuses it, and so refuses the acceptance, while the inventory still holds it. A built form's packet
agrees with its outcomes (a fail), so the assessment forms a digest over it.

`write_case` writes the same bytes into a project whose record folder is hw/ (the prototype's, v2, and the
tree the capture read) or design/ (v3); nothing it writes depends on the record version. The version and its
check packet are sealed under hw/ for a record in hw/, as the prototype sealed them, and under .benchhand/sealed/
for one in design/, where the version manifest lists the packet as carried, as the host's seal does: the reader
credits only a carried check (audit G2, bhn-nshgn). The bench capture stays under hw/ either way. Run as a module
to lay out both prototype-form trees for the prototype capture (see test_digest.py):

    PYTHONPATH=packages/benchhand-core/tests uv run python -m record.evidence.digest_case <dir>
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

READBACK = {
    "id": "cad.readback@LMP-0001",
    "family": "cad.readback",
    "subject": {"PN": "LMP-0001"},
    "level": "cad_valid",
    "stage": "layout",
    "basis": "LMP-0001: B-rep validity, readback, manufacturing state and component identity",
}
VERIFICATION = "requirement,method,criteria,result,evidence\nREQ-001,T,Measure head travel,planned,\n"
DATASHEET = "manufacturing/sources/datasheet.txt"
COUPON = "parts/LMP-0001/sources/coupon.txt"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return _sha(path)


def _seal(directory: Path, **fields: Any) -> str:
    paths = [p for p in sorted(directory.rglob("*")) if p.is_file()]
    files = {p.relative_to(directory).as_posix(): _sha(p) for p in paths}
    manifest = json.dumps({"files": files, **fields}, indent=1, sort_keys=True)
    return _write(directory / "manifest.json", manifest)


def _packet(record_version: int, result: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "record_version": record_version,
        "producer": "TST producer 1.0",
        "scope": [{"PN": "LMP-0001"}],
        "expected": [READBACK],
        "outcomes": [
            {"obligation": READBACK["id"], "outcome": "fail", "method": "TST", "coverage": "the sealed STEP"}
        ],
        "findings": [],
        "dependencies": {"geometry": "a" * 64},
        "complete": True,
        "result": result,
    }


BUILT_LEDGER_SHA = "e" * 64  # the manifest a ledger entry cites when the case builds a version in some form
SEALED = ".benchhand/sealed"


def sealed_root(folder: str, *, legacy: bool = False) -> str:
    """Where the case seals v1 and its packet for a record in `folder`: hw/ for the prototype's, or with `legacy`,
    where the prototype left its sealed history; else .benchhand/sealed/."""
    return "hw" if folder == "hw" or legacy else SEALED


def _version_fields(sealed: str) -> dict[str, Any]:
    """The fields of v1's manifest beyond its files and label, sealed below `sealed`: none for the prototype's,
    else those of a version the host's seal published, with the cad packet listed as carried."""
    if sealed == "hw":
        return {}
    return {
        "kind": "versions",
        "path": f"{SEALED}/versions/v1",
        "build_digest": "b" * 64,
        "carried": [{"kind": "checks", "subject": "cad"}],
    }


def _packet_fields(sealed: str) -> dict[str, Any]:
    """The fields of the cad packet's manifest beyond its files and binding, sealed below `sealed`: none for the
    prototype's, else the path, kind and version the host's seal records for a check it carried."""
    if sealed == "hw":
        return {}
    return {"kind": "checks", "path": f"{SEALED}/checks/v1/cad", "version": "v1"}


def _seal_packet(
    sealed: Path, below: str, record_version: int, version_sha: str, result: str = "fail"
) -> None:
    """Seal the cad packet; `result` "pass" contradicts its fail outcome, as the golden case's does."""
    data = _packet(record_version, result)
    _write(sealed / "checks/v1/cad/result.json", json.dumps(data, indent=1, sort_keys=True))
    _seal(sealed / "checks/v1/cad", version_manifest_sha256=version_sha, **_packet_fields(below))


def build_version(root: Path, folder: str, record_version: int, *, legacy: bool = False) -> None:
    """Seal v1 below `sealed_root(folder, legacy=legacy)` with a snapshot of the record in `root`/`folder` and its parts' model
    sources, as a build does, and bind a packet at `record_version` to it."""
    from .conftest import snapshot  # not at import: this module also runs outside pytest

    below = sealed_root(folder, legacy=legacy)
    record, sealed = root / folder, root / below
    snapshot(record, sealed, "v1", cited=False)  # the golden case's snapshot holds the record documents only
    models = sorted((record / "parts").glob("*/model.py"))
    parts = {path.parent.name: {"source_sha256": _sha(path)} for path in models}
    version_sha = _seal(sealed / "versions/v1", version="v1", parts=parts, **_version_fields(below))
    _seal_packet(sealed, below, record_version, version_sha)


def write_case(
    root: Path, folder: str = "design", *, built_as: int | None = None, legacy: bool = False
) -> None:
    """Add the case's files to the project at `root`, whose record is in `folder`, hw or design. A v3 tree also
    gets a fixed verification.csv, so the inventory does not depend on the converter's output.

    `built_as` None keeps the golden case: a version with one note file and a packet at record_version 3 that
    contradicts itself.
    2 or 3 builds v1 as a build at that record version does: a snapshot of the record documents
    (v2 documents in a prototype tree) and a consistent packet at that record_version, both sealed. The ledger then
    cites a fixed manifest digest, so the inventory of the two forms differs by the packet's manifest only.
    `legacy` seals them under hw/ for a record in design/ too, as a converted project keeps its prototype history."""
    below = sealed_root(folder, legacy=legacy)
    record, hw, sealed = root / folder, root / "hw", root / below
    if (record / "verification.csv").read_text(encoding="utf-8").startswith(
        "requirement,"
    ) and built_as is None:
        _write(record / "verification.csv", VERIFICATION)
    datasheet = _write(record / DATASHEET, "PETG datasheet\n")
    _write(record / "manufacturing/sources/curves/creep.csv", "hours,strain\n0,0\n")
    coupon = _write(record / COUPON, "coupon report\n")
    report = _write(record / "docs/readback.txt", "readback ok\n")
    _write(hw / "captures/v1/bench/photo.txt", "bench photo\n")
    bench = _seal(hw / "captures/v1/bench")
    if built_as is None:
        _write(sealed / "versions/v1/note.txt", "v1\n")
        version_sha = _seal(sealed / "versions/v1", version="v1", **_version_fields(below))
        _seal_packet(sealed, below, 3, version_sha, result="pass")
    else:
        build_version(root, folder, built_as, legacy=legacy)
        version_sha = BUILT_LEDGER_SHA
    entry = {
        "id": "EV-001",
        "requirement": "REQ-001",
        "subject": {"product": True},
        "level": "cad_valid",
        "result": "pass",
        "method": "TST readback",
        "source": {"kind": "datasheet", "reference": "PETG", "artifact": DATASHEET},
        "criterion": {
            "property": "readback",
            "operator": "equals",
            "value": True,
            "source": {"kind": "test", "reference": "coupon", "artifact": COUPON},
        },
        "configuration": {"version": "v1", "manifest_sha256": version_sha},
        "artifacts": [{"path": f"{folder}/docs/readback.txt", "sha256": report}],
        "bundle": {"path": "hw/captures/v1/bench", "manifest_sha256": bench},
    }
    entry["source"]["sha256"] = datasheet
    entry["criterion"]["source"]["sha256"] = coupon
    ledger = yaml.safe_dump({"entries": [entry]}, sort_keys=False, allow_unicode=True)
    _write(record / "manufacturing/evidence.yaml", ledger)


def main(target: Path) -> None:
    """Lay out <target>/v2/hw (the prototype's lamp-arm) and <target>/v3/hw (converted), each with the
    case, both in the prototype's one-folder layout that its capture reads."""
    from record.conftest import LAMP_ARM_HW, migrated

    shutil.copytree(LAMP_ARM_HW, target / "v2" / "hw")
    write_case(target / "v2", "hw")
    migrated(LAMP_ARM_HW, target / "v3").rename(target / "v3" / "hw")
    write_case(target / "v3", "hw")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
