# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence file-source seam (bhn-mol-opew.5; spec 013, FR-071): the assessment reads every input through a
`FileSource`. The default is the working tree, whose results are those the digest and evidence tests pin; a
`FixedFiles` source is the only thing read, whatever the working tree holds."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.finding import Finding
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import DigestRefusal, VersionDigest
from benchhand_core.record.evidence.guideline_files import load_shipped
from benchhand_core.record.evidence.paths import PathQuery, Verdict
from benchhand_core.record.evidence.reader import (
    current_geometry,
    file_state,
    read_built_version,
    read_built_version_from,
    version_digest,
    version_digest_from,
)
from benchhand_core.record.evidence.source import FileSource, FixedFiles, WorkingTree
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.store import load_record
from benchhand_core.storage.inside import FileOverCapError, NotRegularFileError
from benchhand_core.storage.legacy import LegacyPathRefusedError
from repo_support import CHECKOUT

from .digest_case import SEALED, write_case

TODAY = date(2026, 6, 1)
READBACK = "design/docs/readback.txt"
MODEL = "design/parts/LMP-0001/model.py"
LEDGER = "design/manufacturing/evidence.yaml"
RESULT = f"{SEALED}/checks/v1/cad/result.json"

# What the default (working tree) source gives on the lamp-arm record with the digest case built as record
# version 3. The values were computed on origin/main before the seam (c543c4309), so they show no stored digest
# moved, and the evidence and assessment digests again once the case sealed v1 and its packet under
# .benchhand/sealed/, which the reader credits only as a carried check (bhn-nshgn), and once more when the packet's
# manifest recorded the path, kind and version a carried check's must name (bhn-nshgn, review r1), and once more
# when the built case's packet stopped contradicting itself, since a refused packet refuses the digest (bhn-f9nh).
EVIDENCE_SHA256 = "e6870fc93aa19efae5c594115b2495db4d0f7f0b41f6c8622072435f82b69886"
EXPECTED_SHA256 = "8266cfbe60bde1f0ade1df93a299799df533bd44b596a7af5226d5cf1682c42b"
ASSESSMENT_SHA256 = "679d997ff0f23ffd18a0c04fb39144c4a86bf98be1d0fc8a4a5f591572041c13"
MODEL_SHA256 = "3a835e20d2d8b05e11bdd6a43f05253d38f257f3f86b158d61b4e47c821e4cca"
# The shipped guideline sets of the prototype, at release.toml reference_commit.
SHIPPED = CHECKOUT / "reference/skills/cad-record/assets/manufacturing/guidelines"
# The assessment with a folder named extra.yaml among the project's guideline sets, computed on main (c543c4309), with joint texts fixed and the status causes added (bhn-mol-t0l.3),
# and again with the case sealed under .benchhand/sealed/ and its packet's manifest naming its path (bhn-nshgn), and
# with the built case's packet consistent (bhn-f9nh).
GUIDELINE_FOLDER_ASSESSMENT_SHA256 = "084c28ed053f7b5e4c230635e8bfa0d71adf99ae9324aedf9160d815bbe24be1"


@pytest.fixture
def project(lamp_arm: Path) -> Path:
    """The lamp-arm project with the digest case written and v1 built at record version 3: a ledger citing an
    artifact, a source, a bundle and a sealed check packet; a sources folder; a model source."""
    write_case(lamp_arm, built_as=3)
    return lamp_arm


FOLDERS = ("design", "hw", ".benchhand")


