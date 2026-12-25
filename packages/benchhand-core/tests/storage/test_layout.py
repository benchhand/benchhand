# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ProjectLayout names every zone path of spec 003's layout, and none outside its zones."""

from __future__ import annotations

import hashlib
import inspect
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_core.storage import BundleKind, ProjectLayout
from benchhand_core.storage.inside import FileOverCapError
from benchhand_core.storage.legacy import PATH_REFUSED, LegacyPathRefusedError, legacy_tree
from repo_support import CHECKOUT

_DIGEST = "0123456789abcdef" * 4
# A state directory, the edge's BENCHHAND_STATE_DIR: a pure path, as the layout touches nothing on disk.
_STATE_DIR = Path("/state-dir")
# The members that name a path in a state directory, outside every zone of the project.
_STATE_DIR_MEMBERS = frozenset({"state_subfolder", "state_project_file", "moved_state_database"})

# One value per parameter name of a ProjectLayout method. A new method with a parameter missing
# here fails `_every_path`, so the zone checks below cover every path the layout can return.
_SAMPLE_ARGUMENTS: dict[str, object] = {
    "rev": "B",
    "job_id": "job-1",
    "pid": 4242,
    "identity": "start-77",
    "unit": "bracket",
    "label": "v3",
    "sha12": _DIGEST[:12],
    "sha256": _DIGEST,
    "holder": "4242-start-77",
    "state_dir": _STATE_DIR,
}

# Every path of data-model.md, The layout on disk (specs/003-project-storage/data-model.md:16-38), with
# the samples above for its placeholders.
# Scope: zone paths only; bundle members (record/, build/, build.json, manifest.json) and staged build/ and
# results/<kind>/<S>/ belong to the bundle and staging modules (lead ruling, PR #35).
_DATA_MODEL_LAYOUT = [
    "design",  # :18
    "releases/B",  # :19
    "hw",  # :20, legacy only
    ".benchhand/.gitignore",  # :22
    ".benchhand/.gitattributes",  # :22
    *(f".benchhand/sealed/{kind}" for kind in BundleKind.__members__),  # :23
    ".benchhand/sealed/versions/v3",  # :24
    f".benchhand/sealed/versions/v3.{_DIGEST[:12]}.claim.json",  # :25
    f".benchhand/objects/sha256/{_DIGEST}",  # :26
    f".benchhand/objects/pins/4242-start-77/{_DIGEST}",  # :27
    ".benchhand/staging/job-1",  # :28
    ".benchhand/staging/job-1/build.json",  # :28
    ".benchhand/staging/job-1/results",  # :28
    ".benchhand/staging/job-1/results.taken",  # :29
    ".benchhand/staging/job-1/seal.json",  # :30
    ".benchhand/staging/.seal-4242-start-77",  # :31
    ".benchhand/staging/.removing-job-1",  # :32
    ".benchhand/state.sqlite",  # :33
    ".benchhand/rules",  # :34
    ".benchhand/jobs/job-1.fence",  # :36
    ".benchhand/work/bracket",  # :37
    ".benchhand/exports",  # :39
    ".benchhand/exports/v3",  # :39
    ".benchhand/logs/jobs",  # :38
    ".benchhand/logs/audit",  # :38
]


def _members() -> Iterator[tuple[str, object]]:
    for name, member in inspect.getmembers(ProjectLayout):
        if not name.startswith("_") and (isinstance(member, property) or inspect.isfunction(member)):
            yield name, member


def _flatten(value: object) -> Iterator[Path]:
    if value is None:
        return
    if isinstance(value, tuple):
        for item in value:
            yield from _flatten(item)
        return
    assert isinstance(value, Path), value
    yield value


def _calls(layout: ProjectLayout, name: str) -> Iterator[object]:
    method = getattr(layout, name)
    parameters = list(inspect.signature(method).parameters)
    if parameters == ["kind"]:
        for kind in BundleKind:
            yield method(kind)
        return
    missing = [parameter for parameter in parameters if parameter not in _SAMPLE_ARGUMENTS]
    assert not missing, f"ProjectLayout.{name} takes {missing}; add a sample to _SAMPLE_ARGUMENTS"
    yield method(*(_SAMPLE_ARGUMENTS[parameter] for parameter in parameters))


