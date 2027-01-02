# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.compose`` on a saved, built, attached and approved lamp: the handover zip, its recipient's view, and
what it is composed from (design-v8.7 §5 Release, step 3; §10; C-07; bead bhn-hdcaj.6, M4.6).

Each case saves a copy of ``tests/fixtures/lamp-fdm`` (or ``lamp-cnc-link``) in the folder ``lamp-fdm`` of a
repository, builds it on the in-process kernel of ``kernel/test_attach.py``, attaches it, prepares and approves it
with the real :func:`~benchhand_core.release.view.prepare` and :func:`~benchhand_core.release.approve.approve`, then
runs the real :func:`~benchhand_core.release.compose.compose` and reads the zip, the refs and the tag back. ``HOME``
points at an empty folder, so git reads no signing key of the machine's user and the tag is unsigned. On main,
``benchhand_core.release.compose`` doesn't exist."""

from __future__ import annotations

import functools
import hashlib
import io
import os
import shutil
import tracemalloc
import zipfile
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.release.view_schema import ReleaseWaiver
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from benchhand_contracts.models.store.release_tag_schema import ReleaseTagMessage
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import ATTACHED, AttachedBuild, build_ref
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.release import archive as archiving
from benchhand_core.release.approve import Approved, approve
from benchhand_core.release.compose import Composed, compose
from benchhand_core.release.pending import pending_ref
from benchhand_core.release.view import Prepared, prepare
from git_support import CHECKOUT, git
from kernel.test_attach import _attached, _build, whole_build
from kernel.test_build_document import DOCUMENT, FakeFreeCAD
from kernel.test_build_imported import _imported_part_toml, _step_bytes
from kernel.test_build_lock import Launching
from project.save_support import World, saved, world

from release.test_release import _approval, _code, _waivers
from release.test_release import _volume as _stand_in_volume

FOLDER = "lamp-fdm"
_CNC = CHECKOUT / "tests" / "fixtures" / "lamp-cnc-link"
_CNC_VOLUMES = {"LMP-0003": 51111.0}
"""The volume in mm³ the stand-in kernel's record gives the CNC link's upper link: at aluminium's 2.70 g/cm³ its 138 g
target, so ``mass_target`` passes for it. :func:`~release.test_release._volume` sets the lamp's other parts at their
targets the same way."""


def _volume(pn: str, record: dict[str, Any]) -> None:
    _stand_in_volume(pn, record)
    if pn in _CNC_VOLUMES:
        record["metrics"]["volume_mm3"] = _CNC_VOLUMES[pn]


@pytest.fixture(autouse=True)
def no_signing_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads the configuration of an empty home, so no signing key of the machine's user is found."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))