def files_of(root: Path) -> dict[str, bytes]:
    """Every file below design/, hw/ and .benchhand/ of `root`, by project path."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for folder in FOLDERS
        for path in sorted((root / folder).rglob("*"))
        if path.is_file()
    }


def assessment_of(root: Path, source: FileSource | None = None) -> dict[str, Any]:
    """The evidence assessment of v1 as JSON: from `source` alone when one is given, else from the working tree
    at `root`."""
    record = load_record(root)
    if source is None:
        built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    else:
        built = read_built_version_from(source, record, "v1", shipped_guidelines=None)
    return assess(record, built, TODAY).model_dump(mode="json", exclude_none=True)


def sha256_of(assessment: dict[str, Any]) -> str:
    dumped = json.dumps(assessment, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(dumped.encode()).hexdigest()


# --- the default source: no stored digest moves -----------------------------------------------------------------


def test_the_default_source_keeps_the_stored_digests(project: Path) -> None:
    result = assessment_of(project)

    assert result["acceptance"]["evidence_sha256"] == EVIDENCE_SHA256
    assert result["expected_sha256"] == EXPECTED_SHA256
    assert sha256_of(result) == ASSESSMENT_SHA256
    assert current_geometry(project)["LMP-0001"] == MODEL_SHA256
    digest = version_digest(project, load_record(project), "v1", legacy_record=True)
    assert digest == VersionDigest(digest=EVIDENCE_SHA256)


# --- a fixed source is the only thing read ----------------------------------------------------------------------


def test_a_fixed_source_gives_the_working_tree_result(project: Path) -> None:
    on_disk = assessment_of(project)
    fixed = FixedFiles(files_of(project))
    record = load_record(project)

    built = read_built_version_from(fixed, record, "v1", shipped_guidelines=None)
    from_fixed = assess(record, built, TODAY).model_dump(mode="json", exclude_none=True)

    assert from_fixed == on_disk
    assert sha256_of(from_fixed) == ASSESSMENT_SHA256
    assert from_fixed["acceptance"]["evidence_sha256"] == EVIDENCE_SHA256
    assert version_digest_from(fixed, record, "v1") == VersionDigest(digest=EVIDENCE_SHA256)


def test_a_fixed_source_reads_the_shipped_sets_it_is_given_never_their_folder(
    project: Path, tmp_path: Path
) -> None:
    """The shipped sets are read before the assessment, so an edit to their folder afterwards changes nothing."""
    shipped = tmp_path / "shipped"
    shutil.copytree(SHIPPED, shipped)
    record = load_record(project)
    on_disk = read_built_version(project, record, "v1", shipped_guidelines=shipped, legacy_record=True)
    given = load_shipped(shipped)
    for path in shipped.glob("*.yaml"):
        path.write_text("id: edited\n", encoding="utf-8")

    built = read_built_version_from(FixedFiles(files_of(project)), record, "v1", shipped_guidelines=given)

    assert built.guidelines.has_shipped
    assert built.guidelines == on_disk.guidelines
    assert assess(record, built, TODAY) == assess(record, on_disk, TODAY)


def edit_cited_artifact(root: Path) -> None:
    (root / READBACK).write_text("edited\n", encoding="utf-8")


def edit_model_source(root: Path) -> None:
    (root / MODEL).write_text("# a different model\n", encoding="utf-8")


def add_source_file(root: Path) -> None:
    (root / "design/manufacturing/sources/new.txt").write_text("new\n", encoding="utf-8")


def delete_source_file(root: Path) -> None:
    (root / "design/manufacturing/sources/datasheet.txt").unlink()


def delete_sealed_packet(root: Path) -> None:
    (root / RESULT).unlink()


def delete_everything(root: Path) -> None:
    for folder in FOLDERS:
        for path in sorted((root / folder).rglob("*"), reverse=True):
            path.unlink() if path.is_file() or path.is_symlink() else path.rmdir()
        (root / folder).rmdir()


@pytest.mark.parametrize(
    "edit",
    [edit_cited_artifact, edit_model_source, add_source_file, delete_source_file, delete_sealed_packet],
)
def test_an_edit_to_the_working_tree_before_the_assessment_changes_nothing(
    project: Path, edit: Callable[[Path], None]
) -> None:
    fixed = FixedFiles(files_of(project))
    edit(project)

    result = assessment_of(project, fixed)

    assert result["acceptance"]["evidence_sha256"] == EVIDENCE_SHA256
    assert sha256_of(result) == ASSESSMENT_SHA256
    assert version_digest_from(fixed, load_record(project), "v1") == VersionDigest(digest=EVIDENCE_SHA256)


class EditingWhileRead:
    """A source that edits the working tree on its first read, and again on every later one: an edit during the
    assessment, made through the file system, not through the source."""

    def __init__(self, inner: FileSource, edit: Callable[[], None]) -> None:
        self.inner = inner
        self.edit = edit
        self.reads = 0

    def read(self, path: str, cap: int, /) -> bytes:
        self.reads += 1
        self.edit()
        return self.inner.read(path, cap)

    def inventory_sha256(self, path: str, /) -> str:
        self.edit()
        return self.inner.inventory_sha256(path)

    def sha256(self, path: str, /) -> str:
        self.edit()
        return self.inner.sha256(path)

    def kind(self, path: str, /) -> Any:
        return self.inner.kind(path)

    def names(self, path: str, /) -> list[str]:
        return self.inner.names(path)

    def walk(self, folder: str, /, onerror: Callable[[str], None]) -> Any:
        return self.inner.walk(folder, onerror)

    def is_link(self, path: str, /) -> bool:
        return self.inner.is_link(path)

    def is_symlink(self, path: str, /) -> bool:
        return self.inner.is_symlink(path)

    def verdicts(self, queries: Iterable[PathQuery], /) -> dict[PathQuery, Verdict]:
        return self.inner.verdicts(queries)

    def unstored(self, path: str, /) -> str | None:
        return self.inner.unstored(path)


def test_an_edit_made_during_the_assessment_changes_nothing(project: Path) -> None:
    def edit() -> None:
        edit_cited_artifact(project)
        edit_model_source(project)
        add_source_file(project)

    source = EditingWhileRead(FixedFiles(files_of(project)), edit)

    result = assessment_of(project, source)

    assert source.reads > 0
    assert (project / READBACK).read_text(encoding="utf-8") == "edited\n"
    assert result["acceptance"]["evidence_sha256"] == EVIDENCE_SHA256
    assert sha256_of(result) == ASSESSMENT_SHA256


class CountingOpens(FixedFiles):
    """Fixed files that count each time a file is opened, to read or to hash."""

    def __init__(self, files: dict[str, bytes]) -> None:
        super().__init__(files)
        self.opens: Counter[str] = Counter()

    def read(self, path: str, cap: int) -> bytes:
        self.opens[path] += 1
        return super().read(path, cap)

    def inventory_sha256(self, path: str) -> str:
        self.opens[path] += 1
        return super().inventory_sha256(path)

    def sha256(self, path: str) -> str:
        self.opens[path] += 1
        return super().sha256(path)


TRACE = f"{SEALED}/checks/v1/cad/trace.txt"


def test_a_cited_file_its_bundle_manifest_lists_is_opened_once(project: Path) -> None:
    """FR-039: packet collection hashes a bound bundle's listed sidecar against its manifest once, and nothing
    opens it or the result.json again. The ledger names the sidecar in prose only, since an artifact path names
    design/ or hw/ only."""
    trace = hashlib.sha256(b"trace\n").hexdigest()
    (project / TRACE).write_text("trace\n", encoding="utf-8")
    manifest = json.loads((project / f"{SEALED}/checks/v1/cad/manifest.json").read_text(encoding="utf-8"))
    manifest["files"]["trace.txt"] = trace
    (project / f"{SEALED}/checks/v1/cad/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    ledger = yaml.safe_load((project / LEDGER).read_text(encoding="utf-8"))
    ledger["entries"][0]["note"] = f"see {TRACE}"
    (project / LEDGER).write_text(yaml.safe_dump(ledger, sort_keys=False), encoding="utf-8")
    source = CountingOpens(files_of(project))

    built = read_built_version_from(source, load_record(project), "v1", shipped_guidelines=None)

    assert built.packet_findings == ()
    assert (source.opens[RESULT], source.opens[TRACE]) == (1, 1)


def test_a_fixed_source_over_an_emptied_working_tree_still_assesses(project: Path) -> None:
    record = load_record(project)
    fixed = FixedFiles(files_of(project))
    delete_everything(project)

    built = read_built_version_from(fixed, record, "v1", shipped_guidelines=None)

    result = assess(record, built, TODAY).model_dump(mode="json", exclude_none=True)
    assert not any((project / folder).exists() for folder in FOLDERS)
    assert sha256_of(result) == ASSESSMENT_SHA256


# --- a source that does not read fails closed, as the working tree does ---------------------------------------


SOURCES = "design/manufacturing/sources"


CURVES = f"{SOURCES}/curves"


class UnlistedFolder(FixedFiles):
    """Fixed files, one folder of which exists and does not list."""

    def __init__(self, files: dict[str, bytes], unlisted: str) -> None:
        super().__init__(files)
        self.unlisted = unlisted

    def names(self, path: str) -> list[str]:
        if path == self.unlisted:
            raise PermissionError(13, "Permission denied")
        return super().names(path)


def assert_unlisted_refused(root: Path, source: FileSource | None, folder: str) -> None:
    """No digest forms beside the folder `folder` that does not list, in the assessment or the strict digest."""
    record = load_record(root)
    acceptance = assessment_of(root, source)["acceptance"]
    if source is None:
        digest = version_digest(root, record, "v1", legacy_record=True)
    else:
        digest = version_digest_from(source, record, "v1")

    assert acceptance["status"] == "refused"
    assert f"{folder} does not list" in acceptance["reason"].split("; ")
    assert digest == VersionDigest(refusal=DigestRefusal.UNFORMED)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder whatever its mode")
def test_a_sources_folder_the_working_tree_does_not_list_refuses_the_acceptance(project: Path) -> None:
    (project / CURVES).chmod(0)
    try:
        assert_unlisted_refused(project, None, CURVES)
    finally:
        (project / CURVES).chmod(0o755)


def test_a_sources_folder_a_fixed_source_does_not_list_refuses_the_acceptance(project: Path) -> None:
    assert_unlisted_refused(project, UnlistedFolder(files_of(project), CURVES), CURVES)


def test_a_sources_path_that_is_a_file_refuses_the_acceptance(project: Path) -> None:
    for path in sorted((project / SOURCES).rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    (project / SOURCES).rmdir()
    (project / SOURCES).write_text("not a folder\n", encoding="utf-8")
    held = {path: data for path, data in files_of(project).items() if not path.startswith(f"{SOURCES}/")}

    assert_unlisted_refused(project, None, SOURCES)
    assert_unlisted_refused(project, FixedFiles(held), SOURCES)


def test_a_linked_source_takes_the_text_cap_of_the_file_it_resolves_to(project: Path) -> None:
    """A sources/report.txt link to a result.json past the text cap is refused, as that result.json is."""
    (project / "design/docs/result.json").write_bytes(b" " * (MAX_TEXT_BYTES + 1))
    (project / SOURCES / "report.txt").symlink_to("../../docs/result.json")
    record = load_record(project)

    acceptance = assessment_of(project)["acceptance"]

    assert acceptance["status"] == "refused"
    assert f"{SOURCES}/report.txt" in acceptance["reason"]
    assert version_digest(project, record, "v1", legacy_record=True) == VersionDigest(
        refusal=DigestRefusal.UNFORMED
    )


def test_a_linked_result_json_past_the_text_cap_is_hashed_when_it_resolves_to_another_name(
    project: Path,
) -> None:
    """A sources/result.json link to a large file of another name is streamed, as that file is."""
    large = b"\0" * (MAX_TEXT_BYTES + 1)
    (project / "design/docs/large.bin").write_bytes(large)
    (project / SOURCES / "result.json").symlink_to("../../docs/large.bin")
    record = load_record(project)

    acceptance = assessment_of(project)["acceptance"]

    assert acceptance["status"] == "formed"
    assert acceptance["inventory"][f"{SOURCES}/result.json"] == hashlib.sha256(large).hexdigest()
    digest = version_digest(project, record, "v1", legacy_record=True)
    assert digest == VersionDigest(digest=acceptance["evidence_sha256"])


def make_cited_artifact_a_folder(root: Path) -> None:
    (root / READBACK).unlink()
    (root / READBACK).mkdir()
    (root / READBACK / "inner.txt").write_text("x", encoding="utf-8")


def make_packet_over_the_text_cap(root: Path) -> None:
    (root / RESULT).write_bytes(b" " * (MAX_TEXT_BYTES + 1))


def delete_cited_artifact(root: Path) -> None:
    (root / READBACK).unlink()


@pytest.mark.parametrize(
    "damage", [delete_cited_artifact, make_cited_artifact_a_folder, make_packet_over_the_text_cap]
)
def test_a_fixed_source_refuses_what_the_working_tree_refuses(
    project: Path, damage: Callable[[Path], None]
) -> None:
    """The same damage, made to the working tree or served by the fixed files, gives the same refusal, never a
    pass."""
    damage(project)
    record = load_record(project)

    on_disk = version_digest(project, record, "v1", legacy_record=True)
    fixed = version_digest_from(FixedFiles(files_of(project)), record, "v1")

    assert on_disk.digest is None
    assert fixed == on_disk
    assert assessment_of(project, FixedFiles(files_of(project))) == assessment_of(project)


class Unreadable:
    """Fixed files, one of which does not read."""

    def __init__(self, inner: FixedFiles, broken: str) -> None:
        self.inner = inner
        self.broken = broken

    def read(self, path: str, cap: int, /) -> bytes:
        if path == self.broken:
            raise PermissionError(13, "Permission denied")
        return self.inner.read(path, cap)

    def inventory_sha256(self, path: str, /) -> str:
        if path == self.broken:
            raise PermissionError(13, "Permission denied")
        return self.inner.inventory_sha256(path)

    def sha256(self, path: str, /) -> str:
        if path == self.broken:
            raise PermissionError(13, "Permission denied")
        return self.inner.sha256(path)

    def kind(self, path: str, /) -> Any:
        return self.inner.kind(path)

    def names(self, path: str, /) -> list[str]:
        return self.inner.names(path)

    def walk(self, folder: str, /, onerror: Callable[[str], None]) -> Any:
        return self.inner.walk(folder, onerror)

    def is_link(self, path: str, /) -> bool:
        return self.inner.is_link(path)

    def is_symlink(self, path: str, /) -> bool:
        return self.inner.is_symlink(path)

    def verdicts(self, queries: Iterable[PathQuery], /) -> dict[PathQuery, Verdict]:
        return self.inner.verdicts(queries)

    def unstored(self, path: str, /) -> str | None:
        return self.inner.unstored(path)


def unreadable_model_findings(assessment: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for f in assessment["findings"] if f["code"] == "record.unreadable"]


def test_a_model_source_in_a_link_loop_is_reported_and_refuses_the_acceptance(project: Path) -> None:
    """The ELOOP of a model.py that links to itself never escapes: it is a model that does not read."""
    (project / MODEL).unlink()
    (project / MODEL).symlink_to("model.py")

    result = assessment_of(project)

    assert [f["path"] for f in unreadable_model_findings(result)] == [MODEL]
    assert result["acceptance"]["status"] == "refused"
    assert "LMP-0001" not in current_geometry(project)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_model_source_that_does_not_read_is_reported_and_refuses_the_acceptance(project: Path) -> None:
    (project / MODEL).chmod(0)
    try:
        result = assessment_of(project)
    finally:
        (project / MODEL).chmod(0o644)

    assert unreadable_model_findings(result) == [
        {"code": "record.unreadable", "severity": "error", "path": MODEL, "message": f"{MODEL} does not read"}
    ]
    assert result["acceptance"]["status"] == "refused"
    assert f"{MODEL}: {MODEL} does not read" in result["acceptance"]["reason"]


def test_a_model_source_a_fixed_source_does_not_read_refuses_the_acceptance(project: Path) -> None:
    result = assessment_of(project, Unreadable(FixedFiles(files_of(project)), MODEL))

    assert [f["path"] for f in unreadable_model_findings(result)] == [MODEL]
    assert result["acceptance"]["status"] == "refused"


def test_a_model_source_whose_part_folder_name_is_not_utf8_is_reported_at_the_parts_folder(
    project: Path,
) -> None:
    """A POSIX folder name that is not UTF-8 decodes to a lone surrogate, which no finding can carry: the finding
    is the parts folder's, with the fixed refusal text, and the assessment still completes."""
    bad = "design/parts/\udcff9/model.py"
    result = assessment_of(project, Unreadable(FixedFiles({**files_of(project), bad: b"x = 1\n"}), bad))

    assert unreadable_model_findings(result) == [
        {
            "code": "record.unreadable",
            "severity": "error",
            "path": "design/parts",
            "message": "A source file or folder has a name that is not valid UTF-8; rename it.",
        }
    ]
    assert result["acceptance"]["status"] == "refused"


