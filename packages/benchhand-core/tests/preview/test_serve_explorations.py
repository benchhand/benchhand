# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``GET /api/explorations`` and ``GET /api/explorations/<EX>`` (bead bhn-bn3w.9.29, M6.10c).

lamp-fdm is saved as 0.1.0 with exploration EX-001, its first round and DR-001, which says ``accepted`` with no
approval of the user's, and as 0.2.0 with the user's approval of DR-001 and a second round that feeds it. The files are
``project/test_explorations.py``'s. 0.3.0 holds DR-001 edited by hand after that approval, so it reads as
proposed again, and 0.4.0 holds DR-001 rejected, with the user's approval of that, and gives the collar of the first
round a sketch that is a link to the shaft-root's. Each test reads the real host on a free loopback port over HTTP; the default run
blocks sockets, so the module opts in."""

from __future__ import annotations

import http.client
import json
import shutil
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_core.preview import api_explorations
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from benchhand_core.project.decisions import decision_digest
from project.save_support import World, saved, saving_failed_checks, world
from project.test_explorations import (
    DECISION,
    DECISION_BODY,
    DECISION_FRONT,
    EXPLORATION,
    EXPLORATION_TEXT,
    FOLDER,
    PNG,
    ROUND_1,
    ROUND_1_TEXT,
    ROUND_2,
    ROUND_2_TEXT,
    SKETCH,
    _decision_text,
    _write,
)

pytestmark = pytest.mark.enable_socket

SERVE = "https://benchhand.dev/contracts/serve/"
UNAPPROVED = (
    '+++\nid = "DR-001"\ntitle = "Anchor at the shaft root"\nstatus = "accepted"\ndate = "2026-12-21"\n+++\n'
    f"{DECISION_BODY}"
)
"""DR-001 as a hand edit types it: accepted, with no approval of the user's, so it reads as proposed."""
REJECTED = (
    '+++\nid = "DR-001"\ntitle = "Anchor at the shaft root"\nstatus = "rejected"\ndate = "2026-12-21"\n\n'
    '[approval]\nby = "Sjors"\nchannel = "chat"\nquote = "No, not the shaft root"\nat = "2026-12-22T10:00:00Z"\n'
    'status = "rejected"\n'
    f'decision_sha256 = "{decision_digest(DECISION_FRONT | {"status": "rejected"}, DECISION_BODY)}"\n+++\n'
    f"{DECISION_BODY}"
)
"""DR-001 rejected, with the user's approval of that rejection, whose digest is the file's: it reads as rejected."""
COPIED = "decisions/DR-002-anchor-at-the-collar.md"
COPIED_TEXT = (
    _decision_text()
    .replace('id = "DR-001"', 'id = "DR-002"')
    .replace("Anchor at the shaft root", "Anchor at the collar")
    .replace(DECISION_BODY, "The harness anchors at the collar.\n")
)
"""A second decision that carries DR-001's whole approval block: it names DR-001's digest, not this file's, so it binds
nothing here and the user never approved it."""
MOVED = "decisions/DR-003-anchor-at-the-collar.md"
MOVED_TEXT = (
    _decision_text()
    .replace('id = "DR-001"', 'id = "DR-009"')
    .replace(
        decision_digest(DECISION_FRONT, DECISION_BODY),
        decision_digest(DECISION_FRONT | {"id": "DR-009"}, DECISION_BODY),
    )
)
"""A validly approved DR-009 saved under the name ``DR-003-...``: its approval binds its file, and says DR-009."""
LINKED = SKETCH.replace("shaft-root.png", "collar.png")


@dataclass
class Lamp:
    project: World
    port: int

    def get(self, path: str) -> tuple[int, bytes]:
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=30)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def ok(self, path: str, schema: str) -> Any:
        status, body = self.get(path)
        assert status == 200, body[:400]
        document = json.loads(body)
        assert violations(f"{SERVE}{schema}.schema.json", document) == []
        return document