def _every_path(layout: ProjectLayout) -> dict[str, list[Path]]:
    paths: dict[str, list[Path]] = {}
    for name, member in _members():
        if isinstance(member, property):
            paths[name] = list(_flatten(getattr(layout, name)))
        else:
            paths[name] = [path for value in _calls(layout, name) for path in _flatten(value)]
    return paths


@pytest.fixture(params=[False, True], ids=["current", "legacy"])
def layout(request: pytest.FixtureRequest, tmp_path: Path) -> ProjectLayout:
    return ProjectLayout(tmp_path / "project", legacy_record=request.param)


def test_every_path_lies_in_its_zone(layout: ProjectLayout) -> None:
    """FR-001, FR-003: the record is design/, and every other path is machine data or a release."""
    assert layout.design == layout.root / "design"
    for name, paths in _every_path(layout).items():
        for path in paths:
            if name in _STATE_DIR_MEMBERS:
                assert path.is_relative_to(_STATE_DIR) and not path.is_relative_to(layout.root), (name, path)
                continue
            if name in {"design", "legacy_root"}:
                continue
            assert path.is_relative_to(layout.machine) or path.is_relative_to(layout.releases), (name, path)
            assert not path.is_relative_to(layout.design), (name, path)


def test_the_layout_matches_spec_003(tmp_path: Path) -> None:
    """The paths of data-model.md, The layout on disk, that this layout names, one row per member."""
    layout = ProjectLayout(tmp_path)
    hex32 = hashlib.sha256(str(tmp_path).encode()).hexdigest()[:32]
    rows: dict[str, tuple[list[Path], list[str]]] = {
        "design": ([layout.design], ["design"]),
        "releases": ([layout.releases], ["releases"]),
        "release": ([layout.release("B")], ["releases/B"]),
        "legacy_root": (list(_flatten(layout.legacy_root)), []),
        "machine": ([layout.machine], [".benchhand"]),
        "managed_gitignore": ([layout.managed_gitignore], [".benchhand/.gitignore"]),
        "managed_gitattributes": ([layout.managed_gitattributes], [".benchhand/.gitattributes"]),
        "managed_files": (list(layout.managed_files), [".benchhand/.gitignore", ".benchhand/.gitattributes"]),
        "lock": ([layout.lock], [".benchhand/lock"]),
        "state_database": ([layout.state_database], [".benchhand/state.sqlite"]),
        "state_subfolder": ([layout.state_subfolder(_STATE_DIR)], [f"$STATE/{hex32}"]),
        "state_project_file": ([layout.state_project_file(_STATE_DIR)], [f"$STATE/{hex32}/project"]),
        "moved_state_database": ([layout.moved_state_database(_STATE_DIR)], [f"$STATE/{hex32}/state.sqlite"]),
        "sealed_root": ([layout.sealed_root], [".benchhand/sealed"]),
        "sealed": (
            [layout.sealed(kind) for kind in BundleKind],
            [f".benchhand/sealed/{kind}" for kind in BundleKind.__members__],
        ),
        "objects": ([layout.objects], [".benchhand/objects"]),
        "object_files": ([layout.object_files], [".benchhand/objects/sha256"]),
        "object_pins": ([layout.object_pins], [".benchhand/objects/pins"]),
        "staging": ([layout.staging], [".benchhand/staging"]),
        "staged_build": ([layout.staged_build("job-1")], [".benchhand/staging/job-1"]),
        "staged_results": ([layout.staged_results("job-1")], [".benchhand/staging/job-1/results"]),
        "taken_results": ([layout.taken_results("job-1")], [".benchhand/staging/job-1/results.taken"]),
        "seal_assembly": (
            [layout.seal_assembly(4242, "start-77")],
            [".benchhand/staging/.seal-4242-start-77"],
        ),
        "work": ([layout.work("bracket")], [".benchhand/work/bracket"]),
        "exports": ([layout.exports], [".benchhand/exports"]),
        "export": ([layout.export("v3")], [".benchhand/exports/v3"]),
        "staged_export": ([layout.staged_export("build-01JDQ4")], [".benchhand/exports/build-01JDQ4"]),
        "logs": ([layout.logs], [".benchhand/logs"]),
        "audit_logs": ([layout.audit_logs], [".benchhand/logs/audit"]),
        "job_logs": ([layout.job_logs], [".benchhand/logs/jobs"]),
        "rules": ([layout.rules], [".benchhand/rules"]),
        "flow": ([layout.flow], [".benchhand/flow"]),
        "jobs": ([layout.jobs], [".benchhand/jobs"]),
        "job_fence": ([layout.job_fence("job-1")], [".benchhand/jobs/job-1.fence"]),
        "sealed_version": ([layout.sealed_version("v3")], [".benchhand/sealed/versions/v3"]),
        "label_claim": (
            [layout.label_claim("v3", _DIGEST[:12])],
            [f".benchhand/sealed/versions/v3.{_DIGEST[:12]}.claim.json"],
        ),
        "object_file": ([layout.object_file(_DIGEST)], [f".benchhand/objects/sha256/{_DIGEST}"]),
        "object_pin": (
            [layout.object_pin("4242-start-77", _DIGEST)],
            [f".benchhand/objects/pins/4242-start-77/{_DIGEST}"],
        ),
        "staged_build_manifest": (
            [layout.staged_build_manifest("job-1")],
            [".benchhand/staging/job-1/build.json"],
        ),
        "seal_intent": ([layout.seal_intent("job-1")], [".benchhand/staging/job-1/seal.json"]),
        "removing_build": ([layout.removing_build("job-1")], [".benchhand/staging/.removing-job-1"]),
    }
    assert set(rows) == set(_every_path(layout)), "a ProjectLayout member has no row here"
    for name, (paths, expected) in rows.items():
        assert [_shown(path, tmp_path) for path in paths] == expected, name