def test_an_absent_model_source_is_no_finding(project: Path) -> None:
    held = {path: data for path, data in files_of(project).items() if path != MODEL}

    result = assessment_of(project, FixedFiles(held))

    assert unreadable_model_findings(result) == []


def test_a_cited_file_that_does_not_read_refuses_the_digest(project: Path) -> None:
    source = Unreadable(FixedFiles(files_of(project)), READBACK)
    record = load_record(project)

    assert file_state_of(source, READBACK).problem == "does not read"
    assert version_digest_from(source, record, "v1").digest is None
    assessed = assessment_of(project, source)
    assert assessed["acceptance"]["status"] == "refused"


def file_state_of(source: FileSource, path: str) -> Any:
    from benchhand_core.record.evidence.reader import _file_state

    return _file_state(source, path)


class BundleKindRefused(FixedFiles):
    """Fixed files whose check bundle can't even be classified: `kind` of it raises."""

    def kind(self, path: str) -> Any:
        if path == BUNDLE:
            raise PermissionError(13, "Permission denied")
        return super().kind(path)


BUNDLE = f"{SEALED}/checks/v1/cad"


def test_a_bundle_that_can_not_be_classified_refuses_the_acceptance_and_the_digest(project: Path) -> None:
    source = BundleKindRefused(files_of(project))

    result = assessment_of(project, source)

    refused = [f for f in result["findings"] if f["code"] == "packet.invalid"]
    assert [f["path"] for f in refused] == [RESULT]
    assert result["acceptance"]["status"] == "refused"
    assert RESULT in result["acceptance"]["reason"]
    assert version_digest_from(source, load_record(project), "v1") == VersionDigest(
        refusal=DigestRefusal.UNSEALED
    )


