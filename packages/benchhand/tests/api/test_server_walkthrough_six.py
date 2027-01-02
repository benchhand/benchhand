# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The owner's rc.11 walkthrough, observer pass 6, through the server (agent-scratch walkthrough findings-6).

- bhn-lnuka: a version holds the project's ``docs/`` folder, and a save names each document it leaves out. A restore
  of a version saved before that keeps the live ``docs/`` files, and any other path the version never managed, unless
  the user asks to remove them (PR #1820 review, P1 lost data).
- bhn-i7kb7: a record write of a later stage's work warns that the project's stage is behind it.
- bhn-q0dy6: a decision's findings and dispositions are recorded, and a finding accepted without the user is listed.

Each runs on a copy of ``tests/fixtures/lamp-fdm`` over the scripted stdio client of ``test_server_stdio``. A version
*saved before the upgrade* is saved with the capture's source globs of the release before it, which had no
``docs/**``, so its tree and manifest are those an earlier build wrote."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand.cli.edge import build_edge
from benchhand_core.project import capture
from benchhand_core.project.ulid import new_ulid
from test_server_stdio import LAMP_FDM, Client, host

LEFT_OUT = "save.documents_left_out"
PATHS_KEPT = "restore.paths_kept"
_EARLIER_GLOBS = ("lib/**", "assets/**", "explorations/**")
"""The source globs of the release before docs/** was captured."""


@pytest.fixture
def lamp(tmp_path: Path) -> Iterator[tuple[Client, Path]]:
    """A server started in an opened copy of the lamp, and the copy."""
    folder = (tmp_path / "lamp-fdm").resolve()
    shutil.copytree(LAMP_FDM, folder)
    client = Client(build_edge(None, host(folder, tmp_path), server=True))
    assert client.call("project.open", {"init": True})["status"] == "ok"
    yield client, folder
    assert client.end_input() == 0


def _save(client: Client, message: str) -> dict[str, Any]:
    envelope = client.call("version.save", {"message": message, "op_id": new_ulid()})
    assert envelope["status"] == "ok", envelope
    return envelope


def _saved_before_the_upgrade(
    client: Client, monkeypatch: pytest.MonkeyPatch, message: str
) -> dict[str, Any]:
    with monkeypatch.context() as earlier:
        earlier.setattr(capture, "_SOURCE_GLOBS", _EARLIER_GLOBS)
        return _save(client, message)


def _verdicts(envelope: dict[str, Any]) -> dict[str, str]:
    return {each["check"]: each["verdict"] for each in envelope["payload"]["checks"]}


def _tree_paths(folder: Path, tag: str) -> set[str]:
    repo = pygit2.Repository(str(folder))
    tree = repo.revparse_single(f"refs/tags/{tag}").peel(pygit2.Tree)
    paths: set[str] = set()

    def walk(node: pygit2.Tree, base: str) -> None:
        for entry in node:
            path = f"{base}{entry.name}"
            if isinstance(entry, pygit2.Tree):
                walk(entry, f"{path}/")
            else:
                paths.add(path)

    walk(tree, "")
    return paths


def _left_out(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    return [finding for finding in envelope["findings"] if finding["code"] == LEFT_OUT]


def test_a_version_holds_docs_and_the_save_names_a_document_it_leaves_out(
    lamp: tuple[Client, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-lnuka: twelve versions left out ``docs/`` (the print guide, the joint test and its pictures), and no save
    said so. ``docs/**`` is source now, and a document outside every capture glob is named with the fix."""
    client, folder = lamp
    (folder / "docs").mkdir()
    (folder / "docs" / "guide.md").write_text("# Print guide\n", encoding="utf-8")
    first = _saved_before_the_upgrade(client, monkeypatch, "Before the upgrade")
    assert "docs/guide.md" not in _tree_paths(folder, first["payload"]["tag"])
    (folder / "docs" / "joint.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (folder / "notes").mkdir()
    (folder / "notes" / "joint-test.pdf").write_bytes(b"%PDF-1.7\n")

    second = _save(client, "With the documents")

    held = _tree_paths(folder, second["payload"]["tag"])
    assert {"docs/guide.md", "docs/joint.png"} <= held
    assert "notes/joint-test.pdf" not in held
    [warning] = _left_out(second)
    assert warning["severity"] == "warning"
    assert "notes/joint-test.pdf" in warning["message"]
    assert "docs/guide.md" not in warning["message"]
    assert "[source] extra" in warning["action"]
    # The version saved before the upgrade still reads: it is diffed against the new one, and its manifest verifies
    # against its tree, which the new glob would have widened.
    diff = client.call(
        "version.diff", {"from": first["payload"]["version"], "to": second["payload"]["version"]}
    )
    verified = client.call("version.verify", {"version": first["payload"]["version"]})
    assert (diff["status"], verified["status"]) == ("ok", "ok"), (diff, verified)
    assert _verdicts(verified)["manifest"] == "pass", verified
    assert "fail" not in _verdicts(verified).values(), verified


def test_a_restore_of_a_version_saved_before_the_upgrade_keeps_the_documents_it_never_held(
    lamp: tuple[Client, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 lost data of PR #1820's review: restoring a version saved before ``docs/**`` was captured planned the
    removal of every live document, one never saved included, since the version holds none. It keeps them now, as it
    keeps a file a ``[source] extra`` glob added since, and names them; only the user's ``remove_newly_managed``
    removes them."""
    client, folder = lamp
    old = _saved_before_the_upgrade(client, monkeypatch, "Before the upgrade")
    guide = folder / "docs" / "guide.md"
    guide.parent.mkdir()
    guide.write_bytes(b"# Print guide\n\nNever saved.\n")
    config = folder / "benchhand.toml"
    config.write_text(
        config.read_text(encoding="utf-8") + '\n[source]\nextra = ["notes/**"]\n', encoding="utf-8"
    )
    note = folder / "notes" / "joint-test.pdf"
    note.parent.mkdir()
    note.write_bytes(b"%PDF-1.7\n")
    version = old["payload"]["version"]

    restored = client.call("version.restore", {"version": version, "op_id": new_ulid()})

    assert restored["status"] == "ok", restored
    assert guide.read_bytes() == b"# Print guide\n\nNever saved.\n"
    assert note.read_bytes() == b"%PDF-1.7\n"
    [kept] = [each for each in restored["findings"] if each["code"] == PATHS_KEPT]
    assert kept["severity"] == "warning"
    assert "docs/guide.md" in kept["message"]
    assert "notes/joint-test.pdf" in kept["message"]
    assert "remove_newly_managed" in kept["action"]

    removed = client.call(
        "version.restore", {"version": version, "op_id": new_ulid(), "remove_newly_managed": True}
    )

    assert removed["status"] == "ok", removed
    assert not guide.exists()
    # The first restore put back the version's benchhand.toml, with no notes/** glob, so no capture names the
    # note any more, and a restore leaves a file it doesn't manage alone.
    assert note.read_bytes() == b"%PDF-1.7\n"
    assert PATHS_KEPT not in [each["code"] for each in removed["findings"]]


def test_a_source_extra_glob_takes_a_document_and_clears_its_warning(lamp: tuple[Client, Path]) -> None:
    """bhn-lnuka: the warning's fix, a ``[source] extra`` glob, captures the document, and the next save is quiet
    about it."""
    client, folder = lamp
    (folder / "notes").mkdir()
    (folder / "notes" / "joint-test.pdf").write_bytes(b"%PDF-1.7\n")
    config = folder / "benchhand.toml"
    config.write_text(
        config.read_text(encoding="utf-8") + '\n[source]\nextra = ["notes/**"]\n', encoding="utf-8"
    )

    saved = _save(client, "Notes kept")

    assert "notes/joint-test.pdf" in _tree_paths(folder, saved["payload"]["tag"])
    assert all("notes/joint-test.pdf" not in each["message"] for each in _left_out(saved))


def test_recording_a_review_before_the_critique_warns_that_the_stage_is_behind(
    lamp: tuple[Client, Path],
) -> None:
    """bhn-i7kb7 and bhn-q0dy6: a decision that records a review's findings is the critique's work, and one that
    records their dispositions the reconcile's. Written at the lamp's first stage, each is kept, with its lists in
    the front matter, and warns with ``project.stage_behind``, naming ``flow.advance`` and no restart."""
    client, folder = lamp
    review = client.call(
        "record.write_decision",
        {"op_id": new_ulid(), "title": "Mechanical review", "body": "Findings.\n", "findings": ["M0100-01"]},
    )
    answered = client.call(
        "record.write_decision",
        {
            "op_id": new_ulid(),
            "title": "Dispositions",
            "body": "Fixed in 0.2.0.\n",
            "dispositions": [{"finding": "M0100-01", "disposition": "resolved"}],
        },
    )

    for written, target in ((review, "critique"), (answered, "reconcile")):
        assert written["status"] == "ok", written
        [behind] = [each for each in written["findings"] if each["code"] == "project.stage_behind"]
        assert f"the work of {target}" in behind["message"]
        assert "no restart" in behind["message"]
        assert [action["tool"] for action in written["next_actions"]] == ["flow.advance"]
    text = (folder / review["payload"]["path"]).read_text(encoding="utf-8")
    assert 'findings = ["M0100-01"]' in text
    assert 'disposition = "resolved"' in (folder / answered["payload"]["path"]).read_text(encoding="utf-8")
    # An update replaces the list, and an empty one removes it.
    update = {"op_id": new_ulid(), "decision_id": answered["payload"]["decision"]}
    emptied = client.call(
        "record.write_decision", {**update, "sha256": answered["payload"]["sha256"], "dispositions": []}
    )
    assert emptied["status"] == "ok", emptied
    assert "[[dispositions]]" not in (folder / emptied["payload"]["path"]).read_text(encoding="utf-8")