def _shown(path: Path, root: Path) -> str:
    if path.is_relative_to(_STATE_DIR):
        return f"$STATE/{path.relative_to(_STATE_DIR).as_posix()}"
    return path.relative_to(root).as_posix()


def test_every_data_model_path_has_an_accessor(tmp_path: Path) -> None:
    """The layout is the one source: each path of data-model.md's layout tree comes from some member."""
    layout = ProjectLayout(tmp_path, legacy_record=True)
    named = {
        path.relative_to(tmp_path).as_posix()
        for name, paths in _every_path(layout).items()
        if name not in _STATE_DIR_MEMBERS
        for path in paths
    }
    assert [path for path in _DATA_MODEL_LAYOUT if path not in named] == []


def test_sealed_has_one_folder_per_bundle_kind(tmp_path: Path) -> None:
    """FR-006: the nine kinds, each its own folder under .benchhand/sealed/."""
    layout = ProjectLayout(tmp_path)
    folders = {layout.sealed(kind) for kind in BundleKind}
    assert {folder.name for folder in folders} == {
        "versions",
        "checks",
        "analysis",
        "motion",
        "drawings",
        "renders",
        "captures",
        "concept",
        "docsets",
    }
    assert {folder.parent for folder in folders} == {layout.machine / "sealed"}


def test_no_hw_path_unless_legacy_record(tmp_path: Path) -> None:
    """FR-002, FR-005: with the flag off nothing names hw/; with it on, only the legacy root does."""
    current = ProjectLayout(tmp_path)
    assert current.legacy_root is None
    assert all("hw" not in path.parts for paths in _every_path(current).values() for path in paths)

    legacy = ProjectLayout(tmp_path, legacy_record=True)
    assert legacy.legacy_root == tmp_path / "hw"
    under_hw = {
        name
        for name, paths in _every_path(legacy).items()
        for path in paths
        if path.is_relative_to(tmp_path / "hw")
    }
    assert under_hw == {"legacy_root"}


def test_no_migrate_backups_path(layout: ProjectLayout) -> None:
    """Owner answer 003-Q4: migrate's apply refuses, so nothing names .benchhand/migrate-backups/."""
    for paths in _every_path(layout).values():
        assert all("migrate-backups" not in path.parts for path in paths)


@pytest.mark.parametrize("owner", ["flow", "jobs"])
def test_storage_paths_stay_out_of_flow_and_jobs(layout: ProjectLayout, owner: str) -> None:
    """FR-063, FR-070: flow/ and jobs/ are other specs' folders; no staging, sealed or objects path is in them."""
    every = _every_path(layout)
    owned = getattr(layout, owner)
    storage = ("staging", "staged_build", "staged_results", "taken_results", "seal_assembly")
    storage += ("staged_build_manifest", "seal_intent", "removing_build")
    storage += ("sealed_root", "sealed", "sealed_version", "label_claim")
    storage += ("objects", "object_files", "object_file", "object_pins", "object_pin")
    for name in storage:
        assert all(not path.is_relative_to(owned) for path in every[name]), name