def _save(project: World, message: str, version: str) -> str:
    """The version ``project`` saved, as an older benchhand saved it: the first round merges a concept into one of the
    second round, which a save before that round holds fails ``references`` over."""
    with saving_failed_checks():
        return saved(project.save(message, version=version)).version


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Lamp]:
    project = world(tmp_path_factory.mktemp("explorations"), lamp=True)
    for relative, data in (
        (EXPLORATION, EXPLORATION_TEXT),
        (ROUND_1, ROUND_1_TEXT),
        (SKETCH, PNG),
        (DECISION, UNAPPROVED),
    ):
        _write(project.folder, relative, data)
    assert _save(project, "the first round", "0.1.0") == "0.1.0"
    _write(project.folder, DECISION, _decision_text())
    _write(project.folder, ROUND_2, ROUND_2_TEXT)
    assert _save(project, "the approved round", "0.2.0") == "0.2.0"
    decision = project.folder / DECISION
    decision.write_text(decision.read_text() + "A hand edit after the approval.\n")
    _write(project.folder, COPIED, COPIED_TEXT)
    assert _save(project, "a hand edit", "0.3.0") == "0.3.0"
    _write(project.folder, DECISION, REJECTED)
    (project.folder / LINKED).symlink_to("shaft-root.png")
    _write(
        project.folder,
        ROUND_1,
        ROUND_1_TEXT.replace('id = "collar"\n', 'id = "collar"\nsketch = "sketches/collar.png"\n'),
    )
    assert _save(project, "the rejection", "0.4.0") == "0.4.0"
    _write(project.folder, MOVED, MOVED_TEXT)
    _write(project.folder, ROUND_2, ROUND_2_TEXT.replace('decision = "DR-001"', 'decision = "DR-003"'))
    assert _save(project, "a decision under another's name", "0.5.0") == "0.5.0"
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    yield Lamp(project, host.port)
    host.stop()
    thread.join(10)


