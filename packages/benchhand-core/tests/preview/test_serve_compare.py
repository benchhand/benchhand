# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``GET /api/diff/<A>-<B>``: the compare of two saved versions (design-v8.8-m6 §M6.1 Compare; bead bhn-bn3w.9.2).

lamp-fdm is saved as 0.1.0, as 0.2.0 with only LMP-0004's ``cap_wall`` changed, and as 0.3.0 with only its spec's
text changed, each built by the real ``build_version`` on the in-process kernel and attached by the real ``attach``;
0.3.0's build is published without LMP-0004's STEP. The host runs on a free loopback port and its exact partition
runs on ``kernel/test_model_diff.py``'s link, which records each ``kernel/inspect`` request and answers it with
fixed volumes, so each test reads what the host sent and how it merged the reply."""

from __future__ import annotations

import hashlib
import http.client
import json
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import attach
from benchhand_core.kernel.geometry_diff import step_role
from benchhand_core.middleware import CallState
from benchhand_core.preview import api_diff
from benchhand_core.preview.api_diff import CACHE, Kernel
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.store import project_store_dir
from kernel.test_attach import _build
from kernel.test_built_version import context
from kernel.test_drift import LAMP, _edit
from kernel.test_model_diff import Link, _publish_without
from project.save_support import World, saved, world

pytestmark = pytest.mark.enable_socket

SCHEMA = "https://benchhand.dev/contracts/serve/diff.schema.json"
UNCHANGED = {"state": "unchanged", "method": "hash"}


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> World:
    project = world(tmp_path_factory.mktemp("compare"), lamp=True)
    assert attach(project.open(), _build(project, saved(project.save("the lamp", version="0.1.0")).version))
    _edit(project, "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.25")
    assert attach(
        project.open(), _build(project, saved(project.save("a thicker cap", version="0.2.0")).version)
    )
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text() + "\nA third version.\n")
    _publish_without(
        project, _build(project, saved(project.save("the spec", version="0.3.0")).version), "LMP-0004"
    )
    return project


@contextmanager
def _serving(project: World, link: Link, limits: ResolvedLimits | None = None) -> Iterator[int]:
    kernel = Kernel(link, lambda: CallState(descriptor=None, context=context(project.folder)))
    host = start(project.folder, kernel=kernel, limits=limits)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    try:
        yield host.port
    finally:
        host.stop()
        thread.join(10)


def _get(port: int, path: str) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=30)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _compare(port: int, names: str) -> dict[str, Any]:
    status, body = _get(port, f"/api/diff/{names}")
    assert status == 200, body[:400]
    document = json.loads(body)
    assert violations(SCHEMA, document) == []
    return document


def _rows(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row.pop("pn"): row for row in document["parts"]}


def _cache(project: World) -> Path:
    return project.folder.joinpath(*CACHE)


def test_the_compare_names_lmp_0004_changed_with_its_parameter_and_volume_and_every_other_part_unchanged_by_hash(
    lamp: World,
) -> None:
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    link = Link()
    with _serving(lamp, link) as port:
        document = _compare(port, "0.1.0-0.2.0")

    ((hook, request),) = link.requests
    assert (hook, [pair["pn"] for pair in request["pairs"]]) == ("inspect", ["LMP-0004"])
    assert [side["version"] for side in (document["a"], document["b"])] == ["0.1.0", "0.2.0"]
    assert all(side["build_commit"] is not None for side in (document["a"], document["b"]))
    changes = [
        (change["kind"], change["key"], change["field"], change["before"], change["after"])
        for change in document["entities"]["changes"]
    ]
    assert changes == [("parameter", "LMP-0004/cap_wall", "value", 3, 3.25)]
    assert _rows(document) == {
        **dict.fromkeys(LAMP, UNCHANGED),
        "LMP-0004": {
            "state": "changed",
            "method": "exact",
            "shared_mm3": 9.0,
            "a_only_mm3": 1.0,
            "b_only_mm3": 2.0,
        },
    }
    assert (document["complete"], document["budget_s"]) == (True, 24.0)


def test_with_the_budget_lowered_to_0_lmp_0004_reads_unknown_budget_exceeded_never_unchanged(
    lamp: World,
) -> None:
    link = Link()
    no_budget = resolve_limits([], {"kernel.diff_reply_headroom_s": 30})
    with _serving(lamp, link, no_budget) as port:
        document = _compare(port, "0.1.0-0.2.0")

    assert link.requests == []
    assert (document["budget_s"], document["complete"]) == (0.0, False)
    rows = _rows(document)
    assert rows["LMP-0004"] == {
        "state": "unknown",
        "method": "unknown",
        "reason": "diff.budget_exceeded",
        "message": "the 0 s budget ran out before LMP-0004's exact partition",
    }
    assert {pn: row for pn, row in rows.items() if pn != "LMP-0004"} == dict.fromkeys(
        LAMP[:2] + LAMP[3:], UNCHANGED
    )


def test_a_build_with_no_step_for_a_part_gives_unknown_no_geometry_for_it(lamp: World) -> None:
    link = Link()
    with _serving(lamp, link) as port:
        document = _compare(port, "0.2.0-0.3.0")

    assert link.requests == []
    rows = _rows(document)
    assert rows.pop("LMP-0004") == {
        "state": "unknown",
        "method": "unknown",
        "reason": "diff.no_geometry",
        "message": "the kept build of 0.3.0 has no STEP of LMP-0004 that reads as its receipt lists it",
    }
    assert rows == dict.fromkeys(LAMP[:2] + LAMP[3:], UNCHANGED)
    assert document["complete"] is False


def _others(folder: Path, cache: Path) -> dict[str, str]:
    """Every file below ``folder`` but the compare cache, with the sha256 of its bytes."""
    return {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and not path.is_symlink() and cache not in path.parents
    }


def test_deleting_the_cache_changes_nothing_else_and_the_next_request_computes_the_same_body(
    lamp: World,
) -> None:
    cache = _cache(lamp)
    shutil.rmtree(cache, ignore_errors=True)
    link = Link()
    with _serving(lamp, link) as port:
        first = _get(port, "/api/diff/0.1.0-0.2.0")
        (kept,) = cache.iterdir()
        a, b = (json.loads(first[1])[side]["build_commit"] for side in ("a", "b"))
        again = _get(port, "/api/diff/0.1.0-0.2.0")
        before = _others(lamp.folder, cache)
        shutil.rmtree(cache)
        after = _others(lamp.folder, cache)
        recomputed = _get(port, "/api/diff/0.1.0-0.2.0")
        kept.write_bytes(b"{not json")
        replaced = _get(port, "/api/diff/0.1.0-0.2.0")

    assert kept.name == f"{a}-{b}.json"
    assert first[0] == 200 and first == again == recomputed == replaced
    assert before == after
    assert len(link.requests) == 3  # the first, the recomputed and the replaced, never the cached one  # noqa: PLR2004
    assert json.loads(kept.read_bytes()) == json.loads(first[1])


def test_a_name_that_splits_into_no_two_saved_versions_is_404(lamp: World) -> None:
    with _serving(lamp, Link()) as port:
        status, body = _get(port, "/api/diff/0.1.0-9.9.9")

    assert status == 404
    assert json.loads(body)["findings"][0]["code"] == "serve.not_found"


def test_a_cached_body_that_leaves_out_the_changed_part_is_recomputed_never_given(lamp: World) -> None:
    cache = _cache(lamp)
    shutil.rmtree(cache, ignore_errors=True)
    link = Link()
    with _serving(lamp, link) as port:
        first = _compare(port, "0.1.0-0.2.0")
        (kept,) = cache.iterdir()
        partial = json.loads(kept.read_bytes())
        partial["parts"] = [row for row in partial["parts"] if row["pn"] != "LMP-0004"]
        assert (partial["complete"], violations(SCHEMA, partial)) == (True, [])
        kept.write_text(json.dumps(partial))
        again = _compare(port, "0.1.0-0.2.0")

    assert len(link.requests) == 2  # the partial cache was no hit  # noqa: PLR2004
    assert again == first
    assert _rows(again)["LMP-0004"]["state"] == "changed"
    assert json.loads(kept.read_bytes()) == first


def test_a_cached_body_that_accounts_for_every_part_is_given_complete_whatever_bit_was_stored(
    lamp: World,
) -> None:
    cache = _cache(lamp)
    shutil.rmtree(cache, ignore_errors=True)
    link = Link()
    with _serving(lamp, link) as port:
        first = _compare(port, "0.1.0-0.2.0")
        (kept,) = cache.iterdir()
        flipped = json.loads(kept.read_bytes())
        flipped["complete"] = False
        assert [each.pointer for each in violations(SCHEMA, flipped)] == ["/complete"]  # only the stored bit
        kept.write_text(json.dumps(flipped))
        again = _compare(port, "0.1.0-0.2.0")

    assert len(link.requests) == 1  # the flipped body was a hit, not a recompute
    assert first["complete"] is True
    assert (again, violations(SCHEMA, again)) == (first, [])


def test_a_cached_body_that_names_a_shared_part_added_is_recomputed(lamp: World) -> None:
    cache = _cache(lamp)
    shutil.rmtree(cache, ignore_errors=True)
    link = Link()
    with _serving(lamp, link) as port:
        first = _compare(port, "0.1.0-0.2.0")
        (kept,) = cache.iterdir()
        wrong = json.loads(kept.read_bytes())
        wrong["parts"] = [
            {"pn": row["pn"], "state": "added"} if row["pn"] == "LMP-0004" else row for row in wrong["parts"]
        ]
        assert violations(SCHEMA, wrong) == []
        kept.write_text(json.dumps(wrong))
        again = _compare(port, "0.1.0-0.2.0")

    assert len(link.requests) == 2  # noqa: PLR2004
    assert again == first


@pytest.fixture(scope="module")
def moved(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, str, str]:
    """The lamp saved as 0.1.0 and as 0.2.0 with LMP-0004's ``cap_wall`` 3.25, both built and attached, and a second
    valid 0.2.0 tag object, saved with ``cap_wall`` 3.5: the tag's ref name and the two objects it can name."""
    project = world(tmp_path_factory.mktemp("moved"), lamp=True)
    assert attach(project.open(), _build(project, saved(project.save("the lamp", version="0.1.0")).version))
    _edit(project, "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.25")
    assert attach(
        project.open(), _build(project, saved(project.save("a thicker cap", version="0.2.0")).version)
    )
    (ref,) = project.git("for-each-ref", "--format=%(refname)", "refs/tags/*0.2.0").split()
    pinned = project.git("rev-parse", ref).strip()
    project.git("update-ref", "-d", ref)
    _edit(project, "parts/LMP-0004/part.toml", "cap_wall = 3.25", "cap_wall = 3.5")
    saved(project.save("a thicker cap again", version="0.2.0"))
    other = project.git("rev-parse", ref).strip()
    assert other != pinned
    project.git("update-ref", ref, pinned)
    return project, ref, pinned, other