@pytest.mark.parametrize("value", ["", ".", "..", "a/b", "../escape", "a\\b", "nul\0"])
def test_a_name_that_is_not_one_component_is_refused(tmp_path: Path, value: str) -> None:
    """A unit, release revision, pin holder or seal identity that would leave its zone raises instead."""
    layout = ProjectLayout(tmp_path)
    refusals = (
        lambda: layout.work(value),
        lambda: layout.release(value),
        lambda: layout.object_pin(value, _DIGEST),
        lambda: layout.seal_assembly(4242, value),
    )
    for refusal in refusals:
        with pytest.raises(ValueError, match="one path component"):
            refusal()


_JOB_ID_METHODS = ("staged_build", "staged_build_manifest", "seal_intent", "removing_build", "job_fence")
_JOB_ID_METHODS += ("staged_results", "taken_results")


@pytest.mark.parametrize("job_id", [".removing-job-1", ".seal-4242-start-77", "", "..", "a/b", "x" * 65])
@pytest.mark.parametrize("method", _JOB_ID_METHODS)
def test_a_job_id_outside_the_job_id_contract_is_refused(tmp_path: Path, method: str, job_id: str) -> None:
    """FR-022, research R6: no build can take a .removing-* or .seal-* name, or leave staging/ or jobs/."""
    with pytest.raises(ValueError, match="JobId"):
        getattr(ProjectLayout(tmp_path), method)(job_id)


def test_exports_sit_beside_sealed_and_never_below_it(tmp_path: Path) -> None:
    """FR-003: exports/<V>/ is generated output of model.export, so it is not under sealed/ (spec 016, FR-065)."""
    layout = ProjectLayout(tmp_path)
    assert layout.export("v3") == tmp_path / ".benchhand" / "exports" / "v3"
    assert not layout.export("v3").is_relative_to(layout.sealed_root)


def test_a_staged_build_exports_beside_the_versions_and_never_under_a_label_of_one(tmp_path: Path) -> None:
    layout = ProjectLayout(tmp_path)
    assert layout.staged_export("build-01JDQ4") == tmp_path / ".benchhand" / "exports" / "build-01JDQ4"
    with pytest.raises(ValueError, match="version label"):
        layout.staged_export("v3")


@pytest.mark.parametrize("label", ["v0", "3", "v3.", "..", "v3/x"])
def test_a_version_path_needs_a_version_label(tmp_path: Path, label: str) -> None:
    layout = ProjectLayout(tmp_path)
    with pytest.raises(ValueError, match="version"):
        layout.export(label)
    with pytest.raises(ValueError, match="version"):
        layout.sealed_version(label)
    with pytest.raises(ValueError, match="version"):
        layout.label_claim(label, _DIGEST[:12])


@pytest.mark.parametrize("sha12", ["", _DIGEST[:11], _DIGEST[:13], _DIGEST[:12].upper(), "0123456789a/"])
def test_a_label_claim_needs_a_12_digit_digest_prefix(tmp_path: Path, sha12: str) -> None:
    with pytest.raises(ValueError, match="12 lowercase hex"):
        ProjectLayout(tmp_path).label_claim("v3", sha12)


@pytest.mark.parametrize("digest", ["", _DIGEST[:63], _DIGEST.upper(), "../" + _DIGEST[3:]])
def test_an_object_path_needs_a_sha256(tmp_path: Path, digest: str) -> None:
    layout = ProjectLayout(tmp_path)
    with pytest.raises(ValueError, match="sha256"):
        layout.object_file(digest)
    with pytest.raises(ValueError, match="sha256"):
        layout.object_pin("holder", digest)


def test_a_state_subfolder_is_named_by_the_project_path(tmp_path: Path) -> None:
    """FR-042: 32 hex digits of the sha256 of the project path, so two projects in one state directory differ."""
    one, other = ProjectLayout(tmp_path / "one"), ProjectLayout(tmp_path / "other")
    expected = hashlib.sha256(str(tmp_path / "one").encode()).hexdigest()[:32]
    assert one.state_subfolder(_STATE_DIR) == _STATE_DIR / expected
    assert one.state_subfolder(_STATE_DIR) != other.state_subfolder(_STATE_DIR)
    assert one.state_project_file(_STATE_DIR).parent == one.state_subfolder(_STATE_DIR)
    assert one.moved_state_database(_STATE_DIR).name == one.state_database.name


