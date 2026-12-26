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
import os
import re
import shutil
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import attach, attached_build
from benchhand_core.kernel.build_job import BuildDone
from benchhand_core.preview.host import (
    LOOPBACK,
    PORT_UNAVAILABLE,
    REPORT_PAGE,
    VIEWER_PAGE,
    PreviewHost,
    start,
)
from benchhand_core.project.open import NOT_OPENED, Refused
from benchhand_core.project.store import Store, find_store, project_store_dir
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
        index = self.get("/")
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

    index = served.get("/")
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

    before = served.get("/")
    viewer_before = served.get(f"/v/{version}/{VIEWER_PAGE}")
    aside.rename(receipt)
    after = served.get("/")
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

    index = served.get("/").body.decode()

    assert f"attached, build commit {str(outcome.commit)[:12]}" in index and "job directory" not in index
    assert served.get(f"/v/{version}/{VIEWER_PAGE}").body == _attached_bytes(project, commit, VIEWER_PAGE)
