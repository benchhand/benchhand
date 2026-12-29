# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.verify`` on a v8 project: a released lamp's version, kept build and release verified against what they
claim, and each claim caught when it is tampered with (design-v8.7 §5 Verify and Reproduce, §9 Binding; bead
bhn-hdcaj.7, M4.7).

The lamp is saved, built on the in-process kernel of ``kernel/test_attach.py``, attached, approved and composed
once per module, as ``test_release_compose`` does, and each case verifies a copy of its repository, so a case's
tampering reaches no other case. The verification is the real
:func:`~benchhand_core.release.verify.verify_version`, or ``version.verify`` through the shipped registry, wiring and
chain, the call ``benchhand verify`` makes. On main, ``benchhand_core.release.verify`` doesn't exist."""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import zipfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.kernel.attach import build_ref
from benchhand_core.kernel.part_cache import PartCache, evict
from benchhand_core.middleware import CallContext, Envelope, OneShotSession, Surface, build_chain
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project.store import Store, find_store
from benchhand_core.release import archive as archiving
from benchhand_core.release.tag import tag_message as release_message
from benchhand_core.release.verify import ReleaseZip, Verified, verify_version
from git_support import git
from kernel.test_attach import _attached, _build
from project.save_support import World, saved, world
from storage.test_version_verify_tool import FLAGS_FILE, _RunInputs

from release.test_release_compose import (
    FOLDER,
    approved,
    built,
    composed,
    exports,
    repo_of,
    tag_message,
)
from release.test_release_compose import no_signing_key as no_signing_key
from release.test_release_tag import _kill_compose_at

_ALL_PASS = {
    "manifest": "pass",
    "machines": "pass",
    "build": "pass",
    "reuse": "pass",
    "release_tag": "pass",
    "zip": "pass",
    "entries": "pass",
}
_VERSION_DIR = f"{FOLDER}/.benchhand/version"


def _home(patch: pytest.MonkeyPatch, home: Path) -> None:
    patch.setenv("HOME", str(home))
    patch.setenv("XDG_CONFIG_HOME", str(home / ".config"))


@pytest.fixture(scope="module")
def released(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[World, str]]:
    """The lamp saved, built, attached, approved and composed once: its release tag names its zip in exports/."""
    with pytest.MonkeyPatch.context() as patch:
        _home(patch, tmp_path_factory.mktemp("home"))
        project, version = built(tmp_path_factory.mktemp("released"))
        approved(project, version)
        composed(project, version)
        yield project, version


@pytest.fixture
def lamp(released: tuple[World, str], tmp_path: Path) -> tuple[World, str]:
    """A copy of the released lamp's repository, for a case to tamper with."""
    project, version = released
    root = tmp_path / "repo"
    shutil.copytree(project.root, root, symlinks=True)
    return World(root, root / FOLDER, project.library), version


def _verified(project: World, version: str | None = None, *, recompose: bool = False) -> Verified:
    found = verify_version(project.open(), version, recompose=recompose)
    assert isinstance(found, Verified), found
    return found


def _rows(verified: Verified) -> dict[str, str]:
    return {each.check: each.verdict for each in verified.checks}


def _codes(verified: Verified) -> list[tuple[str, str]]:
    return [(each.code, each.severity.value) for each in verified.findings]


def _release_ref(version: str) -> str:
    return f"refs/tags/release/v{version}"


def _with_blob(repo: pygit2.Repository, tree: pygit2.Tree, path: str, data: bytes) -> pygit2.Oid:
    """``tree`` with the blob at ``path`` replaced by ``data``."""
    head, _, rest = path.partition("/")
    builder = repo.TreeBuilder(tree)
    if rest:
        inner = _with_blob(repo, repo[tree[head].id].peel(pygit2.Tree), rest, data)
        builder.insert(head, inner, pygit2.enums.FileMode.TREE)
    else:
        builder.insert(head, repo.create_blob(data), pygit2.enums.FileMode.BLOB)
    return builder.write()


def _blob(repo: pygit2.Repository, tree: pygit2.Tree, path: str) -> bytes:
    return repo[tree[path].id].peel(pygit2.Blob).data