def test_a_state_subfolder_needs_an_absolute_project_path() -> None:
    """A relative root would hash to another name from another working directory."""
    with pytest.raises(ValueError, match="absolute"):
        ProjectLayout(Path("project")).state_subfolder(_STATE_DIR)


def test_legacy_tree_is_none_without_legacy_record(tmp_path: Path) -> None:
    """FR-002: with the flag off the legacy tree is never opened, whatever lies under hw/."""
    (tmp_path / "hw").mkdir()
    with legacy_tree(ProjectLayout(tmp_path)) as tree:
        assert tree is None


def test_legacy_tree_reads_hw_where_it_lies(tmp_path: Path) -> None:
    """With legacy_record the tree reads below hw/, capped, and names what it finds; an absent path is none."""
    sealed = tmp_path / "hw" / "versions" / "v1"
    sealed.mkdir(parents=True)
    (sealed / "manifest.json").write_bytes(b"{}\n")
    with legacy_tree(ProjectLayout(tmp_path, legacy_record=True)) as tree:
        assert tree is not None
        assert tree.read("hw/versions/v1/manifest.json", 3) == b"{}\n"
        with pytest.raises(FileOverCapError):
            tree.read("hw/versions/v1/manifest.json", 2)
        assert tree.sha256("hw/versions/v1/manifest.json") == hashlib.sha256(b"{}\n").hexdigest()
        assert tree.names("hw/versions") == ["v1"]
        assert (tree.kind("hw/versions/v1"), tree.kind("hw/versions/v1/manifest.json")) == ("folder", "file")
        assert tree.kind("hw/versions/v2") is None
        with pytest.raises(FileNotFoundError):
            tree.read("hw/versions/v2/manifest.json", 10)


def test_legacy_tree_refuses_a_file_where_a_folder_lies(tmp_path: Path) -> None:
    """A file at hw/versions/v1, where a version folder belongs, is refused as storage.path_refused on every
    read below it, not passed on as an OS error the readers report as unbuilt or unreadable (S18 review)."""
    versions = tmp_path / "hw" / "versions"
    versions.mkdir(parents=True)
    (versions / "v1").write_bytes(b"not a folder\n")
    with legacy_tree(ProjectLayout(tmp_path, legacy_record=True)) as tree:
        assert tree is not None
        reads = (
            lambda: tree.read("hw/versions/v1/manifest.json", 10),
            lambda: tree.sha256("hw/versions/v1/manifest.json"),
            lambda: tree.kind("hw/versions/v1/manifest.json"),
            lambda: tree.names("hw/versions/v1"),
        )
        for read in reads:
            with pytest.raises(LegacyPathRefusedError) as refused:
                read()
            assert refused.value.finding.code == PATH_REFUSED


def test_legacy_tree_with_no_hw_reads_nothing(tmp_path: Path) -> None:
    with legacy_tree(ProjectLayout(tmp_path, legacy_record=True)) as tree:
        assert tree is not None
        assert tree.kind("hw/versions") is None
        with pytest.raises(FileNotFoundError):
            tree.names("hw/versions")


@pytest.mark.parametrize("linked", ["file", "folder", "root"])
def test_legacy_tree_refuses_a_link_in_the_prototype_tree(tmp_path: Path, linked: str) -> None:
    """A link on the path whose target leaves hw/, even for a file inside the project, and a linked hw/ itself whose
    target leaves the project, are refused with storage.path_refused before a byte is read (bhn-kumu, T006)."""
    project = tmp_path / "project"
    hw = project / "hw"
    (hw / "checks" / "v1").mkdir(parents=True)
    (hw / "checks" / "v1" / "result.json").write_text("{}\n", encoding="utf-8")
    (project / "outside").mkdir()
    (project / "outside" / "result.json").write_text("{}\n", encoding="utf-8")
    if linked == "file":
        (hw / "checks" / "v1" / "linked.json").symlink_to(project / "outside" / "result.json")
        target = "hw/checks/v1/linked.json"
    elif linked == "folder":
        (hw / "checks" / "v2").symlink_to(project / "outside", target_is_directory=True)
        target = "hw/checks/v2/result.json"
    else:
        hw.rename(tmp_path / "real-hw")
        hw.symlink_to(tmp_path / "real-hw", target_is_directory=True)
        target = "hw/checks/v1/result.json"
    with legacy_tree(ProjectLayout(project, legacy_record=True)) as tree:
        assert tree is not None
        for read in (lambda: tree.read(target, 100), lambda: tree.kind(target), lambda: tree.sha256(target)):
            with pytest.raises(LegacyPathRefusedError) as refused:
                read()
            assert refused.value.finding.code == PATH_REFUSED