class ChecksAncestorRefused(FixedFiles):
    """Fixed files whose checks folder the walk refuses at an ancestor, `<sealed root>/checks`."""

    def names(self, path: str) -> Any:
        if path == f"{SEALED}/checks/v1":
            finding = Finding.model_validate(
                {
                    "code": "storage.path_refused",
                    "severity": "error",
                    "path": f"{SEALED}/checks",
                    "message": "refused",
                }
            )
            raise LegacyPathRefusedError(finding)
        return super().names(path)


def test_a_checks_folder_refused_at_an_ancestor_refuses_the_acceptance(project: Path) -> None:
    result = assessment_of(project, ChecksAncestorRefused(files_of(project)))

    assert [f["path"] for f in result["findings"] if f["code"] == "storage.path_refused"] == [
        f"{SEALED}/checks"
    ]
    assert result["acceptance"]["status"] == "refused"


def test_a_version_the_source_does_not_hold_is_not_built(project: Path) -> None:
    from benchhand_core.record.evidence.reader import BuiltVersionError

    held = {
        path: data for path, data in files_of(project).items() if not path.startswith(f"{SEALED}/versions/")
    }

    with pytest.raises(BuiltVersionError, match="v1 is not a built version"):
        read_built_version_from(FixedFiles(held), load_record(project), "v1", shipped_guidelines=None)


