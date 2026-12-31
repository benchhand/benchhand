# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand serve``'s preview host over the kept builds of a saved lamp-fdm (spec 009, FR-003; bead bhn-dvcjf.10).

The builds are the saved lamp-fdm built by the real ``build_version`` on the in-process kernel of
``kernel/test_build_lock.py``, as ``kernel/test_attach.py`` builds them, then attached by the real ``attach`` or left
in their job directory. Each test starts the real host on a free loopback port in a thread and reads it over HTTP
with the standard library's client; the default run blocks sockets, so the module opts in."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import socketserver
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.checks.outputs import OUTPUT_MAX_BYTES
from benchhand_core.jobs.paths import JOB_DIR_PREFIX, JOB_DIRS
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import attach, attached_build, build_ref
from benchhand_core.kernel.build_evidence import SCAN_LIMIT
from benchhand_core.kernel.build_job import BuildDone
from benchhand_core.preview import host as preview_host
from benchhand_core.preview.host import (
    LOOPBACK,
    MOST_HANDLERS,
    PORT_UNAVAILABLE,
    REPORT_PAGE,
    VIEWER_PAGE,
    PreviewHost,
    start,
)
from benchhand_core.project.open import NOT_OPENED, Refused
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from kernel.test_attach import _build
from project.save_support import World, saved, world

pytestmark = pytest.mark.enable_socket


@dataclass
class Answer:
    status: int
    body: bytes
    kind: str


@dataclass
class Served:
    host: PreviewHost
    port: int

    def get(self, path: str, method: str = "GET") -> Answer:
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=10)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            return Answer(response.status, response.read(), response.getheader("Content-Type") or "")
        finally:
            connection.close()

    def links(self) -> list[str]:
        index = self.get("/builds")
        assert index.status == 200, index.body
        return re.findall(r'href="([^"]+)"', index.body.decode())


Serving = list[tuple[Served, threading.Thread]]
"""The hosts a test started, each with the thread it serves in."""


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path, lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


@pytest.fixture
def serving() -> Iterator[Serving]:
    """Each host a test starts, with its thread, stopped and joined at the test's end."""
    started: Serving = []
    yield started
    for served, thread in started:
        served.host.stop()
        thread.join(10)
        assert not thread.is_alive()


def _serve(project: World, serving: Serving) -> Served:
    """The host of ``project`` on a free port, serving in a thread of its own."""
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    served = Served(host, int(host.url.rsplit(":", 1)[1].rstrip("/")))
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    serving.append((served, thread))
    return served


def _store(project: World) -> Store:
    store = find_store(project.folder)
    assert isinstance(store, Store)
    return store


def _attached_bytes(project: World, commit: pygit2.Oid, role: str) -> bytes:
    found = attached_build(_store(project), project.open().project_id, commit)
    assert not isinstance(found, Finding), found
    build = pygit2.Repository(str(project.root)).get(found.commit)
    assert isinstance(build, pygit2.Commit)
    blob = build.tree[role]
    data: bytes = pygit2.Repository(str(project.root)).get(blob.id).data  # type: ignore[union-attr]
    return data


def _snapshot(*folders: Path) -> dict[str, tuple[int, str]]:
    """Every file below ``folders``, links not followed, with its mode and the sha256 of its bytes."""
    found: dict[str, tuple[int, str]] = {}
    for folder in folders:
        for path in sorted(folder.rglob("*")):
            info = path.lstat()
            data = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
            found[str(path)] = (info.st_mode, hashlib.sha256(data).hexdigest())
    return found