@pytest.mark.parametrize("linked", ["file", "folder"])
def test_legacy_tree_reads_a_link_whose_target_stays_inside_hw(tmp_path: Path, linked: str) -> None:
    """A link on the path whose target stays inside hw/ is read at that target, through the legacy root (T006)."""
    hw = tmp_path / "hw"
    (hw / "checks" / "v1").mkdir(parents=True)
    (hw / "checks" / "v1" / "result.json").write_text("{}\n", encoding="utf-8")
    if linked == "file":
        (hw / "checks" / "v1" / "linked.json").symlink_to(hw / "checks" / "v1" / "result.json")
        target = "hw/checks/v1/linked.json"
    else:
        (hw / "checks" / "v2").symlink_to(hw / "checks" / "v1", target_is_directory=True)
        target = "hw/checks/v2/result.json"
    with legacy_tree(ProjectLayout(tmp_path, legacy_record=True)) as tree:
        assert tree is not None
        assert tree.read(target, 100) == b"{}\n"
        assert tree.kind(target) == "file"
        assert tree.sha256(target) == hashlib.sha256(b"{}\n").hexdigest()
        assert tree.names("hw/checks/v2" if linked == "folder" else "hw/checks/v1")


@pytest.mark.parametrize(
    "malformed",
    [
        "hw/versions//v1/manifest.json",
        "hw/versions/./v1/manifest.json",
        "hw/checks/../versions/v1/manifest.json",
    ],
)
def test_legacy_tree_refuses_a_malformed_path_without_resolving_it(tmp_path: Path, malformed: str) -> None:
    """A path with an empty, `.` or `..` part is refused with storage.path_refused (FR-063), never normalised
    and read at the file it would name."""
    (tmp_path / "hw" / "versions" / "v1").mkdir(parents=True)
    (tmp_path / "hw" / "checks").mkdir()
    (tmp_path / "hw" / "versions" / "v1" / "manifest.json").write_text("{}\n", encoding="utf-8")
    with legacy_tree(ProjectLayout(tmp_path, legacy_record=True)) as tree:
        assert tree is not None
        for read in (
            lambda: tree.read(malformed, 100),
            lambda: tree.kind(malformed),
            lambda: tree.sha256(malformed),
        ):
            with pytest.raises(LegacyPathRefusedError) as refused:
                read()
            assert refused.value.finding.code == PATH_REFUSED


# The storage contract page, docs/contract/storage.md, for maintainers.
_STORAGE_DOC = CHECKOUT / "docs" / "contract" / "storage.md"