def _concepts(round_body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Each concept of the round by its id, a copy without it: the body keeps its ids, so it still fits the
    contract."""
    return {
        concept["id"]: {key: value for key, value in concept.items() if key != "id"}
        for concept in round_body["concepts"]
    }


def test_the_list_gives_each_exploration_of_the_version_with_its_rounds_and_first_version(lamp: Lamp) -> None:
    first = lamp.ok("/api/explorations?version=0.1.0", "explorations")
    newest = lamp.ok("/api/explorations?version=0.2.0", "explorations")

    entry = {"id": "EX-001", "path": "explorations/EX-001-harness-anchor", "first_version": "0.1.0"}
    assert [
        {key: each[key] for key in entry} | {"rounds": each["rounds"]} for each in first["explorations"]
    ] == [entry | {"rounds": 1}]
    assert [(each["rounds"], each["first_version"]) for each in newest["explorations"]] == [(2, "0.1.0")]
    assert newest["version"] == "0.2.0"
    assert newest["explorations"][0]["file"] == {
        "id": "EX-001",
        "title": "Harness anchor",
        "question": "How the harness anchors to the mount",
    }


def test_a_round_that_feeds_no_approved_decision_shows_no_fate_and_derives_each_total(lamp: Lamp) -> None:
    body = lamp.ok("/api/explorations/EX-001?version=0.1.0", "exploration")

    (round_1,) = body["rounds"]
    assert (round_1["decision_status"], round_1["fate_shown"], round_1["first_version"]) == (
        None,
        False,
        "0.1.0",
    )
    concepts = _concepts(round_1)
    assert concepts["shaft-root"] == {
        "fate": None,
        "total": {"percent": 70.0, "scored": 2, "of": 2},
        "incomplete": False,
        "sketch": {
            "path": "explorations/EX-001-harness-anchor/sketches/shaft-root.png",
            "url": "/api/files/0.1.0/explorations/EX-001-harness-anchor/sketches/shaft-root.png",
        },
    }
    assert concepts["collar"]["total"] == {"percent": 55.0, "scored": 2, "of": 2}
    assert concepts["swivel"] == {
        "fate": None,
        "total": {"percent": None, "scored": 0, "of": 2},
        "incomplete": True,
        "sketch": None,
    }


def test_the_fates_show_only_once_the_user_s_approval_of_the_round_s_decision_counts(lamp: Lamp) -> None:
    body = lamp.ok("/api/explorations/EX-001?version=0.2.0", "exploration")

    round_1, round_2 = body["rounds"]
    assert (round_1["fate_shown"], round_1["first_version"]) == (False, "0.1.0")  # it names no decision
    assert (round_2["decision_status"], round_2["fate_shown"], round_2["first_version"]) == (
        "accepted",
        True,
        "0.2.0",
    )
    assert {pn: concept["fate"] for pn, concept in _concepts(round_2).items()} == {
        "shaft-root": "chosen",
        "shaft-root-b": "dropped",
    }
    assert {concept["total"]["of"] for concept in round_2["concepts"]} == {0}


@pytest.mark.parametrize(
    ("version", "file_status", "status", "approval"),
    [
        ("0.1.0", "accepted", "proposed", "missing"),
        ("0.2.0", "accepted", "accepted", "valid"),
        ("0.3.0", "accepted", "proposed", "stale"),
        ("0.4.0", "rejected", "rejected", "valid"),
    ],
)
def test_a_decision_reads_as_its_approved_status_only_while_the_approval_binds_its_file(
    lamp: Lamp, version: str, file_status: str, status: str, approval: str
) -> None:
    """``/api/decisions`` gives the status a reader takes (O18), beside the file's own: a hand-typed ``accepted``
    (0.1.0) and an approved decision edited after its approval (0.3.0) read as proposed; the unchanged approved
    (0.2.0) and rejected (0.4.0) ones keep their status."""
    body = lamp.ok(f"/api/decisions?version={version}", "decisions")

    [decision] = [each for each in body["decisions"] if each["decision"]["id"] == "DR-001"]
    assert (decision["decision"]["status"], decision["status"], decision["approval"]) == (
        file_status,
        status,
        approval,
    )


@pytest.mark.parametrize("version", ["0.3.0", "0.4.0"])
def test_a_decision_that_carries_another_decision_s_approval_reads_as_proposed_and_stale(
    lamp: Lamp, version: str
) -> None:
    """DR-002 holds a copy of DR-001's approval block. It reads as proposed with a stale approval, so only
    the decision the user approved reads as theirs: DR-001 in 0.4.0, and no decision in 0.3.0."""
    body = lamp.ok(f"/api/decisions?version={version}", "decisions")

    copied = next(each for each in body["decisions"] if each["decision"]["id"] == "DR-002")
    assert (copied["decision"]["status"], copied["decision"]["approval"]["by"]) == ("accepted", "Sjors")
    assert (copied["status"], copied["approval"]) == ("proposed", "stale")
    assert [each["approval"] for each in body["decisions"] if each["approval"] == "valid"] == (
        ["valid"] if version == "0.4.0" else []
    )


def test_a_decision_edited_after_its_approval_hides_the_fates_of_the_round_that_feeds_it(lamp: Lamp) -> None:
    body = lamp.ok("/api/explorations/EX-001?version=0.3.0", "exploration")

    round_2 = body["rounds"][1]
    assert (round_2["decision_status"], round_2["fate_shown"]) == ("proposed", False)
    assert {concept["fate"] for concept in round_2["concepts"]} == {None}
    assert round_2["first_version"] == "0.2.0"


def test_a_round_takes_no_status_from_a_decision_file_named_for_it_whose_own_id_is_another(
    lamp: Lamp,
) -> None:
    """The file ``DR-003-...`` is DR-009 with the user's valid approval. The round that feeds DR-003 borrows none of
    it: no status, no fate, no chosen concept."""
    decisions = lamp.ok("/api/decisions?version=0.5.0", "decisions")
    moved = next(each for each in decisions["decisions"] if each["decision"]["id"] == "DR-009")
    assert (moved["status"], moved["approval"]) == ("accepted", "valid")

    body = lamp.ok("/api/explorations/EX-001?version=0.5.0", "exploration")

    round_2 = body["rounds"][1]
    assert round_2["round"]["decision"] == "DR-003"
    assert (round_2["decision_status"], round_2["fate_shown"]) == (None, False)
    assert {concept["fate"] for concept in round_2["concepts"]} == {None}


def test_a_sketch_s_url_gives_its_exact_bytes_on_the_bounded_file_route(lamp: Lamp) -> None:
    body = lamp.ok("/api/explorations/EX-001?version=0.1.0", "exploration")
    url = _concepts(body["rounds"][0])["shaft-root"]["sketch"]["url"]

    assert lamp.get(url) == (200, PNG)


def test_an_exploration_the_version_doesn_t_hold_is_404(lamp: Lamp) -> None:
    status, body = lamp.get("/api/explorations/EX-002")

    assert status == 404
    (finding,) = json.loads(body)["findings"]
    assert (finding["code"], finding["subject"]) == ("serve.not_found", "EX-002")


def test_a_rejected_decision_shows_the_round_s_fates_but_never_its_choice_as_chosen(lamp: Lamp) -> None:
    body = lamp.ok("/api/explorations/EX-001?version=0.4.0", "exploration")

    round_2 = body["rounds"][1]
    assert (round_2["decision_status"], round_2["fate_shown"]) == ("rejected", True)
    assert {each["id"]: each["status"] for each in round_2["round"]["concepts"]} == {
        "shaft-root": "chosen",
        "shaft-root-b": "dropped",
    }
    assert {pn: concept["fate"] for pn, concept in _concepts(round_2).items()} == {
        "shaft-root": None,
        "shaft-root-b": "dropped",
    }
    assert violations(f"{SERVE}exploration.schema.json", body) == []
    at = next(index for index, concept in enumerate(round_2["concepts"]) if concept["id"] == "shaft-root")
    round_2["concepts"][at]["fate"] = "chosen"  # the contract refuses it too, as no producer's slip
    refused = violations(f"{SERVE}exploration.schema.json", body)
    assert [(each.pointer, each.schema_path.rpartition("/")[2]) for each in refused] == [
        (f"/rounds/1/concepts/{at}/fate", "not")
    ]


def test_a_sketch_the_tree_holds_as_a_link_has_no_url_the_file_route_would_refuse(lamp: Lamp) -> None:
    body = lamp.ok("/api/explorations/EX-001?version=0.4.0", "exploration")
    concepts = _concepts(body["rounds"][0])

    assert concepts["collar"]["sketch"] is None
    assert lamp.get(f"/api/files/0.4.0/{LINKED}")[0] == 404
    assert concepts["shaft-root"]["sketch"] is not None


@pytest.fixture
def renamed(tmp_path: Any) -> Iterator[Lamp]:
    """lamp-fdm saved as 0.1.0 with EX-001 and its first round, then as 0.2.0 with only the folder's slug renamed,
    and 0.3.0 with a second round."""
    project = world(tmp_path, lamp=True)
    for relative, data in ((EXPLORATION, EXPLORATION_TEXT), (ROUND_1, ROUND_1_TEXT), (SKETCH, PNG)):
        _write(project.folder, relative, data)
    assert _save(project, "the first round", "0.1.0") == "0.1.0"
    shutil.move(project.folder / FOLDER, project.folder / "explorations" / "EX-001-mount-anchor")
    assert _save(project, "the slug renamed", "0.2.0") == "0.2.0"
    _write(project.folder, ROUND_2.replace(FOLDER, "explorations/EX-001-mount-anchor"), ROUND_2_TEXT)
    assert _save(project, "a second round", "0.3.0") == "0.3.0"
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    yield Lamp(project, host.port)
    host.stop()
    thread.join(10)


def test_a_renamed_slug_keeps_the_exploration_s_and_each_round_s_first_version(renamed: Lamp) -> None:
    """EX-001 and its round 01 were saved first in 0.1.0, under the old slug; round 02 first in 0.3.0 (bead
    bhn-9wl3n). Keyed to the path, all three would read as first in the rename's version or after."""
    listed = renamed.ok("/api/explorations?version=0.3.0", "explorations")
    detail = renamed.ok("/api/explorations/EX-001?version=0.3.0", "exploration")

    ((entry),) = listed["explorations"]
    assert (entry["path"], entry["first_version"]) == ("explorations/EX-001-mount-anchor", "0.1.0")
    assert detail["exploration"]["first_version"] == "0.1.0"
    assert [(each["path"].rsplit("/", 1)[1], each["first_version"]) for each in detail["rounds"]] == [
        ("round-01.toml", "0.1.0"),
        ("round-02.toml", "0.3.0"),
    ]


def test_a_round_written_after_the_save_shows_only_once_a_new_version_holds_it(tmp_path: Any) -> None:
    """The routes read a saved version's tree, never the live folder: a round on disk but unsaved isn't served,
    and the save that takes it serves it in its own version while the version before keeps its count."""
    project = world(tmp_path, lamp=True)
    for relative, data in ((EXPLORATION, EXPLORATION_TEXT), (ROUND_1, ROUND_1_TEXT), (SKETCH, PNG)):
        _write(project.folder, relative, data)
    assert _save(project, "the first round", "0.1.0") == "0.1.0"
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    served = Lamp(project, host.port)
    try:
        _write(project.folder, ROUND_2, ROUND_2_TEXT)
        unsaved = served.ok("/api/explorations", "explorations")
        assert (unsaved["version"], [each["rounds"] for each in unsaved["explorations"]]) == ("0.1.0", [1])

        assert _save(project, "the second round", "0.2.0") == "0.2.0"
        newest = served.ok("/api/explorations", "explorations")
        before = served.ok("/api/explorations?version=0.1.0", "explorations")
        assert (newest["version"], [each["rounds"] for each in newest["explorations"]]) == ("0.2.0", [2])
        assert [each["rounds"] for each in before["explorations"]] == [1]
    finally:
        host.stop()
        thread.join(10)


class _Loads:
    """``load_committed`` as the routes call it, keeping each path read."""

    def __init__(self) -> None:
        self.paths: list[str] = []
        self.real = api_explorations.load_committed

    def __call__(self, tree: Any, path: str, kind: Any) -> Any:
        self.paths.append(path)
        return self.real(tree, path, kind)


def test_the_list_reads_only_each_exploration_s_file_and_counts_its_rounds_by_name(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    loads = _Loads()
    monkeypatch.setattr(api_explorations, "load_committed", loads)
    body = lamp.ok("/api/explorations?version=0.2.0", "explorations")

    assert [each["rounds"] for each in body["explorations"]] == [2]
    assert loads.paths == [EXPLORATION]


def test_past_the_round_cap_the_detail_is_read_failed_before_any_file_is_read(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    loads = _Loads()
    monkeypatch.setattr(api_explorations, "load_committed", loads)
    monkeypatch.setattr(api_explorations, "MOST_ROUNDS", 1)
    status, body = lamp.get("/api/explorations/EX-001?version=0.2.0")

    (finding,) = json.loads(body)["findings"]
    assert (status, finding["code"]) == (500, "serve.read_failed")
    assert "more than 1 round files" in finding["message"]
    assert loads.paths == []


def test_a_walk_cut_by_its_budget_gives_no_first_version_on_either_route(
    lamp: Lamp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a budget of one older version, 0.4.0's walk reads only 0.3.0. The round first saved in 0.1.0 would read
    as first in 0.3.0, the oldest version visited, a known-wrong origin: it is unknown (null) instead (bead
    bhn-9wl3n)."""
    monkeypatch.setattr(api_explorations, "MOST_VERSIONS_WALKED", 1)
    listed = lamp.ok("/api/explorations?version=0.4.0", "explorations")
    body = lamp.ok("/api/explorations/EX-001?version=0.4.0", "exploration")

    assert [each["first_version"] for each in listed["explorations"]] == [None]
    assert body["exploration"]["first_version"] is None
    assert [each["first_version"] for each in body["rounds"]] == [None, None]


def test_a_complete_walk_gives_the_first_version(lamp: Lamp) -> None:
    body = lamp.ok("/api/explorations/EX-001?version=0.4.0", "exploration")

    assert body["exploration"]["first_version"] == "0.1.0"


@dataclass
class _Tag:
    version: str
    commit: str | None = "c"


class _Kept:
    def __init__(self, tags: list[_Tag]) -> None:
        self._tags = tags

    def tags(self, _store: Any) -> list[_Tag]:
        return self._tags


def test_more_versions_than_the_cap_leave_an_origin_the_walk_did_not_reach_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """513 older versions: the nearest 512 hold nothing of the round, and the oldest, never read, might."""
    count = api_explorations.MOST_VERSIONS_WALKED + 1
    tags = [_Tag(f"1.{index}.0") for index in range(count, -1, -1)]  # newest first; tags[0] is the saved one
    saved = SimpleNamespace(version=tags[0].version, store=None)
    monkeypatch.setattr(api_explorations, "saved_at", lambda *_: SimpleNamespace(tree=None))
    monkeypatch.setattr(api_explorations, "_identities", lambda _tree: set())

    first = api_explorations._first_versions(_Kept(tags), saved, ["EX-001"])  # type: ignore[arg-type]

    assert first == {"EX-001": None}
    monkeypatch.setattr(api_explorations, "MOST_VERSIONS_WALKED", count)
    first = api_explorations._first_versions(_Kept(tags), saved, ["EX-001"])  # type: ignore[arg-type]
    assert first == {"EX-001": tags[0].version}


def _tree(tmp_path: Any, *, exploration_mode: int = pygit2.GIT_FILEMODE_BLOB) -> Any:
    """A tree whose exploration folder holds a regular ``round-01.toml`` and a ``round-02.toml`` that is a link,
    which a save refuses but a hand edit of Git puts in a tree; ``exploration.toml`` is of ``exploration_mode``."""
    repo = pygit2.init_repository(str(tmp_path / "repo"))
    folder = repo.TreeBuilder()
    folder.insert("exploration.toml", repo.create_blob(EXPLORATION_TEXT.encode()), exploration_mode)
    folder.insert("round-01.toml", repo.create_blob(ROUND_1_TEXT.encode()), pygit2.GIT_FILEMODE_BLOB)
    folder.insert("round-02.toml", repo.create_blob(b"round-01.toml"), pygit2.GIT_FILEMODE_LINK)
    explorations = repo.TreeBuilder()
    explorations.insert("EX-001-harness-anchor", folder.write(), pygit2.GIT_FILEMODE_TREE)
    root = repo.TreeBuilder()
    root.insert("explorations", explorations.write(), pygit2.GIT_FILEMODE_TREE)
    return repo[root.write()]


def test_a_round_file_that_is_a_link_is_no_round_in_the_listing_or_the_history(tmp_path: Any) -> None:
    """A Git link's blob is a ``pygit2.Blob`` too: the list counted it as a round the detail then refused, and the
    history took it as the round's first version (bead bhn-asfud). Only a regular file is a round, told by its
    mode, with no blob read."""
    tree = _tree(tmp_path)

    (listed,) = api_explorations._listed(tree)  # noqa: SLF001 - the listing both routes share
    held = api_explorations._identities(tree)  # noqa: SLF001 - what the history reads of each version

    assert [path.rsplit("/", 1)[1] for path, _ in listed.rounds] == ["round-01.toml"]
    assert held == {"EX-001", "EX-001/01"}


def test_an_exploration_file_that_is_a_link_holds_no_exploration_for_the_history(tmp_path: Any) -> None:
    held = api_explorations._identities(_tree(tmp_path, exploration_mode=pygit2.GIT_FILEMODE_LINK))  # noqa: SLF001

    assert held == {"EX-001/01"}
