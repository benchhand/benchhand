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

import json
import shutil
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
from benchhand_core.project.store import Store, find_store
from benchhand_core.release import archive as archiving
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


def test_a_tampered_manifest_is_caught(lamp: tuple[World, str]) -> None:
    project, version = lamp
    _retag_version(project, version, f"{_VERSION_DIR}/manifest.json", _source_digest_zeroed)

    found = _verified(project, version)

    assert _rows(found)["manifest"] == "fail"
    assert ("verify.manifest_damaged", "error") in _codes(found)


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


def test_with_every_entry_evicted_and_objects_pruned_verify_recomputes_each_reused_part_s_key(
    tmp_path: Path,
) -> None:
    """[C-08] The second build reuses every part from the first's part-cache entries and is attached. Every entry is
    evicted, every job directory removed and ``git gc --prune=now`` run. Verify recomputes each key from the
    version's tree and the receipt row's key document: it reads no part-cache entry and starts no provider."""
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

    found = _verified(project, version)

    assert evicted.count > 0
    assert {"build": "pass", "reuse": "pass"}.items() <= _rows(found).items()
    assert found.findings == ()
    receipt = json.loads(_blob(repo_of(project), _build_tree(project, version), "receipt.json"))
    assert {row["source"] for row in receipt["parts"]} == {"reused"}
    assert all(len(row["key"]) == 64 for row in receipt["parts"])


def _build_tree(project: World, version: str) -> pygit2.Tree:
    repo = repo_of(project)
    commit = repo.references[f"refs/tags/v{version}"].peel(pygit2.Commit).id
    return repo.references[build_ref(project.open().project_id, commit)].peel(pygit2.Commit).tree


def test_a_version_this_project_never_saved_is_verify_version_unknown(lamp: tuple[World, str]) -> None:
    project, _ = lamp

    found = verify_version(project.open(), "9.9.9")

    assert not isinstance(found, Verified)
    assert (found.code, found.subject) == ("verify.version_unknown", "9.9.9")