def _retag_version(project: World, version: str, path: str, edit: Callable[[bytes], bytes]) -> None:
    """Point the version tag at a copy of its commit whose file ``path`` is ``edit`` of its bytes, with the same
    tag message, as a hand-made tag would."""
    repo = repo_of(project)
    ref = repo.references[f"refs/tags/v{version}"]
    tag = repo[ref.target]
    assert isinstance(tag, pygit2.Tag)
    commit = tag.peel(pygit2.Commit)
    tree = _with_blob(repo, commit.tree, path, edit(_blob(repo, commit.tree, path)))
    copy = repo.create_commit(None, commit.author, commit.committer, commit.message, tree, commit.parent_ids)
    ref.delete()
    repo.create_tag(f"v{version}", copy, pygit2.enums.ObjectType.COMMIT, tag.tagger, tag.message)


def _rebuild(
    project: World, version: str, edit: Callable[[pygit2.Repository, pygit2.Tree], pygit2.Oid]
) -> None:
    """Point the version's build ref at a copy of its build commit with the tree ``edit`` gives."""
    repo = repo_of(project)
    commit = repo.references[f"refs/tags/v{version}"].peel(pygit2.Commit).id
    ref = repo.references[build_ref(project.open().project_id, commit)]
    build = repo[ref.target].peel(pygit2.Commit)
    tree = edit(repo, build.tree)
    ref.set_target(
        repo.create_commit(None, build.author, build.committer, build.message, tree, build.parent_ids)
    )