def built(
    tmp_path: Path,
    edit: Callable[[Path], None] | None = None,
    source: Path | None = None,
    subfolder: str | None = FOLDER,
) -> tuple[World, str]:
    """A saved, built and attached copy of the lamp (or ``source``) in ``<repo>/lamp-fdm``, or at the repository's
    root with ``subfolder=None``."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    project = world(tmp_path, lamp=source is None, source=source, subfolder=subfolder)
    if edit is not None:
        edit(project.folder)
    version = saved(project.save("the lamp")).version
    _attached(project, _build(project, version, Launching(tamper=_volume)))
    return project, version


def prepared(project: World, version: str) -> Prepared:
    found = prepare(project.open(), version)
    assert isinstance(found, Prepared), found
    return found


def approved(project: World, version: str, **changed: object) -> Approved:
    found = approve(project.open(), _approval(prepared(project, version), **changed))
    assert isinstance(found, Approved), found
    return found


def composed(project: World, version: str) -> Composed:
    found = compose(project.open(), version)
    assert isinstance(found, Composed), found
    return found


def repo_of(project: World) -> pygit2.Repository:
    return pygit2.Repository(str(project.root))


def tag_message(project: World, ref: str) -> ReleaseTagMessage:
    tag = repo_of(project)[repo_of(project).references[ref].target]
    assert isinstance(tag, pygit2.Tag)
    return ReleaseTagMessage.model_validate_json(tag.message.split("\n", 1)[0])


def exports(project: World) -> dict[str, str]:
    folder = project.folder / "exports"
    if not folder.exists():
        return {}
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.iterdir())}


def entries(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str]:
    return built(tmp_path)


def _links(html: str) -> list[str]:
    """Every ``href`` and ``src`` of the page."""
    found: list[str] = []

    class _Links(HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            found.extend(value for name, value in attrs if name in ("href", "src") and value)

    _Links().feed(html)
    return found


def _relative(link: str) -> bool:
    return not link.startswith(("#", "data:", "blob:", "about:", "javascript:"))


def test_the_recipient_extracts_the_lamp_s_zip_to_a_path_with_spaces_and_finds_every_entry_and_link(
    lamp: tuple[World, str], tmp_path: Path
) -> None:
    """The §10 recipient test, the part a test can do: extracted with no benchhand, MCP or kernel, under a path with
    spaces, the zip holds exactly the manifest's entries, ``manifest.json`` and ``okh.toml``, each with its sha256 and size, the
    report, PDF and viewer open as files, and every link of each page names a file of the zip, never the network."""
    project, version = lamp
    stored = approved(project, version)
    found = composed(project, version)
    data = (project.folder / found.zip).read_bytes()
    recipient = tmp_path / "the recipient" / "lamp release (as sent)"
    recipient.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(recipient)

    manifest_bytes = (recipient / "manifest.json").read_bytes()
    assert hashlib.sha256(manifest_bytes).hexdigest() == stored.manifest_sha256
    manifest = ReleaseManifest.model_validate_json(manifest_bytes)
    files = {str(path.relative_to(recipient)) for path in recipient.rglob("*") if path.is_file()}
    assert files == {entry.path for entry in manifest.entries} | {"manifest.json", "okh.toml"}
    for entry in manifest.entries:
        held = (recipient / entry.path).read_bytes()
        assert (hashlib.sha256(held).hexdigest(), len(held)) == (entry.sha256, entry.size), entry.path
    assert {"index.html", "report.pdf", "viewer.html", "bom.csv", "step/product.step"} <= files
    assert (recipient / "report.pdf").read_bytes().startswith(b"%PDF-")
    for page in sorted(path for path in files if path.endswith(".html")):
        links = _links((recipient / page).read_text(encoding="utf-8"))
        assert not [link for link in links if "://" in link or link.startswith("//")], page
        for link in filter(_relative, links):
            target = (recipient / page).parent / link.split("#", 1)[0].split("?", 1)[0]
            assert target.resolve().is_relative_to(recipient.resolve()) and target.exists(), (page, link)
    assert manifest.approval.by == "Sjors" and manifest.waivers


def test_the_zip_is_sorted_dated_1980_with_mode_0644_deflated_and_named_by_its_release_tag(
    lamp: tuple[World, str],
) -> None:
    """§5 Release, steps 3 and 4: the entries are sorted by path, each dated 1980-01-01 00:00 with mode 0644 and
    deflated; the zip is ``exports/<project>-<pfx><semver>-<sha8>.zip``; the release tag targets the build commit and
    its message holds the stored approval and the zip's name and sha256; the pending ref is gone, and an open reports
    nothing pending."""
    project, version = lamp
    stored = approved(project, version)
    found = composed(project, version)

    data = (project.folder / found.zip).read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    assert found.zip == f"exports/{FOLDER}-v{version}-{sha256[:8]}.zip" and found.zip_sha256 == sha256
    assert exports(project) == {Path(found.zip).name: sha256}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
    assert [info.filename for info in infos] == sorted(info.filename for info in infos)
    assert {(info.date_time, info.external_attr >> 16, info.compress_type) for info in infos} == {
        ((1980, 1, 1, 0, 0, 0), 0o100644, zipfile.ZIP_DEFLATED)
    }
    assert (found.release_tag, found.signed) == (f"refs/tags/release/v{version}", False)
    assert [each.code for each in found.findings] == ["release.unsigned"]
    repo = repo_of(project)
    tag = repo[repo.references[found.release_tag].target]
    assert isinstance(tag, pygit2.Tag) and tag.id == found.tag_object
    opened = project.open()
    assert str(tag.target) == str(
        repo.references[build_ref(opened.project_id, stored.approval.version_commit)].target
    )
    message = tag_message(project, found.release_tag)
    assert (message.zip.name, message.zip.sha256) == (Path(found.zip).name, sha256)
    assert message.approval == stored.approval
    assert repo.references.get(pending_ref(opened.project_id, version)) is None
    assert not [each for each in opened.findings if each.code.startswith("release.")]


def _clone(project: World, tmp_path: Path) -> World:
    """A second clone of the repository with its tags and benchhand's refs, and no machine library, cache or large
    files: nothing that isn't in git."""
    root = tmp_path / "second clone"
    git(tmp_path, "clone", "-q", "--no-local", str(project.root), str(root))
    git(root, "fetch", "-q", "origin", "+refs/benchhand/*:refs/benchhand/*", "+refs/tags/*:refs/tags/*")
    return _adopted(World(root, root / FOLDER, tmp_path / "no library"))