# Each member that names a `.benchhand/` path, and the path as docs/contract/storage.md lists it, with its
# placeholders in place of the samples of _SAMPLE_ARGUMENTS.
_DOCUMENTED_MACHINE_PATHS: dict[str, set[str]] = {
    "machine": {".benchhand"},
    "managed_gitignore": {".benchhand/.gitignore"},
    "managed_gitattributes": {".benchhand/.gitattributes"},
    "managed_files": {".benchhand/.gitignore", ".benchhand/.gitattributes"},
    "lock": {".benchhand/lock"},
    "state_database": {".benchhand/state.sqlite"},
    "sealed_root": {".benchhand/sealed"},
    "sealed": {".benchhand/sealed/<kind>"},
    "sealed_version": {".benchhand/sealed/versions/<V>"},
    "label_claim": {".benchhand/sealed/versions/<V>.<sha12>.claim.json"},
    "objects": {".benchhand/objects"},
    "object_files": {".benchhand/objects/sha256"},
    "object_file": {".benchhand/objects/sha256/<sha256>"},
    "object_pins": {".benchhand/objects/pins"},
    "object_pin": {".benchhand/objects/pins/<holder>/<sha256>"},
    "staging": {".benchhand/staging"},
    "staged_build": {".benchhand/staging/<job-id>"},
    "staged_build_manifest": {".benchhand/staging/<job-id>/build.json"},
    "staged_results": {".benchhand/staging/<job-id>/results"},
    "taken_results": {".benchhand/staging/<job-id>/results.taken"},
    "seal_intent": {".benchhand/staging/<job-id>/seal.json"},
    "removing_build": {".benchhand/staging/.removing-<job-id>"},
    "seal_assembly": {".benchhand/staging/.seal-<pid>-<identity>"},
    "work": {".benchhand/work/<unit>"},
    "exports": {".benchhand/exports"},
    "export": {".benchhand/exports/<V>"},
    "staged_export": {".benchhand/exports/<job-id>"},
    "logs": {".benchhand/logs"},
    "audit_logs": {".benchhand/logs/audit"},
    "job_logs": {".benchhand/logs/jobs"},
    "rules": {".benchhand/rules"},
    "flow": {".benchhand/flow"},
    "jobs": {".benchhand/jobs"},
    "job_fence": {".benchhand/jobs/<job-id>.fence"},
}

# Each sample of _SAMPLE_ARGUMENTS as it appears in a path, and its placeholder; longest first.
_PLACEHOLDERS = (
    (_DIGEST, "<sha256>"),
    (_DIGEST[:12], "<sha12>"),
    ("pins/4242-start-77", "pins/<holder>"),
    (".seal-4242-start-77", ".seal-<pid>-<identity>"),
    ("job-1", "<job-id>"),
    ("v3", "<V>"),
    ("bracket", "<unit>"),
)


def _with_placeholders(name: str, path: Path, root: Path) -> str:
    shown = path.relative_to(root).as_posix()
    if name == "sealed":
        # The basename is a bundle kind, directly under the sealed root: a wrong folder under the right parent fails.
        assert path == root / ".benchhand" / "sealed" / BundleKind(path.name).value, path
        return ".benchhand/sealed/<kind>"
    for sample, placeholder in _PLACEHOLDERS:
        shown = shown.replace(sample, placeholder)
    return shown


_PATH_TABLE_HEADING = "## Every path under `.benchhand/`"
_PATH_ROW = re.compile(r"\| `([^`]+)` \| (.*) \|")


def _path_table_rows(doc: str) -> dict[str, str]:
    """The first table under the path heading of the page: each row's path, without a trailing slash, and the rest of
    the row."""
    lines = doc.split(_PATH_TABLE_HEADING, 1)[1].splitlines()
    rows: dict[str, str] = {}
    started = False
    for line in lines:
        if line.startswith("|"):
            started = True
            if match := _PATH_ROW.fullmatch(line):
                rows[match[1].rstrip("/")] = match[2]
        elif started:
            break
    return rows


def test_the_storage_doc_lists_every_machine_path_of_the_layout() -> None:
    """docs/contract/storage.md lists every `.benchhand/` path that ProjectLayout names, so a new path can't land
    without its row, and names every bundle kind."""
    layout = ProjectLayout(Path("/project"), legacy_record=True)
    named = {
        name: {
            _with_placeholders(name, path, layout.root)
            for path in paths
            if path.is_relative_to(layout.machine)
        }
        for name, paths in _every_path(layout).items()
    }
    assert {name: shown for name, shown in named.items() if shown} == _DOCUMENTED_MACHINE_PATHS
    rows = _path_table_rows(_STORAGE_DOC.read_text(encoding="utf-8"))
    documented = {path for paths in _DOCUMENTED_MACHINE_PATHS.values() for path in paths}
    assert set(rows) - documented == set(), (
        "the path table of docs/contract/storage.md lists a path that no member names"
    )
    assert documented - set(rows) == set(), (
        "the path table of docs/contract/storage.md lacks a path of the layout"
    )
    kinds = [
        "versions",
        "checks",
        "analysis",
        "motion",
        "drawings",
        "renders",
        "captures",
        "concept",
        "docsets",
    ]
    assert sorted(BundleKind.__members__) == sorted(kinds)
    assert [kind for kind in kinds if f"`{kind}`" not in rows[".benchhand/sealed/<kind>"]] == []
