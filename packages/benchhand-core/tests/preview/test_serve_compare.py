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
from benchhand_core.kernel.attach import attach
from benchhand_core.middleware import CallState
from benchhand_core.preview.api_diff import CACHE, Kernel
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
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