def _source_digest_zeroed(data: bytes) -> bytes:
    document = json.loads(data)
    first = sorted(document["source"])[0]
    document["source"][first] = "0" * 64
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def test_a_released_version_passes_every_check_and_its_zip_matches_its_tag_s_zip_sha256(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    message = tag_message(project, _release_ref(version))

    found = _verified(project, version)

    assert _rows(found) == _ALL_PASS
    assert found.findings == ()
    assert found.zip == ReleaseZip(message.zip.name, message.zip.sha256, present=True)
    assert exports(project) == {message.zip.name: message.zip.sha256}
    assert found.untagged == ()


def test_with_no_version_named_the_latest_saved_version_is_verified(lamp: tuple[World, str]) -> None:
    project, version = lamp

    assert _verified(project).version == version


def _version_changed(data: bytes) -> bytes:
    document = json.loads(data)
    document["version"] = "9.9.9"
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


_LATEST_DAMAGE: dict[str, Callable[[bytes], bytes]] = {
    "not_json": lambda _data: b"{ not json",
    "another_version": _version_changed,
}


@pytest.mark.parametrize("damage", sorted(_LATEST_DAMAGE))
def test_a_latest_version_whose_manifest_is_damaged_is_verified_and_fails_and_never_falls_back_to_an_older_one(
    lamp: tuple[World, str], damage: str
) -> None:
    """A second version saved, then its tag pointed at a copy of its commit whose manifest.json isn't JSON, or is a
    valid manifest of version 9.9.9, its tag name and message kept: the default verify picks it, not the older
    released version, and so does naming it."""
    project, older = lamp
    (project.folder / "spec.md").write_text("# Lamp\n\nA second version.\n")
    newest = saved(project.save("the second")).version
    _retag_version(project, newest, f"{_VERSION_DIR}/manifest.json", _LATEST_DAMAGE[damage])

    for named in (None, newest):
        found = _verified(project, named)

        assert found.version == newest != older
        assert _rows(found) == {"manifest": "fail", "machines": "not_assessed"}
        assert ("verify.manifest_damaged", "error") in _codes(found)


def test_a_tampered_manifest_is_caught(lamp: tuple[World, str]) -> None:
    project, version = lamp
    _retag_version(project, version, f"{_VERSION_DIR}/manifest.json", _source_digest_zeroed)

    found = _verified(project, version)

    assert _rows(found)["manifest"] == "fail"
    assert ("verify.manifest_damaged", "error") in _codes(found)


def _part_source_changed(data: bytes) -> bytes:
    document = json.loads(data)
    first = sorted(document["parts"])[0]
    document["parts"][first]["source_sha256"] = "e" * 64
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def test_a_manifest_whose_part_source_sha256_isn_t_what_its_source_derives_is_caught(tmp_path: Path) -> None:
    """An unbuilt saved lamp whose manifest has one part's ``source_sha256`` changed to another valid digest, every
    file it lists left the bytes it records: the part hash derived again from the tree differs."""
    project = world(tmp_path, lamp=True, subfolder=FOLDER)
    version = saved(project.save("the lamp")).version
    assert _rows(_verified(project, version)) == {"manifest": "pass", "machines": "pass"}
    _retag_version(project, version, f"{_VERSION_DIR}/manifest.json", _part_source_changed)

    found = _verified(project, version)

    assert _rows(found)["manifest"] == "fail"
    assert ("verify.manifest_damaged", "error") in _codes(found)
    assert "parts" in found.findings[0].message


def test_a_tampered_machine_snapshot_is_caught(lamp: tuple[World, str]) -> None:
    project, version = lamp
    _retag_version(
        project, version, f"{_VERSION_DIR}/machines/fdm.json", lambda data: data.replace(b"}", b" }", 1)
    )

    found = _verified(project, version)

    assert (_rows(found)["manifest"], _rows(found)["machines"]) == ("pass", "fail")
    assert ("verify.snapshot_damaged", "error") in _codes(found)


def test_a_tampered_output_of_the_kept_build_is_caught(lamp: tuple[World, str]) -> None:
    project, version = lamp
    _rebuild(
        project,
        version,
        lambda repo, tree: _with_blob(repo, tree, "env/lock.txt", _blob(repo, tree, "env/lock.txt") + b"#"),
    )

    found = _verified(project, version)

    assert (_rows(found)["build"], _rows(found)["reuse"]) == ("fail", "not_assessed")
    assert ("build.wrong_version", "error") in _codes(found)


def test_a_release_tag_on_a_foreign_build_is_caught(lamp: tuple[World, str]) -> None:
    project, version = lamp
    repo = repo_of(project)
    ref = repo.references[_release_ref(version)]
    tag = repo[ref.target]
    assert isinstance(tag, pygit2.Tag)
    build = tag.peel(pygit2.Commit)
    foreign = repo.create_commit(
        None, build.author, build.committer, "another build\n", build.tree_id, build.parent_ids
    )
    ref.delete()
    repo.create_tag(f"release/v{version}", foreign, pygit2.enums.ObjectType.COMMIT, tag.tagger, tag.message)

    found = _verified(project, version)

    assert (_rows(found)["build"], _rows(found)["release_tag"]) == ("pass", "fail")
    assert ("release.wrong_build", "error") in _codes(found)


def test_an_issued_zip_that_isn_t_its_tag_s_zip_sha256_is_caught(lamp: tuple[World, str]) -> None:
    project, version = lamp
    (name,) = exports(project)
    path = project.folder / "exports" / name
    path.write_bytes(path.read_bytes() + b"\0")

    found = _verified(project, version)

    assert _rows(found)["zip"] == "fail"
    assert ("zip.changed", "error") in _codes(found)
    assert _rows(found)["entries"] == "not_assessed"


def test_with_the_issued_zip_gone_entries_is_not_assessed(lamp: tuple[World, str]) -> None:
    """``entries`` checks the kept build and the version tree and the issued zip: with the zip gone from this
    clone, only one of its two inputs is read, so it doesn't pass."""
    project, version = lamp
    (name,) = exports(project)
    (project.folder / "exports" / name).unlink()

    found = _verified(project, version)

    assert (_rows(found)["zip"], _rows(found)["entries"]) == ("not_assessed", "not_assessed")
    assert ("zip.absent", "info") in _codes(found)


def _reissue(
    project: World,
    version: str,
    edit: Callable[[bytes], bytes],
    approval: Callable[[dict[str, Any]], None] = lambda _approval: None,
) -> None:
    """The issued zip replaced by ``edit`` of its bytes, and the release tag's zip reference pointed at that
    archive, its approval ``approval`` edits and its target and tagger kept, as a hand-made release would."""
    repo = repo_of(project)
    ref = repo.references[_release_ref(version)]
    tag = repo[ref.target]
    assert isinstance(tag, pygit2.Tag)
    message = json.loads(tag.message.split("\n", 1)[0])
    name = message["zip"]["name"]
    path = project.folder / "exports" / name
    data = edit(path.read_bytes())
    path.write_bytes(data)
    approval(message["approval"])
    text = release_message(message["approval"], name, hashlib.sha256(data).hexdigest()).decode()
    ref.delete()
    repo.create_tag(f"release/v{version}", tag.target, pygit2.enums.ObjectType.COMMIT, tag.tagger, text)


def _manifest_edited(edit: Callable[[dict[str, Any]], None]) -> Callable[[bytes], bytes]:
    """The zip composed again as compose writes it, its ``manifest.json`` the RFC 8785 bytes of ``edit`` of it."""

    def edited(data: bytes) -> bytes:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        document = json.loads(members["manifest.json"])
        edit(document)
        members["manifest.json"] = canonical_json(document)
        out = io.BytesIO()
        archiving.write_zip(out, [(name, lambda held=held: held) for name, held in members.items()])
        return out.getvalue()

    return edited


def _member_replaced(name: str, edit: Callable[[bytes], bytes]) -> Callable[[bytes], bytes]:
    """The zip composed again as compose writes it, its member ``name`` the bytes ``edit`` gives."""

    def edited(data: bytes) -> bytes:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = {each: archive.read(each) for each in archive.namelist()}
        edited_member = edit(members[name])
        assert edited_member != members[name], f"the edit left {name} as it was"
        members[name] = edited_member
        out = io.BytesIO()
        archiving.write_zip(out, [(each, lambda held=held: held) for each, held in members.items()])
        return out.getvalue()

    return edited


def _flipped_reading(document: dict[str, Any]) -> None:
    first = document["release_checks"][0]
    first["reading"] = "waived" if first["reading"] == "pass" else "pass"


_VIEW_EDITS: dict[str, Callable[[dict[str, Any]], None]] = {
    "missing": lambda document: document["missing"].append("nothing/here.txt"),
    "mates_with": lambda document: document["mates_with"].append(
        {"interface": "IF-999", "existing": "ZZZ-0001", "part": "ZZZ-0002", "kind": "fit"}
    ),
    "release_checks": lambda document: document["release_checks"][0].update(message="another message"),
    "reading": _flipped_reading,
}


@pytest.mark.parametrize("field", sorted(_VIEW_EDITS))
def test_an_issued_manifest_whose_gate_view_isn_t_the_approved_one_is_zip_manifest_mismatch(
    lamp: tuple[World, str], field: str
) -> None:
    """Only ``missing``, ``mates_with``, a release check or a check's reading changed in the issued manifest, the
    tag's zip reference pointed at that archive, the approval and its ``view_sha256`` kept: the view the manifest
    carries isn't the approved one, or a reading isn't what its check gives."""
    project, version = lamp
    _reissue(project, version, _manifest_edited(_VIEW_EDITS[field]))

    found = _verified(project, version)

    assert _rows(found)["zip"] == "fail"
    assert ("zip.manifest_mismatch", "error") in _codes(found)


@pytest.mark.parametrize(
    "edit",
    [
        lambda held: re.sub(rb'release_date = "[0-9-]+"', b'release_date = "2000-01-01"', held),
        lambda held: held.replace(b'okhv = "2.4"\n', b'okhv = "2.4"\nlicensor = "Someone"\n'),
        lambda held: held.replace(b"[benchhand]", b"[benchhand_x]"),
    ],
    ids=["a changed release_date", "an added field", "the partial mark renamed"],
)
def test_a_tampered_okh_toml_is_zip_okh_mismatch(
    lamp: tuple[World, str], edit: Callable[[bytes], bytes]
) -> None:
    """The issued zip's ``okh.toml`` edited, its entry hashes and the tag's zip reference made to match, the
    manifest and the approval left as they are: the file isn't what the manifest and ``[project]`` derive."""
    project, version = lamp
    _reissue(project, version, _member_replaced("okh.toml", edit))

    found = _verified(project, version)

    assert (_rows(found)["zip"], _rows(found)["entries"]) == ("fail", "pass")
    assert _codes(found) == [("zip.okh_mismatch", "error")]


def _drift_unwaived(document: dict[str, Any]) -> None:
    document["waivers"] = [each for each in document["waivers"] if each["check"] != "drift_accepted"]


def test_a_release_whose_manifest_and_approval_both_drop_a_needed_waiver_is_zip_manifest_mismatch(
    lamp: tuple[World, str],
) -> None:
    """The lamp's ``drift_accepted`` waiver removed from both the issued manifest and the tag's approval, the tag's
    zip_sha256 updated, the view digest, results and readings left as they are: the view's waivable pair has no
    waiver, which approval refuses, so the zip doesn't pass."""
    project, version = lamp
    assert any(
        each.check == "drift_accepted"
        for each in tag_message(project, _release_ref(version)).approval.waivers
    )
    _reissue(project, version, _manifest_edited(_drift_unwaived), _drift_unwaived)

    found = _verified(project, version)

    assert _rows(found)["zip"] == "fail"
    assert ("zip.manifest_mismatch", "error") in _codes(found)


def test_a_release_of_a_version_whose_manifest_is_damaged_gets_no_zip_pass(lamp: tuple[World, str]) -> None:
    """The released lamp's version tag pointed at a copy of its commit whose manifest.json isn't JSON, the release
    tag and its zip left intact: the release isn't bound to this version and its manifest can't be read, so the
    zip's clean partial check is not assessed."""
    project, version = lamp
    _retag_version(project, version, f"{_VERSION_DIR}/manifest.json", lambda _data: b"{ not json")

    found = _verified(project, version)

    rows = _rows(found)
    assert (rows["manifest"], rows["release_tag"], rows["zip"]) == ("fail", "fail", "not_assessed")


def test_the_issued_manifest_composed_again_unchanged_still_passes(lamp: tuple[World, str]) -> None:
    """The positive control of the gate-view cases: the same reissue with nothing edited passes every check."""
    project, version = lamp
    _reissue(project, version, _manifest_edited(lambda _document: None))

    assert _rows(_verified(project, version)) == _ALL_PASS


def test_a_release_tag_whose_message_breaks_its_schema_is_release_tag_damaged(
    lamp: tuple[World, str],
) -> None:
    """One payload size quoted in the tag's JSON, the zip and the target left as they are: the model would read
    the quoted size as the number, but the message isn't one compose writes."""
    project, version = lamp
    repo = repo_of(project)
    ref = repo.references[_release_ref(version)]
    tag = repo[ref.target]
    assert isinstance(tag, pygit2.Tag)
    message = json.loads(tag.message.split("\n", 1)[0])
    entry = message["approval"]["payload"][0]
    entry["size"] = str(entry["size"])
    ref.delete()
    repo.create_tag(
        f"release/v{version}",
        tag.target,
        pygit2.enums.ObjectType.COMMIT,
        tag.tagger,
        json.dumps(message, sort_keys=True, separators=(",", ":")) + "\n",
    )

    found = _verified(project, version)

    assert _rows(found)["release_tag"] == "fail"
    assert ("release.tag_damaged", "error") in _codes(found)


def _commented(data: bytes) -> bytes:
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a") as archive:
        archive.comment = b"edited"
    return out.getvalue()


def _mode_changed(data: bytes) -> bytes:
    """The first member's mode in the central directory 0600 instead of 0644; its local header and data kept."""
    at = data.index(b"PK\x01\x02") + 38
    mode = (0o100600 << 16).to_bytes(4, "little")
    return data[:at] + mode + data[at + 4 :]


def _trailed(data: bytes) -> bytes:
    """Bytes after the end record's zero-length comment, which ``zipfile`` reads past without showing them."""
    return data + b"trailer"


@pytest.mark.parametrize("edit", [_commented, _mode_changed, _trailed], ids=["comment", "mode", "trailer"])
def test_recompose_of_a_zip_whose_metadata_differs_is_not_encoder_differs(
    lamp: tuple[World, str], edit: Callable[[bytes], bytes]
) -> None:
    """Only the archive's comment, a member's mode or bytes after its end record changed, and the tag's zip
    reference pointed at it: every entry and the manifest still match, and the bytes that differ aren't deflate
    output, so the recomposition fails rather than warns."""
    project, version = lamp
    _reissue(project, version, edit)

    payload = _payload(_chain_verify(project, {"version": version, "recompose": True}))

    assert "recomposed" not in payload["zip"]
    assert {row["check"]: row["verdict"] for row in payload["checks"]} == {**_ALL_PASS, "recompose": "fail"}
    assert [(each["code"], each["severity"]) for each in payload["findings"]] == [
        ("zip.recompose_differs", "error")
    ]


def test_a_plain_verify_re_deflates_nothing(lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """[K-5] With no deflate encoder to be had, a plain verify still reads and checks the zip and every entry."""
    project, version = lamp

    def no_deflate(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("a plain verify deflated")

    monkeypatch.setattr(zlib, "compressobj", no_deflate)

    found = _verified(project, version)

    assert _rows(found) == _ALL_PASS


def _chain_verify(project: World, arguments: dict[str, Any]) -> Envelope:
    """``version.verify`` through the shipped registry, wiring and chain on a v8 project, as ``benchhand verify``
    calls it (``cli/read_commands.py``)."""
    inputs = _RunInputs(project.folder, session=OneShotSession(None, on_v8=True))
    _registry, chain = build_chain(inputs, defined_flags=defined_flags(FLAGS_FILE), enabled_flags=())
    context = CallContext(
        project_root=project.folder,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
    )
    return chain.call("version.verify", json.dumps(arguments).encode(), context)


def _payload(envelope: Envelope) -> dict[str, Any]:
    dumped = envelope.model_dump(mode="json")
    assert dumped["status"] == "ok", dumped
    payload: dict[str, Any] = dumped["payload"]
    return payload


def test_recompose_with_the_same_zlib_reports_zip_recomposed_equal(lamp: tuple[World, str]) -> None:
    project, version = lamp

    payload = _payload(_chain_verify(project, {"version": version, "recompose": True}))

    assert payload["zip"]["recomposed"] == "equal"
    assert {row["check"]: row["verdict"] for row in payload["checks"]} == {**_ALL_PASS, "recompose": "pass"}
    assert payload["findings"] == []


def test_recompose_with_another_encoder_s_deflate_output_and_equal_entries_warns_encoder_differs(
    lamp: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recomposition deflates at another level, as another zlib would give other deflate bytes for the same
    entries."""
    project, version = lamp
    monkeypatch.setattr(archiving, "_LEVEL", 1)

    payload = _payload(_chain_verify(project, {"version": version, "recompose": True}))

    assert payload["zip"]["recomposed"] == "encoder_differs"
    assert {row["check"]: row["verdict"] for row in payload["checks"]} == {**_ALL_PASS, "recompose": "warn"}
    assert [(each["code"], each["severity"]) for each in payload["findings"]] == [
        ("zip.encoder_differs", "warning")
    ]


def test_after_a_newer_approval_benchhand_verify_lists_the_older_zip_as_untagged(tmp_path: Path) -> None:
    """M4.6's newer approval: a compose killed after its zip link, then a newer approval that is composed and
    tagged. The older zip stays in exports/, and verify lists it as untagged [V7-7, V7-9]."""
    project, version = built(tmp_path)
    approved(project, version, quote="Release it")
    _kill_compose_at(project, version, "release.zip_linked")
    (older,) = exports(project)
    approved(project, version, quote="Release it, with the new words")
    newer = composed(project, version).zip.removeprefix("exports/")

    payload = _payload(_chain_verify(project, {"version": version}))

    assert payload["untagged"] == [older]
    assert payload["zip"]["name"] == newer != older


def test_a_receipt_part_row_whose_key_doesn_t_recompute_is_build_reuse_unbound(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp

    def rebound(repo: pygit2.Repository, tree: pygit2.Tree) -> pygit2.Oid:
        receipt = json.loads(_blob(repo, tree, "receipt.json"))
        row = next(each for each in receipt["parts"] if "key" in each)
        row["key"] = "f" * 64
        return _with_blob(repo, tree, "receipt.json", json.dumps(receipt).encode())

    _rebuild(project, version, rebound)

    found = _verified(project, version)

    assert (_rows(found)["build"], _rows(found)["reuse"]) == ("pass", "fail")
    assert ("build.reuse_unbound", "error") in _codes(found)


def _all_reused(tmp_path: Path) -> tuple[World, str, int]:
    """The lamp built twice, its second build reusing every part from the first's part-cache entries and attached,
    then every entry evicted, every job directory removed and ``git gc --prune=now`` run; with the count evicted."""
    project = world(tmp_path, lamp=True, subfolder=FOLDER)
    version = saved(project.save("the lamp")).version
    _build(project, version)
    done = _build(project, version)
    assert {row["state"] for row in done.rows} == {"reused"}
    _attached(project, done)
    store = find_store(project.folder)
    assert isinstance(store, Store), store
    evicted = evict(PartCache.of(store, project.open().project_id), keep=0)
    shutil.rmtree(project.folder / ".benchhand" / "tmp")
    git(project.root, "gc", "-q", "--prune=now")
    return project, version, evicted.count


def test_with_every_entry_evicted_and_objects_pruned_verify_recomputes_each_reused_part_s_key(
    tmp_path: Path,
) -> None:
    """[C-08] The second build reuses every part from the first's part-cache entries and is attached. Every entry is
    evicted, every job directory removed and ``git gc --prune=now`` run. Verify recomputes each key from the
    version's tree and the receipt row's key document: it reads no part-cache entry and starts no provider."""
    project, version, evicted = _all_reused(tmp_path)

    found = _verified(project, version)

    assert evicted > 0
    assert {"build": "pass", "reuse": "pass"}.items() <= _rows(found).items()
    assert found.findings == ()
    receipt = json.loads(_blob(repo_of(project), _build_tree(project, version), "receipt.json"))
    assert {row["source"] for row in receipt["parts"]} == {"reused"}
    assert all(len(row["key"]) == 64 for row in receipt["parts"])


def test_a_receipt_with_its_part_rows_dropped_and_its_outputs_naming_entries_is_build_reuse_unbound(
    tmp_path: Path,
) -> None:
    """The all-reused, evicted build with its receipt's ``parts`` emptied, its outputs and checks left as they are:
    the outputs still name part-cache entries no row owns, so the missing reuse evidence fails ``reuse``."""
    project, version, _ = _all_reused(tmp_path)

    def dropped(repo: pygit2.Repository, tree: pygit2.Tree) -> pygit2.Oid:
        receipt = json.loads(_blob(repo, tree, "receipt.json"))
        receipt["parts"] = []
        return _with_blob(repo, tree, "receipt.json", json.dumps(receipt).encode())

    _rebuild(project, version, dropped)

    found = _verified(project, version)

    assert _rows(found)["reuse"] == "fail"
    assert ("build.reuse_unbound", "error") in _codes(found)


def _build_tree(project: World, version: str) -> pygit2.Tree:
    repo = repo_of(project)
    commit = repo.references[f"refs/tags/v{version}"].peel(pygit2.Commit).id
    return repo.references[build_ref(project.open().project_id, commit)].peel(pygit2.Commit).tree


def test_a_version_this_project_never_saved_is_verify_version_unknown(lamp: tuple[World, str]) -> None:
    project, _ = lamp

    found = verify_version(project.open(), "9.9.9")

    assert not isinstance(found, Verified)
    assert (found.code, found.subject) == ("verify.version_unknown", "9.9.9")