def _adopted(found: World) -> World:
    """``found`` after its first open, which confirms that the repository above the project folder holds it."""
    opened = open_project(found.folder, adopt_repository=True)
    assert isinstance(opened, Opened), opened
    return found


def test_a_release_after_deleting_the_cache_and_one_from_a_second_clone_give_the_same_entries_and_manifest(
    lamp: tuple[World, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§10 (RC-8): every byte comes from the kept build. With ``.benchhand/cache/`` and the part cache deleted, and
    from a second clone with no machine library, the same approval record gives the same payload entries, each with
    its sha256, and the same ``manifest.json``."""
    project, version = lamp
    approved(project, version)
    clone = _clone(project, tmp_path)
    shutil.rmtree(project.folder / ".benchhand" / "cache", ignore_errors=True)
    store = find_store(project.folder)
    assert not isinstance(store, Finding) and store is not None
    shutil.rmtree(project_store_dir(store, project.open().project_id) / "part-cache", ignore_errors=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no library"))

    here = entries((project.folder / composed(project, version).zip).read_bytes())
    there = entries((clone.folder / composed(clone, version).zip).read_bytes())

    digests = {path: hashlib.sha256(data).hexdigest() for path, data in here.items()}
    assert digests == {path: hashlib.sha256(data).hexdigest() for path, data in there.items()}
    assert here["manifest.json"] == there["manifest.json"]
    assert not (clone.folder / ".benchhand" / "cache").exists()


def test_a_missing_large_output_is_release_missing_output_naming_it_and_nothing_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§5 Release, step 3: with the large-file threshold lowered, an approved release whose large output was removed
    from ``<C>/large/`` gives ``release.missing_output`` naming its zip entry; no zip, no tag, and the approval stays
    pending."""
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    project, version = built(tmp_path)
    stored = approved(project, version)
    opened = project.open()
    store = find_store(project.folder)
    assert not isinstance(store, Finding) and store is not None
    large = project_store_dir(store, opened.project_id) / "large"
    viewer = next(entry for entry in stored.approval.payload if entry.path == "viewer.html")
    assert viewer.size >= 4096
    (large / viewer.sha256).unlink()

    found = compose(project.open(), version)

    assert _code(found) == "release.missing_output"
    assert isinstance(found, Finding) and found.subject == "viewer.html" and found.path == "viewer.html"
    assert exports(project) == {}
    repo = repo_of(project)
    assert not [name for name in repo.references if name.startswith("refs/tags/release/")]
    assert str(repo.references[pending_ref(opened.project_id, version)].target) == str(stored.commit)


def test_lamp_cnc_link_is_refused_until_its_unsupported_parts_are_waived(tmp_path: Path) -> None:
    """``lamp-cnc-link``'s CNC link has no process plugin, so its process checks are ``unknown`` with
    ``process.unsupported``: the release is blocked until a waiver names each, and then it composes."""
    project, version = built(tmp_path, source=_CNC)
    view = prepared(project, version)
    unsupported = [pair for pair in view.view.waivable if "process.unsupported" in pair.reasons]
    assert unsupported and {pair.subject for pair in unsupported} == {"LMP-0003"}
    others = [waiver for waiver in _waivers(view) if "process.unsupported" not in _reasons(view, waiver)]

    refused = approve(project.open(), _approval(view, waivers=others))

    assert _code(refused) == "release.blocked"
    assert isinstance(refused, Finding) and unsupported[0].check in refused.message
    assert _code(compose(project.open(), version)) == "release.not_approved"
    assert exports(project) == {}
    approve_all = approve(project.open(), _approval(view))
    assert isinstance(approve_all, Approved)
    assert composed(project, version).zip.startswith("exports/")


def _reasons(view: Prepared, waiver: ReleaseWaiver) -> list[str]:
    return next(
        pair.reasons
        for pair in view.view.waivable
        if (pair.check, pair.subject) == (waiver.check, waiver.subject)
    )


def test_a_release_composed_in_a_linked_worktree_holds_the_large_output_of_a_build_attached_in_the_main_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two worktrees [C-07]: with the large-file threshold lowered, a build attached in worktree A keeps its large
    outputs in ``<C>/large/``, which every worktree shares. A release prepared, approved and composed in linked
    worktree B holds each large output with its manifest digest."""
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    project, version = built(tmp_path)
    linked = tmp_path / "worktree b"
    git(project.root, "worktree", "add", "-q", "--detach", str(linked))
    other = _adopted(World(linked, linked / FOLDER, project.library))

    approved(other, version)
    found = composed(other, version)

    held = entries((other.folder / found.zip).read_bytes())
    manifest = ReleaseManifest.model_validate_json(held["manifest.json"])
    large = [
        entry for entry in manifest.entries if entry.size >= 4096 and not entry.path.startswith("source/")
    ]
    assert large
    for entry in large:
        assert hashlib.sha256(held[entry.path]).hexdigest() == entry.sha256
    assert exports(project) == {}


def test_an_exports_folder_that_is_a_link_is_refused_and_nothing_is_written_through_it(
    lamp: tuple[World, str], tmp_path: Path
) -> None:
    """``exports/`` is opened with no link followed: one that is a link to a folder outside the project gives
    ``release.exports_unusable``, the folder it names stays empty, and nothing is tagged."""
    project, version = lamp
    approved(project, version)
    outside = tmp_path / "outside"
    outside.mkdir()
    (project.folder / "exports").symlink_to(outside)

    found = compose(project.open(), version)

    assert _code(found) == "release.exports_unusable"
    assert list(outside.iterdir()) == []
    assert not [name for name in repo_of(project).references if name.startswith("refs/tags/release/")]


def test_an_executable_source_file_save_captured_is_composed_with_the_zip_s_mode_0644(tmp_path: Path) -> None:
    """PR #1426 review r1, P2: save captures an executable file as an executable blob, and the payload plans it, so
    compose takes it as source; its zip entry keeps the specified mode 0644."""
    script = "parts/LMP-0001/model.py"
    project, version = built(tmp_path, edit=lambda folder: (folder / script).chmod(0o755))
    version_tree = repo_of(project).revparse_single(f"refs/tags/v{version}").peel(pygit2.Commit).tree
    assert version_tree[f"{FOLDER}/{script}"].filemode == pygit2.enums.FileMode.BLOB_EXECUTABLE
    approved(project, version)

    found = composed(project, version)

    with zipfile.ZipFile(project.folder / found.zip) as archive:
        info = archive.getinfo(f"source/{script}")
        held = archive.read(info)
    assert info.external_attr >> 16 == 0o100644
    assert held == (project.folder / script).read_bytes()


def test_a_file_named_like_a_temporary_zip_that_compose_did_not_make_survives_a_compose(
    lamp: tuple[World, str],
) -> None:
    """PR #1426 delta review, P0: compose removes only the temporary file its own run made. A file or link in
    ``exports/`` named ``.release-<hex>.zip.tmp`` that it didn't make, which may be the user's, keeps its bytes."""
    project, version = lamp
    approved(project, version)
    folder = project.folder / "exports"
    folder.mkdir()
    users = folder / ".release-0123456789abcdef.zip.tmp"
    users.write_bytes(b"the user's own file\n")
    other = folder / ".release-notes.zip.tmp"
    other.write_bytes(b"more of the user's own\n")
    link = folder / ".release-fedcba9876543210.zip.tmp"
    link.symlink_to(other)

    found = composed(project, version)

    assert users.read_bytes() == b"the user's own file\n"
    assert other.read_bytes() == b"more of the user's own\n" and link.is_symlink()
    assert sorted(path.name for path in folder.iterdir()) == sorted(
        [Path(found.zip).name, users.name, other.name, link.name]
    )


def test_a_file_at_the_zip_s_name_is_read_no_further_than_the_new_zip_s_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1426 review r1, P2: a name that something holds already is compared within the new zip's size, so a large
    file there is a conflict without being read to its end."""
    entry = ("a.txt", lambda: b"the entry\n")
    first = archiving.publish_zip(tmp_path, "stem", [entry])
    held = tmp_path / "exports" / first.name
    size = held.stat().st_size
    held.write_bytes(held.read_bytes() + b"\0" * (8 << 20))
    read: list[int] = []
    reading = os.read

    def counted(fd: int, count: int) -> bytes:
        chunk = reading(fd, count)
        read.append(len(chunk))
        return chunk

    monkeypatch.setattr(archiving.os, "read", counted)

    with pytest.raises(archiving.ZipConflict):
        archiving.publish_zip(tmp_path, "stem", [entry])

    # the new zip's own digest, and at most its size plus one of the file there
    assert sum(read) <= 2 * (size + 1)


def test_the_zip_holds_one_entry_s_bytes_at_a_time(tmp_path: Path) -> None:
    """PR #1426 review r1, P2: each entry's bytes are loaded only as the zip writes it and dropped after, so the
    peak memory of a zip of eight 4 MiB entries stays under two entries."""
    size = 4 << 20
    entries = [(f"entry-{each}.bin", functools.partial(os.urandom, size)) for each in range(8)]
    tracemalloc.start()
    try:
        archiving.publish_zip(tmp_path, "stem", entries)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 2 * size


# ---- the FreeCAD document in the handover (design-v8.7 §§10, 22; M4.21) -----------------------------------------
_FCSTD = "cad/lamp-fdm.FCStd"
_FREECAD_GONE = "FreeCAD can't be located: a host without FreeCAD"
_IMPORTED = "parts/LMP-0003/part.step"


def documented(project: World, freecad: FakeFreeCAD | None = None) -> tuple[str, AttachedBuild]:
    """``project`` saved, built with its FreeCAD document through ``freecad`` (a credited one by default) and
    attached whole: the version and its attached build."""
    version = saved(project.save("the lamp"))
    done = whole_build(project, version.version, freecad, tamper=_volume)
    assert _attached(project, done).outcome == ATTACHED, done.findings
    store = find_store(project.folder)
    assert isinstance(store, Store), store
    build = attaching.attached_build(store, project.open().project_id, version.version_commit)
    assert isinstance(build, AttachedBuild), build
    return version.version, build


def _released(project: World, version: str) -> tuple[ReleaseManifest, dict[str, bytes]]:
    """The release of ``version`` approved with every waiver it needs and composed: its zip's manifest and entries."""
    approved(project, version)
    found = entries((project.folder / composed(project, version).zip).read_bytes())
    return ReleaseManifest.model_validate_json(found["manifest.json"]), found


def test_a_waived_release_holds_the_builds_freecad_document_with_the_builds_digest(tmp_path: Path) -> None:
    """The attached build holds ``cad/lamp-fdm.FCStd``; the release's zip holds those bytes, and its manifest lists
    the entry with the build's digest."""
    project = world(tmp_path, lamp=True, subfolder=FOLDER)
    version, build = documented(project)

    manifest, found = _released(project, version)

    assert found[_FCSTD] == DOCUMENT
    assert build.outputs[_FCSTD] == hashlib.sha256(DOCUMENT).hexdigest()
    (entry,) = [each for each in manifest.entries if each.path == _FCSTD]
    assert (entry.sha256, entry.size) == (build.outputs[_FCSTD], len(DOCUMENT))


def test_with_no_freecad_the_release_is_refused_until_cad_document_is_waived_and_its_zip_has_no_cad_folder(
    tmp_path: Path,
) -> None:
    """Design-v8.7 §22, No FreeCAD: the build plans no document, so ``release.prepare`` lists ``cad.document`` on the
    project as needing a waiver for ``fcstd.freecad_missing``. An approval without that waiver is
    ``release.blocked``; with it, the release composes, ``manifest.json`` lists the waiver and the zip has no
    ``cad/``."""
    project = world(tmp_path, lamp=True, subfolder=FOLDER)
    version, build = documented(project, FakeFreeCAD(missing=_FREECAD_GONE))
    assert _FCSTD not in build.outputs
    view = prepared(project, version)
    (document,) = [pair for pair in view.view.waivable if pair.check == "cad.document"]
    assert (document.subject, document.reasons) == ("project", ["fcstd.freecad_missing"])
    others = [waiver for waiver in _waivers(view) if waiver.check != "cad.document"]

    refused = approve(project.open(), _approval(view, waivers=others))

    assert _code(refused) == "release.blocked"
    assert isinstance(refused, Finding) and "cad.document" in refused.message
    manifest, found = _released(project, version)
    (waived,) = [each for each in manifest.waivers if each.check == "cad.document"]
    assert (waived.subject, waived.reason) == ("project", "accepted for the bench prototype: cad.document")
    assert not [path for path in found if path.startswith("cad/")]


def _private(folder: Path) -> None:
    """``lamp-fdm-private``: LMP-0003 imported as a STEP that ``[source] no_redistribute`` matches (O27)."""
    part = folder / "parts" / "LMP-0003"
    (part / "model.py").unlink()
    (part / "part.step").write_bytes(_step_bytes("LMP-0003"))
    toml = part / "part.toml"
    toml.write_text(_imported_part_toml(toml.read_text(encoding="utf-8")), encoding="utf-8")
    settings = folder / "benchhand.toml"
    settings.write_text(settings.read_text() + f'\n[source]\nno_redistribute = ["{_IMPORTED}"]\n')


def test_an_existing_parts_step_kept_out_of_source_still_ships_its_solid_in_the_freecad_document(
    tmp_path: Path,
) -> None:
    """O27 (c): on ``lamp-fdm-private`` the zip's ``source/`` leaves LMP-0003's STEP out, and the release holds the
    build's document, whose scene sent LMP-0003 with the build's STEP of its imported geometry. The solid read back
    from a real FreeCAD document is ``providers/freecad``'s ``wheel`` test."""
    project = world(tmp_path, lamp=True, subfolder=FOLDER)
    _private(project.folder)
    freecad = FakeFreeCAD()
    version, build = documented(project, freecad)

    manifest, found = _released(project, version)

    assert f"source/{_IMPORTED}" not in found
    assert f"source/{_IMPORTED}" not in {each.path for each in manifest.entries}
    assert hashlib.sha256(found[_FCSTD]).hexdigest() == build.outputs[_FCSTD]
    ((_, scene),) = freecad.asked
    (part,) = [each for each in scene.parts if each.pn == "LMP-0003"]
    assert part.supply.value == "existing"
    assert Path(part.step).parts[-5:] == ("kernel", "cadquery", "parts", "LMP-0003", "part.step")