def test_the_index_links_each_version_s_attached_viewer_and_report_and_serves_their_exact_bytes(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """An attached build: the index names its version and links its viewer and report, and each link serves the
    exact bytes of that role in the build commit, an HTML type, never cached."""
    project, version, commit = lamp
    outcome = attach(project.open(), _build(project, version))
    assert not isinstance(outcome, Finding) and outcome is not None
    served = _serve(project, serving)

    index = served.get("/builds")
    links = served.links()

    assert index.status == 200 and index.kind == "text/html; charset=utf-8"
    assert f"attached, build commit {str(outcome.commit)[:12]}" in index.body.decode()
    assert links == [f"/v/{version}/{VIEWER_PAGE}", f"/v/{version}/{REPORT_PAGE}"]
    for link, role in zip(links, (VIEWER_PAGE, REPORT_PAGE), strict=True):
        answer = served.get(link)
        assert (answer.status, answer.kind) == (200, "text/html; charset=utf-8")
        assert answer.body == _attached_bytes(project, commit, role)
    pdf = served.get(f"/v/{version}/report/report.pdf")
    assert (pdf.status, pdf.body) == (200, _attached_bytes(project, commit, "report/report.pdf"))
    assert served.get(f"/v/{version}/{VIEWER_PAGE}", method="HEAD") == Answer(
        200, b"", "text/html; charset=utf-8"
    )


@pytest.mark.parametrize(
    "path",
    [
        "/v/{version}/../../benchhand.toml",
        "/v/{version}/%2e%2e/%2e%2e/benchhand.toml",
        "/v/{version}/viewer/../receipt.json",
        "/v/{version}/receipt.json",
        "/v/{version}/checks.json",
        "/v/{version}/source/benchhand.toml",
        "/v/{version}/%2Fetc%2Fpasswd",
        "/v/{version}//etc/passwd",
        "/v/{version}/viewer/index.html%00",
        "/v/{version}/%ff",
        "/v/9.9.9/viewer/index.html",
        "/v/{version}",
        "/benchhand.toml",
        "/.git/config",
    ],
)
def test_a_path_outside_the_kept_build_trees_is_refused_with_404(
    path: str, lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """A path that names no output of a kept build's receipt, by ``..``, an absolute path, a file beside the build or
    another version, is 404 with a reason, and serves none of the project's or the repository's bytes."""
    project, version, _ = lamp
    done = _build(project, version)
    assert not isinstance(attach(project.open(), done), Finding)
    served = _serve(project, serving)

    answer = served.get(path.format(version=version))

    assert (answer.status, answer.kind) == (404, "text/plain; charset=utf-8")
    assert answer.body.endswith(b"\n") and b"[project]" not in answer.body


def test_a_build_is_served_from_its_job_directory_only_once_its_receipt_exists(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """A whole build left in its job directory, not attached: with its receipt moved aside, as before the build
    publishes it, the index shows no build and its viewer is 404; with the receipt back, the index names the job
    directory and the viewer is the job directory's exact bytes."""
    project, version, _ = lamp
    done = _build(project, version)
    receipt = done.job.folder / "receipt.json"
    aside = done.job.folder.parent / "receipt.aside"
    receipt.rename(aside)
    served = _serve(project, serving)

    before = served.get("/builds")
    viewer_before = served.get(f"/v/{version}/{VIEWER_PAGE}")
    aside.rename(receipt)
    after = served.get("/builds")
    viewer_after = served.get(f"/v/{version}/{VIEWER_PAGE}")

    assert before.status == 200 and "no build with a receipt yet" in before.body.decode()
    assert served.links() == [f"/v/{version}/{VIEWER_PAGE}", f"/v/{version}/{REPORT_PAGE}"]
    assert viewer_before.status == 404 and b"has no kept build" in viewer_before.body
    assert f"job directory {done.job_id}, not attached" in after.body.decode()
    assert (viewer_after.status, viewer_after.body) == (200, (done.job.folder / VIEWER_PAGE).read_bytes())


@pytest.mark.parametrize("change", ["link", "bytes"])
def test_a_job_directory_file_replaced_after_its_receipt_is_refused(
    change: str, lamp: tuple[World, str, pygit2.Oid], serving: Serving, tmp_path: Path
) -> None:
    """A job directory's viewer replaced by a link to a copy of its own bytes, or edited, after the receipt was
    published: 404, and no link is followed; the report beside it is still served."""
    project, version, _ = lamp
    done = _build(project, version)
    page = done.job.folder / VIEWER_PAGE
    if change == "link":
        copy = tmp_path / "outside.html"
        shutil.copyfile(page, copy)
        page.unlink()
        os.symlink(copy, page)
    else:
        page.write_bytes(page.read_bytes() + b"<!-- edited -->")
    served = _serve(project, serving)

    answer = served.get(f"/v/{version}/{VIEWER_PAGE}")

    assert answer.status == 404
    assert answer.body.startswith(f"{version} has no kept build: the build job {done.job_id}".encode())


def test_an_attached_large_output_is_served_from_the_large_files_and_refused_once_it_is_missing(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the large-file threshold lowered, an output whose tree entry is a pointer is served with the bytes of
    ``<C>/large/<sha256>``; with that file removed it is 404, and the file isn't written again."""
    project, version, _ = lamp
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    done = _build(project, version)
    assert not isinstance(attach(project.open(), done), Finding)
    expected = (done.job.folder / VIEWER_PAGE).read_bytes()
    assert len(expected) >= 4096
    large = project_store_dir(_store(project), project.open().project_id) / "large"
    served = _serve(project, serving)

    answer = served.get(f"/v/{version}/{VIEWER_PAGE}")
    (large / hashlib.sha256(expected).hexdigest()).unlink()
    missing = served.get(f"/v/{version}/{VIEWER_PAGE}")

    assert (answer.status, answer.body) == (200, expected)
    assert missing.status == 404 and b"isn't whole" in missing.body
    assert not (large / hashlib.sha256(expected).hexdigest()).exists()


def test_serving_writes_nothing_in_the_project_or_the_repository(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """Every file of the project folder and of the repository's git dir is as it was after the index and each page
    of an attached and a job directory build are served."""
    project, version, _ = lamp
    attach(project.open(), _build(project, version))
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text() + "\nA second version.\n")
    second = saved(project.save("again", version="0.2.0"))
    _build(project, second.version)
    before = _snapshot(project.root)
    served = _serve(project, serving)

    pages = [served.get(link).status for link in served.links()]

    assert pages == [200, 200, 200, 200]
    assert _snapshot(project.root) == before


@pytest.mark.timeout(30)
def test_a_serving_loop_that_never_ends_is_stopped_within_its_wait_and_its_url_no_longer_answers(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A serving loop stuck in a step, here its per-turn ``service_actions`` that never returns: ``stop`` gives up
    on it after its wait and closes the socket, so it returns and the URL is refused, where ``socketserver``'s
    ``shutdown`` would wait for the loop for ever (bead bhn-bn3w.9.4)."""
    monkeypatch.setattr(preview_host, "_STOP_WAIT_S", 0.5)
    project, _, _ = lamp
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    stuck, release = threading.Event(), threading.Event()

    def never_ends() -> None:
        stuck.set()
        release.wait(60)

    monkeypatch.setattr(host._server, "service_actions", never_ends)  # noqa: SLF001 - the loop's own step
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    try:
        assert stuck.wait(10)
        host.stop()
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection((LOOPBACK, host.port), timeout=10).close()
    finally:
        release.set()
        thread.join(10)
    assert not thread.is_alive()


def test_a_ctrl_c_that_lands_as_a_connection_s_thread_starts_is_still_a_ctrl_c_and_charges_no_place_twice(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a loaded host the serving thread can wait on ``Thread.start`` for a connection whose thread has already
    run and ended; a SIGINT there raised ``KeyboardInterrupt`` in ``process_request``, whose clean-up gave the place
    back a second time, and the ``ValueError`` that raised replaced the interrupt, so ``serve`` went on and Ctrl-C
    did nothing (bead bhn-ggivb)."""
    project, _, _ = lamp
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    server = host._server  # noqa: SLF001 - the server a connection reaches
    client, accepted = socket.socketpair()

    def thread_ran_then_interrupt(self: object, request: socket.socket, client_address: object) -> None:
        self.process_request_thread(request, client_address)  # type: ignore[attr-defined]  # the thread's whole run
        raise KeyboardInterrupt

    monkeypatch.setattr(socketserver.ThreadingMixIn, "process_request", thread_ran_then_interrupt)
    monkeypatch.setattr(server, "finish_request", lambda request, client_address: None)
    try:
        with pytest.raises(KeyboardInterrupt):
            server.process_request(accepted, ("127.0.0.1", 0))
        server.drain(0)  # nothing is left in flight
        places = [server._slots.acquire(blocking=False) for _ in range(MOST_HANDLERS + 1)]  # noqa: SLF001
    finally:
        client.close()
        accepted.close()
        server.server_close()
    assert places == [True] * MOST_HANDLERS + [False]


def test_a_project_no_open_recorded_and_a_taken_port_are_refused_with_their_finding(
    lamp: tuple[World, str, pygit2.Oid], tmp_path: Path, serving: Serving
) -> None:
    """A copy of the project folder in another repository, which no open recorded: ``project.not_opened``, and
    nothing is bound. A port another host holds: ``cli.port_unavailable``."""
    project, _, _ = lamp
    copy = tmp_path / "copy"
    shutil.copytree(project.folder, copy, ignore=shutil.ignore_patterns(".git"))
    pygit2.init_repository(str(copy))
    served = _serve(project, serving)

    unopened = start(copy)
    taken = start(project.folder, served.port)

    assert isinstance(unopened, Refused) and unopened.finding.code == NOT_OPENED
    assert unopened.next_arguments == {"folder": str(copy.resolve())}
    assert isinstance(taken, Finding) and taken.code == PORT_UNAVAILABLE and taken.subject == "--port"


def test_a_second_build_s_job_directory_is_never_shown_once_the_version_is_attached(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """The attached build is the kept one: a newer whole build left in its job directory doesn't replace it."""
    project, version, commit = lamp
    first: BuildDone = _build(project, version)
    outcome = attach(project.open(), first)
    assert not isinstance(outcome, Finding) and outcome is not None
    _build(project, version)
    served = _serve(project, serving)

    index = served.get("/builds").body.decode()

    assert f"attached, build commit {str(outcome.commit)[:12]}" in index and "job directory" not in index
    assert served.get(f"/v/{version}/{VIEWER_PAGE}").body == _attached_bytes(project, commit, VIEWER_PAGE)


# PR #1407 review r1: each answer judges the build again, and every part of it.


def _second_version(project: World) -> tuple[str, pygit2.Oid]:
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text() + "\nA second version.\n")
    second = saved(project.save("again", version="0.2.0"))
    return second.version, second.version_commit


def _rebuilt(
    project: World,
    build: pygit2.Oid,
    version_commit: pygit2.Oid,
    edit: Callable[[pygit2.Repository, pygit2.Index], None],
) -> pygit2.Oid:
    """A copy of the build commit ``build`` with ``edit`` made to its files, on ``version_commit``, which the build
    ref of that version then names."""
    repo = pygit2.Repository(str(project.root))
    commit = repo.get(build)
    assert isinstance(commit, pygit2.Commit)
    index = pygit2.Index()
    index.read_tree(commit.tree)
    edit(repo, index)
    signature = pygit2.Signature("benchhand", "benchhand@localhost")
    rebuilt = repo.create_commit(
        None, signature, signature, "edited", index.write_tree(repo), [version_commit]
    )
    repo.references.create(build_ref(project.open().project_id, version_commit), rebuilt, force=True)
    return rebuilt


def _raw(port: int, target: str) -> bytes:
    """The status line of the answer to a request for ``target`` as sent, which ``http.client`` would refuse."""
    with socket.create_connection((LOOPBACK, port), timeout=10) as connection:
        connection.sendall(f"GET {target} HTTP/1.0\r\n\r\n".encode())
        return connection.makefile("rb").readline()


def _put(repo: pygit2.Repository, index: pygit2.Index, path: str, data: bytes) -> None:
    index.add(pygit2.IndexEntry(path, repo.create_blob(data), pygit2.enums.FileMode.BLOB))


def test_an_attached_build_whose_large_file_goes_after_the_index_was_shown_is_no_longer_served(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index shown once, then the viewer's large file removed: the index links no build of the version any
    more, and the report, whose own bytes are intact, is 404 too, since the build isn't whole."""
    project, version, _ = lamp
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    done = _build(project, version)
    assert not isinstance(attach(project.open(), done), Finding)
    viewer = (done.job.folder / VIEWER_PAGE).read_bytes()
    large = project_store_dir(_store(project), project.open().project_id) / "large"
    served = _serve(project, serving)
    assert served.links() == [f"/v/{version}/{VIEWER_PAGE}", f"/v/{version}/{REPORT_PAGE}"]

    (large / hashlib.sha256(viewer).hexdigest()).unlink()
    report = served.get(f"/v/{version}/{REPORT_PAGE}")

    assert served.links() == []
    assert report.status == 404 and b"isn't whole" in report.body


def test_a_build_ref_moved_to_another_version_s_build_shows_no_build_of_its_own_version(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """With version A's attached build shown, version B's build ref set to A's build commit: B has no kept build
    and its viewer is 404; A is shown as before."""
    project, version, _ = lamp
    outcome = attach(project.open(), _build(project, version))
    assert not isinstance(outcome, Finding) and outcome is not None
    second, second_commit = _second_version(project)
    served = _serve(project, serving)
    assert served.links() == [f"/v/{version}/{VIEWER_PAGE}", f"/v/{version}/{REPORT_PAGE}"]

    repo = pygit2.Repository(str(project.root))
    repo.references.create(build_ref(project.open().project_id, second_commit), outcome.commit)
    index = served.get("/builds").body.decode()
    viewer = served.get(f"/v/{second}/{VIEWER_PAGE}")

    assert served.links() == [f"/v/{version}/{VIEWER_PAGE}", f"/v/{version}/{REPORT_PAGE}"]
    assert "its parent isn&#x27;t the version commit" in index
    assert viewer.status == 404 and b"has no kept build" in viewer.body


def test_a_job_directory_whose_outputs_present_finds_no_output_is_never_shown(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """An unattached build whose passing ``outputs_present`` reports ``{"outputs": []}``, its receipt's checks digest
    updated to match and every output untouched: no build is linked, and the viewer is 404."""
    project, version, _ = lamp
    done = _build(project, version)
    checks_file, receipt_file = done.job.folder / "checks.json", done.job.folder / "receipt.json"
    checks = json.loads(checks_file.read_bytes())
    present = [each for each in checks["checks"] if each["check"] == "outputs_present"]
    assert [each["status"] for each in present] == ["pass"]
    present[0]["report"] = {"outputs": []}
    data = json.dumps(checks).encode()
    checks_file.write_bytes(data)
    receipt = json.loads(receipt_file.read_bytes())
    receipt["checks_sha256"] = hashlib.sha256(data).hexdigest()
    receipt_file.write_bytes(json.dumps(receipt).encode())
    served = _serve(project, serving)

    index = served.get("/builds").body.decode()
    viewer = served.get(f"/v/{version}/{VIEWER_PAGE}")

    assert served.links() == []
    assert "doesn&#x27;t find the planned output env/lock.txt" in index
    assert viewer.status == 404 and b"has no kept build" in viewer.body


def _fake_jobs(project: World, done: BuildDone, count: int) -> list[Path]:
    """``count`` job directories newer than ``done``'s, each with only a receipt of its contract, of another commit."""
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    receipt["recipe"]["version_commit"] = "0" * 40
    folders = []
    for job_id in sorted(new_ulid() for _ in range(count)):
        folder = project.folder / JOB_DIRS / f"{JOB_DIR_PREFIX}{job_id}"
        folder.mkdir()
        (folder / "receipt.json").write_bytes(json.dumps({**receipt, "job_id": job_id}).encode())
        folders.append(folder)
    return folders


def test_more_newer_job_directories_than_the_scan_reads_say_discovery_is_incomplete_never_that_there_is_none(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """A whole unattached build with :data:`SCAN_LIMIT` newer job directories of another commit: the version says
    only the newest were looked at, never that it has no build with a receipt; with one of them gone the build is
    within the scan again, and shown."""
    project, version, _ = lamp
    done = _build(project, version)
    fakes = _fake_jobs(project, done, SCAN_LIMIT)
    served = _serve(project, serving)

    beyond = served.get("/builds").body.decode()
    shutil.rmtree(fakes[0])
    within = served.get("/builds").body.decode()

    assert "no build with a receipt yet" not in beyond
    assert f"only the {SCAN_LIMIT} newest job directories were looked at" in beyond
    assert served.links() == [f"/v/{version}/{VIEWER_PAGE}", f"/v/{version}/{REPORT_PAGE}"]
    assert f"job directory {done.job_id}, not attached" in within


def test_an_attached_build_whose_tree_holds_a_link_or_a_row_over_the_cap_is_not_whole(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving
) -> None:
    """The build commit's viewer entry made a link to the same bytes: no build, and the viewer is 404, never served
    as a regular output. Then a receipt and checks that list the viewer at over 1 GiB: refused by its size, before
    any output's bytes are read."""
    project, version, commit = lamp
    outcome = attach(project.open(), _build(project, version))
    assert not isinstance(outcome, Finding) and outcome is not None
    served = _serve(project, serving)
    repo = pygit2.Repository(str(project.root))
    build = repo.get(outcome.commit)
    assert isinstance(build, pygit2.Commit)

    def linked(repo: pygit2.Repository, index: pygit2.Index) -> None:
        index.add(pygit2.IndexEntry(VIEWER_PAGE, build.tree[VIEWER_PAGE].id, pygit2.enums.FileMode.LINK))

    _rebuilt(project, outcome.commit, commit, linked)
    link = served.get(f"/v/{version}/{VIEWER_PAGE}")

    def over(repo: pygit2.Repository, index: pygit2.Index) -> None:
        checks = json.loads(build.tree["checks.json"].data)  # type: ignore[attr-defined]
        receipt = json.loads(build.tree["receipt.json"].data)  # type: ignore[attr-defined]
        present = next(each for each in checks["checks"] if each["check"] == "outputs_present")
        for row in (*receipt["outputs"], *present["report"]["outputs"]):
            if row["role"] == VIEWER_PAGE:
                row["size"] = OUTPUT_MAX_BYTES + 1
        data = json.dumps(checks).encode()
        receipt["checks_sha256"] = hashlib.sha256(data).hexdigest()
        _put(repo, index, "checks.json", data)
        _put(repo, index, "receipt.json", json.dumps(receipt).encode())

    _rebuilt(project, outcome.commit, commit, over)
    index = served.get("/builds").body.decode()

    assert link.status == 404 and b"viewer/index.html isn't a regular file" in link.body
    assert served.links() == []
    assert f"over the {OUTPUT_MAX_BYTES} a build measures" in index


def test_a_linked_large_folder_and_a_target_that_is_no_path_get_an_answer_and_a_glb_its_type(
    lamp: tuple[World, str, pygit2.Oid], serving: Serving, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A GLB of the build is served as ``model/gltf-binary``. ``<C>/large`` swapped for a link to its own copy: the
    pointer's output is 404 with a reason, not a closed connection. A request target that isn't a path is 400."""
    project, version, commit = lamp
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    assert not isinstance(attach(project.open(), _build(project, version)), Finding)
    found = attached_build(_store(project), project.open().project_id, commit)
    assert not isinstance(found, Finding)
    glb = next(row["role"] for row in found.receipt["outputs"] if row["role"].endswith(".glb"))
    served = _serve(project, serving)
    typed = served.get(f"/v/{version}/{glb}")
    large = project_store_dir(_store(project), project.open().project_id) / "large"
    large.rename(large.with_name("large.real"))
    large.symlink_to(large.with_name("large.real"))

    linked = served.get(f"/v/{version}/{VIEWER_PAGE}")
    targets = [_raw(served.port, target) for target in ("http://[/", "*")]

    assert (typed.status, typed.kind) == (200, "model/gltf-binary")
    assert linked.status == 404 and b"a link" in linked.body
    assert all(each.startswith(b"HTTP/1.0 400 ") for each in targets), targets


@pytest.mark.parametrize("gone", [BrokenPipeError, ConnectionResetError, TimeoutError])
def test_a_client_that_leaves_mid_answer_ends_quietly(
    gone: type[OSError],
    tmp_path: Path,
    serving: Serving,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The standard library prints a handler's error with its traceback to stderr; a CLI reading stderr (or a test of
    # one) then sees a traceback no command raised.
    server = _serve(world(tmp_path), serving).host._server  # noqa: SLF001
    try:
        raise gone
    except OSError:
        server.handle_error(None, ("127.0.0.1", 1))
    assert capsys.readouterr().err == ""
    assert [r for r in caplog.records if r.name == "benchhand_core.preview.host"] == []


def test_any_other_connection_error_goes_to_the_log_with_its_traceback(
    tmp_path: Path, serving: Serving, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    server = _serve(world(tmp_path), serving).host._server  # noqa: SLF001
    try:
        raise ValueError("a handler bug")
    except ValueError:
        server.handle_error(None, ("127.0.0.1", 1))
    assert capsys.readouterr().err == ""
    [record] = [r for r in caplog.records if r.name == "benchhand_core.preview.host"]
    assert record.exc_info is not None
    assert record.exc_info[0] is ValueError