# --- guideline sets ---------------------------------------------------------------------------------------------

GUIDELINES = "design/manufacturing/guidelines"


def guideline_findings(assessment: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for f in assessment["findings"] if f["code"] == "intent.guideline"]


def test_a_guideline_entry_that_is_no_regular_file_is_refused_in_main_s_words(project: Path) -> None:
    record = load_record(project)  # before the folder: the record store refuses a guideline entry itself
    (project / GUIDELINES / "extra.yaml").mkdir(parents=True)

    built = read_built_version(project, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, TODAY).model_dump(mode="json", exclude_none=True)

    assert guideline_findings(result) == [
        {
            "code": "intent.guideline",
            "severity": "error",
            "path": f"{GUIDELINES}/extra.yaml",
            "message": f"{GUIDELINES}/extra.yaml is refused: cannot read the file: it is not a regular file "
            "within the size cap",
        }
    ]
    assert sha256_of(result) == GUIDELINE_FOLDER_ASSESSMENT_SHA256


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder whatever its mode")
@pytest.mark.parametrize("shipped", [None, SHIPPED], ids=["project-only", "with-shipped"])
def test_a_guideline_folder_the_working_tree_does_not_list_refuses_the_acceptance(
    project: Path, shipped: Path | None
) -> None:
    """The project's sets are never read as none, so a shipped set can't stand in for them unseen."""
    record = load_record(project)
    (project / GUIDELINES).mkdir(parents=True)
    (project / GUIDELINES).chmod(0)
    try:
        built = read_built_version(project, record, "v1", shipped_guidelines=shipped, legacy_record=True)
    finally:
        (project / GUIDELINES).chmod(0o755)
    result = assess(record, built, TODAY).model_dump(mode="json", exclude_none=True)

    unlisted = {"code": "intent.guideline", "severity": "error", "path": GUIDELINES}
    assert {**unlisted, "message": f"{GUIDELINES} is refused: does not list"} in guideline_findings(result)
    assert result["acceptance"]["status"] == "refused"
    assert f"{GUIDELINES}: {GUIDELINES} is refused: does not list" in result["acceptance"]["reason"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder whatever its mode")
def test_a_shipped_guideline_folder_that_does_not_list_refuses_the_acceptance(
    project: Path, tmp_path: Path
) -> None:
    """A shipped folder that exists and does not list is no empty catalog: the acceptance is refused, as it is
    for the project's own folder."""
    record = load_record(project)
    folder = tmp_path / "shipped"
    folder.mkdir()
    (folder / "fdm.yaml").write_bytes(b"id: fdm\n")
    folder.chmod(0)
    try:
        built = read_built_version(project, record, "v1", shipped_guidelines=folder, legacy_record=True)
    finally:
        folder.chmod(0o755)
    result = assess(record, built, TODAY).model_dump(mode="json", exclude_none=True)

    assert [f["code"] for f in guideline_findings(result)] == ["intent.guideline"]
    assert result["acceptance"]["status"] == "refused"


def test_a_guideline_folder_a_fixed_source_does_not_list_refuses_the_acceptance(project: Path) -> None:
    held = {**files_of(project), f"{GUIDELINES}/fdm.yaml": b"id: fdm\n"}

    result = assessment_of(project, UnlistedFolder(held, GUIDELINES))

    assert [f["path"] for f in guideline_findings(result)] == [GUIDELINES]
    assert result["acceptance"]["status"] == "refused"


# --- the sources themselves -------------------------------------------------------------------------------------


def test_the_working_tree_source_is_the_default_of_file_state(project: Path) -> None:
    assert file_state(project, READBACK) == file_state_of(WorkingTree(project), READBACK)
    assert file_state(project, READBACK).sha256 == hashlib.sha256(b"readback ok\n").hexdigest()


FILES = {"design/a.txt": b"abc", "design/sub/b.txt": b"b", "hw/versions/v1/manifest.json": b"{}"}


def test_fixed_files_read_list_and_classify() -> None:
    fixed = FixedFiles(FILES)

    assert fixed.read("design/a.txt", 10) == b"abc"
    assert fixed.inventory_sha256("design/a.txt") == hashlib.sha256(b"abc").hexdigest()
    assert [fixed.kind(p) for p in ("design/a.txt", "design/sub", "design/none")] == ["file", "folder", None]
    assert fixed.names("design") == ["a.txt", "sub"]
    assert fixed.is_link("design/a.txt") is False


def test_fixed_files_refuse_as_the_working_tree_does() -> None:
    fixed = FixedFiles(FILES)

    with pytest.raises(FileOverCapError):
        fixed.read("design/a.txt", 2)
    with pytest.raises(NotRegularFileError):
        fixed.read("design/sub", 10)
    with pytest.raises(FileNotFoundError):
        fixed.read("design/none", 10)
    with pytest.raises(FileNotFoundError):
        fixed.names("design/none")
    with pytest.raises(NotADirectoryError):
        fixed.names("design/a.txt")


def test_fixed_files_walk_prunes_like_os_walk() -> None:
    fixed = FixedFiles({**FILES, "design/sub/deep/c.txt": b"c"})
    seen = []
    for folder, folders, names in fixed.walk("design", pytest.fail):
        seen.append((folder, sorted(folders), names))
        folders[:] = [name for name in folders if name != "deep"]

    assert seen == [("design", ["sub"], ["a.txt"]), ("design/sub", ["deep"], ["b.txt"])]
    assert list(fixed.walk("design/none", pytest.fail)) == []


def test_fixed_files_judge_citations_as_the_working_tree_does_without_git(project: Path) -> None:
    queries = [
        PathQuery(READBACK, True),
        PathQuery("design/docs/missing.txt", True),
        PathQuery("design/docs/missing.txt", False),
        PathQuery("docs/readback.txt", False),
        PathQuery("hw/checks/v1/cad/result.json", True),
        PathQuery("~/notes.txt", True),
        PathQuery("../outside.txt", True),
        PathQuery(".cad-work/scratch.txt", True),
        PathQuery(f"/pinned-project/{READBACK}", False),
        PathQuery(f"/pinned-project/{READBACK}", True),
    ]

    fixed = FixedFiles(files_of(project)).verdicts(queries)

    assert fixed[queries[0]] == Verdict(READBACK, None)
    assert fixed[queries[1]] == Verdict("design/docs/missing.txt", None)
    assert fixed[queries[2]] == Verdict("design/docs/missing.txt", "does not exist")
    assert fixed[queries[3]] == Verdict(READBACK, None)
    assert fixed[queries[4]] == Verdict("hw/checks/v1/cad/result.json", None, True)
    assert fixed[queries[5]] == Verdict(None, "is in the home directory")
    assert fixed[queries[6]] == Verdict(None, "is outside the project root")
    assert fixed[queries[7]] == Verdict(".cad-work/scratch.txt", "is scratch space, not the record")
    on_disk = WorkingTree(project).verdicts(queries[8:])
    assert fixed[queries[8]] == on_disk[queries[8]] == Verdict(None, "is outside the project root")
    assert fixed[queries[9]] == on_disk[queries[9]] == Verdict(None, "is outside the project root")