def test_the_entity_diff_is_of_the_commits_the_sides_pinned_even_when_b_s_tag_moves_between_the_reads(
    moved: tuple[World, str, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, ref, pinned, other = moved
    real = api_diff._side

    def pin_then_move(kept: KeptBuilds, version: str) -> Any:
        side = real(kept, version)
        if version == "0.2.0":
            project.git("update-ref", ref, other)
        return side

    monkeypatch.setattr(api_diff, "_side", pin_then_move)
    try:
        with _serving(project, Link()) as port:
            document = _compare(port, "0.1.0-0.2.0")
    finally:
        project.git("update-ref", ref, pinned)

    b_commit = project.git("rev-parse", f"{pinned}^{{commit}}").strip()
    assert document["b"]["version_commit"] == b_commit
    changes = [
        (change["key"], change["before"], change["after"]) for change in document["entities"]["changes"]
    ]
    assert changes == [("LMP-0004/cap_wall", 3, 3.25)]
    (kept,) = _cache(project).iterdir()
    assert json.loads(kept.read_bytes()) == document


class StagedLink(Link):
    """:class:`Link`, also keeping what the request root holds when the kernel is asked: the STEP files staged."""

    staged: list[str]

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> Any:
        root = out_dir.parent
        self.staged = sorted(str(path.relative_to(root)) for path in root.rglob("*.step"))
        return super().send(call, hook_id, out_dir, input_value)


def test_a_cache_miss_with_no_budget_writes_nothing_in_the_project_and_one_with_a_budget_stages_only_the_changed_pair(
    lamp: World,
) -> None:
    """A miss whose partition doesn't run writes no STEP and makes no work folder; one that runs stages only the
    pair the kernel gets, LMP-0004's, none of the parts the hashes settle (bead bhn-5p0q7)."""
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    work = lamp.folder / ".benchhand" / "work"
    shutil.rmtree(work, ignore_errors=True)
    no_budget = resolve_limits([], {"kernel.diff_reply_headroom_s": 30})
    before = _others(lamp.folder, _cache(lamp))
    with _serving(lamp, Link(), no_budget) as port:
        _compare(port, "0.1.0-0.2.0")
    after = _others(lamp.folder, _cache(lamp))
    made_work = work.exists()
    link = StagedLink()
    with _serving(lamp, link) as port:
        _compare(port, "0.1.0-0.2.0")

    assert (before == after, made_work) == (True, False)
    assert link.staged == ["a/LMP-0004.step", "b/LMP-0004.step"]
    assert list(work.rglob("*.step")) == []


def test_past_the_read_allowance_a_part_is_unknown_budget_exceeded_never_unchanged(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The allowance is lowered to what the first part's two STEP files take, so every later part's read is
    refused before it starts, and the kernel is asked nothing (bead bhn-5p0q7)."""
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    first = LAMP[0]
    kept = KeptBuilds(lamp.open())
    sizes = []
    for version in ("0.1.0", "0.2.0"):
        build = api_diff._side(kept, version).build  # noqa: SLF001 - the sizes the receipts give
        assert build is not None
        role = step_role(build.receipt["outputs"], first)
        sizes += [row["size"] for row in build.receipt["outputs"] if row["role"] == role]
    monkeypatch.setattr(api_diff, "READ_MAX_BYTES", sum(sizes))
    link = Link()
    with _serving(lamp, link) as port:
        document = _compare(port, "0.1.0-0.2.0")

    rows = _rows(document)
    assert rows[first] == UNCHANGED
    assert {row["state"] for pn, row in rows.items() if pn != first} == {"unknown"}
    assert {row["reason"] for pn, row in rows.items() if pn != first} == {"diff.budget_exceeded"}
    assert (document["complete"], link.requests) == (False, [])
    assert not _cache(lamp).exists() or list(_cache(lamp).iterdir()) == []


class _Reads:
    """The reads of a build's outputs that a request makes: the attach reader's, which hashes every output, and the
    compare's own, which reads one STEP."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.whole: list[str] = []
        self.one: list[str] = []
        whole, one = attaching._committed_output, api_diff.attached_output  # noqa: SLF001 - the reads counted

        def counted_whole(*args: Any) -> Any:
            self.whole.append(args[-1]["role"])
            return whole(*args)

        def counted_one(*args: Any) -> Any:
            self.one.append(args[3])
            return one(*args)

        monkeypatch.setattr(attaching, "_committed_output", counted_whole)
        monkeypatch.setattr(api_diff, "attached_output", counted_one)


def test_a_compare_reads_no_output_whole_and_on_a_cache_hit_only_the_steps_it_credits(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 256 MiB allowance bounds what a request reads only if the build's outputs aren't read first: each side
    is checked by its receipt, never by hashing every output (bead bhn-asfud)."""
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    reads = _Reads(monkeypatch)
    with monkeypatch.context() as zero:
        zero.setattr(api_diff, "READ_MAX_BYTES", 0)
        with _serving(lamp, Link()) as port:
            document = _compare(port, "0.1.0-0.2.0")
    assert (reads.whole, reads.one) == ([], [])
    assert {row["reason"] for row in document["parts"] if row["state"] == "unknown"} == {
        "diff.budget_exceeded"
    }

    with _serving(lamp, Link()) as port:
        _compare(port, "0.1.0-0.2.0")  # a miss: the STEPs are read, one at a time, and the cache is written
        first = list(reads.one)
        again = _compare(port, "0.1.0-0.2.0")
    assert reads.whole == []  # no output is read whole, a hit or a miss
    assert sorted(reads.one[len(first) :]) == sorted(first) and first  # a hit reads only the STEPs it credits
    assert again["complete"] is True


def test_a_cache_folder_that_is_a_link_is_no_cache_and_nothing_is_written_through_it(
    lamp: World, tmp_path: Path
) -> None:
    """The cache's folders are opened with no link followed: a linked ``.benchhand/cache`` sends no write outside
    the project (bead bhn-asfud)."""
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    folder = lamp.folder / ".benchhand" / "cache"
    shutil.rmtree(folder, ignore_errors=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    folder.symlink_to(outside)
    try:
        with _serving(lamp, Link()) as port:
            document = _compare(port, "0.1.0-0.2.0")
    finally:
        folder.unlink()

    assert document["complete"] is True
    assert list(outside.rglob("*")) == []


def test_a_cache_reached_through_a_link_is_no_hit_and_is_computed_again(lamp: World, tmp_path: Path) -> None:
    """The cache is read as it is written, with no link followed: a warm cache moved behind a linked
    ``.benchhand/cache`` isn't given, and the kernel is asked again (bead bhn-86eah, PR #1541 r1)."""
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    folder = lamp.folder / ".benchhand" / "cache"
    moved = tmp_path / "moved"
    link = Link()
    with _serving(lamp, link) as port:
        first = _compare(port, "0.1.0-0.2.0")
        assert list(_cache(lamp).iterdir())  # warm
        shutil.move(folder, moved)
        folder.symlink_to(moved)
        try:
            again = _compare(port, "0.1.0-0.2.0")
        finally:
            folder.unlink()
            shutil.move(moved, folder)

    assert len(link.requests) == 2  # the linked cache was no hit  # noqa: PLR2004
    assert again == first


def test_a_linked_work_folder_is_a_structured_refusal_with_nothing_staged_or_sent(
    lamp: World, tmp_path: Path
) -> None:
    """The kernel work folder is a link: the partition's scratch isn't made, so the request answers
    ``serve.read_failed`` as ``serve/error``, instead of leaving the handler to fail with no answer."""
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    work = lamp.folder / ".benchhand" / "work"
    shutil.rmtree(work, ignore_errors=True)
    outside = tmp_path / "scratch"
    outside.mkdir()
    work.symlink_to(outside)
    link = Link()
    try:
        with _serving(lamp, link) as port:
            status, body = _get(port, "/api/diff/0.1.0-0.2.0")
    finally:
        work.unlink()

    document = json.loads(body)
    assert status == 500  # noqa: PLR2004
    assert violations("https://benchhand.dev/contracts/serve/error.schema.json", document) == []
    assert document["findings"][0]["code"] == "serve.read_failed"
    assert "scratch folder" in document["findings"][0]["message"]
    assert (link.requests, list(outside.rglob("*"))) == ([], [])


def test_a_cached_body_is_not_credited_when_a_step_it_was_credited_from_is_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both builds' STEP are large files. With the cache warm, A's LMP-0004 STEP is deleted with its ref, receipt
    and tree untouched: the repeated request reads that row ``unknown`` ``diff.no_geometry`` and is not complete,
    as a cold one is, instead of the cached body crediting a STEP that no longer reads."""
    monkeypatch.setattr(attaching, "LARGE_BYTES", 1)
    project = world(tmp_path, lamp=True)
    assert attach(project.open(), _build(project, saved(project.save("the lamp", version="0.1.0")).version))
    _edit(project, "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.25")
    assert attach(
        project.open(), _build(project, saved(project.save("a thicker cap", version="0.2.0")).version)
    )
    with _serving(project, Link()) as port:
        assert _compare(port, "0.1.0-0.2.0")["complete"] is True
        assert list(_cache(project).iterdir())  # warm
        kept = KeptBuilds(project.open())
        side = api_diff._side(kept, "0.1.0")  # noqa: SLF001 - the receipt row of A's STEP
        assert side.build is not None
        row = next(
            row
            for row in side.build.receipt["outputs"]
            if row["role"] == step_role(side.build.receipt["outputs"], "LMP-0004")
        )
        large = project_store_dir(side.saved.store, side.saved.project_id) / "large" / row["sha256"]
        large.unlink()
        document = _compare(port, "0.1.0-0.2.0")

    rows = _rows(document)
    assert rows["LMP-0004"]["state"] == "unknown"
    assert rows["LMP-0004"]["reason"] == "diff.no_geometry"
    assert document["complete"] is False


def test_a_step_read_that_fails_has_spent_its_receipt_size_of_the_allowance(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every STEP read is refused here, as a digest that isn't its receipt's is, after reading the whole file: the
    allowance of the first part's two STEP stops every later read from being attempted (PR #1541 r1)."""
    shutil.rmtree(_cache(lamp), ignore_errors=True)
    kept = KeptBuilds(lamp.open())
    sizes = []
    for version in ("0.1.0", "0.2.0"):
        build = api_diff._side(kept, version).build  # noqa: SLF001 - the sizes the receipts give
        assert build is not None
        role = step_role(build.receipt["outputs"], LAMP[0])
        sizes += [row["size"] for row in build.receipt["outputs"] if row["role"] == role]
    attempts: list[str] = []

    def refused(*args: Any) -> None:
        attempts.append(args[3])

    monkeypatch.setattr(api_diff, "READ_MAX_BYTES", sum(sizes))
    monkeypatch.setattr(api_diff, "attached_output", refused)
    with _serving(lamp, Link()) as port:
        document = _compare(port, "0.1.0-0.2.0")

    assert len(attempts) == 2  # noqa: PLR2004 - the first part's two sides; the rest are past the allowance
    assert document["complete"] is False
