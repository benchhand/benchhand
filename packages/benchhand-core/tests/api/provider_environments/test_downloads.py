# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Pinned files: the download, its bounds, redirects and the proxy."""

from __future__ import annotations

import base64
import errno
import itertools
import os
import selectors
import socket
import socketserver
import ssl
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.manifest_schema import PinnedFile
from benchhand_core.providers import (
    ManagedProvider,
    failure_finding,
)
from benchhand_core.providers.environments import downloads as downloads_module
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure
from benchhand_core.providers.environments.downloads import DownloadFailed, _proxy_for, download_pinned
from benchhand_core.providers.environments.key import (
    PinnedFileRef,
)
from benchhand_core.providers.environments.runner import ToolStopped
from benchhand_core.providers.environments.store import (
    environments_folder,
    locate_environment,
    provider_files_variables,
)
from running_support import Running

from ..wheel_support import lock_for, sha
from .support import (
    ENVIRONMENT_FAILED,
    UPSTREAM,
    FrozenClock,
    PinnedServer,
    builder_in,
    codes,
    freeze_clock,
    leftovers,
    load,
    partial_folders,
    request,
    solve,
    starter_building,
    starter_in,
)


def frozen_downloads(monkeypatch: pytest.MonkeyPatch) -> FrozenClock:
    """A clock that the builder, the runner and the download read their limits off, and that moves only when a test
    moves it: no stall of a loaded host passes a limit, and a limit passes when the test says so."""
    clock = freeze_clock(monkeypatch)
    monkeypatch.setattr(downloads_module, "time", clock)
    return clock


class ConnectProxy:
    """A loopback HTTP proxy that answers CONNECT: it logs each target and the headers, answers ``status`` (or the
    raw ``answer`` bytes) and, on a 200, tunnels the bytes both ways to the target. With ``stall``, it sends only
    ``answer`` and holds the connection open until it closes."""

    def __init__(
        self, status: str = "200 Connection established", *, answer: bytes | None = None, stall: bool = False
    ) -> None:
        self.status = status
        self.answer = answer
        self.stall = stall
        self.answered = threading.Event()
        self.release = threading.Event()
        self.targets: list[str] = []
        self.headers: list[dict[str, str]] = []
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                with suppress(OSError):
                    owner.tunnel(self.request)

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def tunnel(self, client: socket.socket) -> None:
        head = client.makefile("rb")
        request_line = head.readline().decode("latin-1").split()
        headers: dict[str, str] = {}
        while (line := head.readline().decode("latin-1").strip()) != "":
            name, _, value = line.partition(":")
            headers[name.strip()] = value.strip()
        self.targets.append(request_line[1])
        self.headers.append(headers)
        client.sendall(self.answer if self.answer is not None else f"HTTP/1.1 {self.status}\r\n\r\n".encode())
        if self.stall:
            self.answered.set()
            self.release.wait(60)
        if self.stall or self.answer is not None or not self.status.startswith("200"):
            return
        host, _, port = request_line[1].rpartition(":")
        with socket.create_connection((host, int(port))) as target, selectors.DefaultSelector() as selector:
            selector.register(client, selectors.EVENT_READ, target)
            selector.register(target, selectors.EVENT_READ, client)
            while events := selector.select(30):
                for key, _ in events:
                    data = key.fileobj.recv(65536)  # type: ignore[union-attr]
                    if not data:
                        return
                    key.data.sendall(data)

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(10)


@pytest.fixture
def connect_proxy() -> Iterator[ConnectProxy]:
    proxy = ConnectProxy()
    yield proxy
    proxy.close()


def failed_pinned_download(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, name: str, data: bytes, **options: Any
) -> tuple[EnvironmentBuilder, EnvironmentBuildFailure]:
    """The builder, and the failure of its build of a locked `synthpkg` with the one pinned file `name` of `data`."""
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin(name, data),))
    builder = builder_in(tmp_path, **options)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    return builder, raised.value


def test_pinned_file_whose_bytes_match_its_sha256_lands_in_the_files_folder_and_the_provider_sees_it(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    pinned = files_server.pin("ccx.bin", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(pinned,))
    built = builder_in(tmp_path).build(wanted)

    assert built.built
    assert (built.path / "files" / "ccx.bin").read_bytes() == UPSTREAM
    assert sorted(path.name for path in (built.path / "files").iterdir()) == ["ccx.bin"]
    assert files_server.requests == ["/ccx.bin"]
    refs = (PinnedFileRef("ccx.bin", sha(UPSTREAM)),)
    assert locate_environment(built.key, refs, cache=builder_in(tmp_path).cache).found is not None
    variables = provider_files_variables(built.path, refs)
    assert variables == {"BENCHHAND_PROVIDER_FILES": str(built.path / "files")}
    declared = load(tmp_path, "pinned")
    managed = ManagedProvider(declared, starter_in(built.path, declared, tmp_path, variables))
    try:
        outcome = solve(managed.lease(), tmp_path)
    finally:
        managed.close()
    assert outcome.result is not None
    assert outcome.result["output"]["files"] == str(built.path / "files")


def test_pinned_provider_without_files_has_no_variable_and_no_files_folder(
    tmp_path: Path, wheels: Path
) -> None:
    built = builder_in(tmp_path).build(request("synthpkg", lock=lock_for(wheels, "1.0")))
    assert provider_files_variables(built.path, ()) == {}
    assert not (built.path / "files").exists()


def test_pinned_file_that_does_not_match_its_sha256_is_refused_in_every_run_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", b"upstream, tampered with")
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    builder = builder_in(tmp_path)
    for _ in range(2):
        with pytest.raises(EnvironmentBuildFailure) as raised:
            builder.build(wanted)
        assert raised.value.state == "finished"
        assert raised.value.message == "the file ccx.bin doesn't hash to its pinned sha256"
        assert leftovers(builder, "ccx.bin") == []
        assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []
    assert files_server.requests == ["/ccx.bin", "/ccx.bin"]


def test_pinned_file_that_does_not_match_gives_unknown_hooks_with_provider_environment_failed(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", b"upstream, tampered with")
    pinned = files_server.pin("ccx.bin", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(pinned,))
    root = tmp_path / "project"
    root.mkdir()
    declared = load(tmp_path, "pinned")
    managed = ManagedProvider(declared, starter_building(builder_in(tmp_path), wanted, declared, root))
    try:
        outcome = solve(managed.lease(), root)
    finally:
        managed.close()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert (outcome.failure.diagnostic, outcome.failure.code) == (
        "provider-environment-failed",
        "infra.provider.environment_failed",
    )
    assert "ccx.bin" in failure_finding(outcome.failure, "pinned", "solver", "solve").message


@pytest.mark.parametrize("announced", [True, False], ids=["announced", "unannounced"])
def test_pinned_file_over_the_size_cap_fails_the_build_stopped_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, announced: bool
) -> None:
    data = b"y" * 5000
    if announced:
        files_server.serve("big.bin", data)
    else:
        files_server.serve_without_length("big.bin", len(data))
    builder, failure = failed_pinned_download(
        tmp_path, wheels, files_server, "big.bin", data, download_max_bytes=1000
    )
    assert failure.state == "stopped"
    assert failure.message == "the file big.bin is larger than the 1000-byte cap"
    assert leftovers(builder, "big.bin") == []
    assert partial_folders(builder) == []


def test_pinned_file_whose_transfer_is_interrupted_fails_the_build_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_then("cut.bin", 100, UPSTREAM[:10], hold=False)
    builder, failure = failed_pinned_download(tmp_path, wheels, files_server, "cut.bin", UPSTREAM)
    assert failure.state == "finished"
    assert leftovers(builder, "cut.bin") == []
    assert partial_folders(builder) == []


@pytest.mark.parametrize("stalls", ["before the answer", "in the body"])
def test_pinned_file_download_past_its_time_limit_fails_the_build_stopped_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch, stalls: str
) -> None:
    if stalls == "in the body":
        files_server.serve_then("slow.bin", 100, UPSTREAM[:10], hold=True)
    else:
        files_server.stall_before_the_answer("slow.bin")
    wanted = request(
        "synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("slow.bin", UPSTREAM),)
    )
    clock = frozen_downloads(monkeypatch)
    builder = builder_in(tmp_path, download_timeout_s=1.0)
    building = Running(lambda: builder.build(wanted))
    assert files_server.reached.wait(30)
    assert building.alive()  # the server holds the download and the limit has not passed
    clock.pass_limit(1.0)  # the download's 1 s, far short of the build's own limit
    raised = building.ended_with()
    assert isinstance(raised, EnvironmentBuildFailure)
    assert raised.state == "stopped"
    assert raised.message == "the download of slow.bin passed its time limit"
    assert leftovers(builder, "slow.bin") == []
    assert partial_folders(builder) == []


def test_pinned_file_download_ends_at_a_cancel_stopped_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_then("slow.bin", 100, UPSTREAM[:10], hold=True)
    wanted = request(
        "synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("slow.bin", UPSTREAM),)
    )
    builder = builder_in(tmp_path)
    cancel = threading.Event()
    building = Running(lambda: builder.build(wanted, cancel=cancel))
    assert files_server.reached.wait(30)  # the server holds the body open; its release is the test's end
    assert building.alive()
    cancel.set()
    raised = building.ended_with()  # with the server still holding the body: the cancel ended the download
    assert not files_server.release.is_set()
    assert isinstance(raised, EnvironmentBuildFailure)
    assert raised.state == "stopped"
    assert raised.message == "the download of slow.bin was cancelled"
    assert leftovers(builder, "slow.bin") == []
    assert partial_folders(builder) == []


@pytest.fixture
def silent_server() -> Iterator[tuple[int, threading.Event]]:
    """A TCP port on loopback that accepts one connection and never sends a byte, and the event its accept sets."""
    listener = socket.create_server(("127.0.0.1", 0))
    accepted = threading.Event()
    held: list[socket.socket] = []

    def accept() -> None:
        with suppress(OSError):
            held.append(listener.accept()[0])
            accepted.set()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    yield listener.getsockname()[1], accepted
    listener.close()
    for sock in held:
        sock.close()
    thread.join(10)


def test_pinned_file_download_ends_at_a_cancel_during_a_stalled_tls_handshake(
    tmp_path: Path, silent_server: tuple[int, threading.Event]
) -> None:
    port, accepted = silent_server
    pinned = PinnedFile(name="hs.bin", url=f"https://127.0.0.1:{port}/hs.bin", sha256=sha(UPSTREAM))
    cancel = threading.Event()
    # a time limit far past the wait below: only the cancel can end the download in time
    downloading = Running(
        lambda: download_pinned(pinned, tmp_path, timeout_s=600.0, max_bytes=1000, cancel=cancel)
    )
    assert accepted.wait(30)  # the server holds the handshake: it answers nothing, ever
    assert downloading.alive()
    cancel.set()
    raised = downloading.ended_with()
    assert isinstance(raised, ToolStopped)
    assert raised.reason == "the download of hs.bin was cancelled"
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_runs_no_thread_of_its_own(tmp_path: Path, files_server: PinnedServer) -> None:
    before = set(threading.enumerate())
    during: dict[str, Any] = {}

    def route(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(UPSTREAM[:10])
        handler.wfile.flush()
        # a quiet period: a thread the download wrongly starts while it waits on the body would show
        time.sleep(0.3)
        during["threads"] = set(threading.enumerate())
        during["handler"] = threading.current_thread()
        files_server.release.wait(60)

    files_server.routes["/slow.bin"] = route
    with pytest.raises(ToolStopped) as raised:
        download_pinned(
            files_server.pin("slow.bin", UPSTREAM),
            tmp_path,
            timeout_s=1.5,
            max_bytes=1000,
            cancel=threading.Event(),
        )
    assert raised.value.reason == "the download of slow.bin passed its time limit"
    assert during["threads"] - before - {during["handler"]} == set()
    assert set(threading.enumerate()) - before - {during["handler"]} == set()
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_never_replaces_a_file_already_under_its_name(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    (tmp_path / "ccx.bin").write_bytes(b"there first")
    with pytest.raises(DownloadFailed) as raised:
        download_pinned(
            files_server.pin("ccx.bin", UPSTREAM),
            tmp_path,
            timeout_s=10.0,
            max_bytes=1000,
            cancel=threading.Event(),
        )
    assert str(raised.value) == "the file ccx.bin would replace a file already in the files folder"
    assert (tmp_path / "ccx.bin").read_bytes() == b"there first"
    assert [path.name for path in tmp_path.iterdir()] == ["ccx.bin"]


def test_pinned_file_download_stops_at_the_build_deadline_before_its_own_limit(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    files_server.stall_before_the_answer("slow.bin")
    wanted = request(
        "synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("slow.bin", UPSTREAM),)
    )
    clock = frozen_downloads(monkeypatch)
    builder = builder_in(tmp_path, build_timeout_s=5.0, download_timeout_s=60.0)
    building = Running(lambda: builder.build(wanted))
    assert files_server.reached.wait(30)
    assert building.alive()
    clock.pass_limit(5.0)  # the build's 5 s have passed; the download's own 60 s have not
    raised = building.ended_with()
    assert isinstance(raised, EnvironmentBuildFailure)
    assert codes(raised) == ENVIRONMENT_FAILED
    assert raised.state == "stopped"
    assert raised.message == "the download of slow.bin passed its time limit"
    assert partial_folders(builder) == []


def test_pinned_file_download_follows_a_two_hop_https_redirect_without_reading_the_redirect_bodies(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.redirect("/ccx.bin", "/hop", unread_body=True)
    files_server.redirect("/hop", files_server.url("/asset/ccx.bin"), unread_body=True)
    files_server.serve("asset/ccx.bin", UPSTREAM)
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(files_server.pin("ccx.bin", UPSTREAM),))
    built = builder_in(tmp_path, download_timeout_s=10.0).build(wanted)
    assert (built.path / "files" / "ccx.bin").read_bytes() == UPSTREAM
    assert files_server.requests == ["/ccx.bin", "/hop", "/asset/ccx.bin"]


def test_pinned_file_redirect_to_http_is_refused(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    port = files_server.server.server_address[1]
    files_server.redirect("/ccx.bin", f"http://127.0.0.1:{port}/plain")
    builder, failure = failed_pinned_download(tmp_path, wheels, files_server, "ccx.bin", UPSTREAM)
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "finished"
    assert failure.message == "the download of ccx.bin was redirected to a URL that isn't https"
    assert files_server.requests == ["/ccx.bin"]
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_redirected_six_times_is_refused(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    hops = ["/ccx.bin", *(f"/hop{number}" for number in range(1, 7))]
    for here, there in itertools.pairwise(hops):
        files_server.redirect(here, there)
    files_server.serve("hop6", UPSTREAM)
    builder, failure = failed_pinned_download(tmp_path, wheels, files_server, "ccx.bin", UPSTREAM)
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "finished"
    assert failure.message == "the download of ccx.bin was redirected more than 5 times"
    assert files_server.requests == hops[:-1]
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_redirect_chain_past_the_time_limit_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    hops = ["/ccx.bin", "/hop1", "/hop2", "/hop3", "/hop4"]
    for here, there in itertools.pairwise(hops):
        files_server.redirect(here, there, delay=0.5)
    files_server.serve("hop4", UPSTREAM)
    builder, failure = failed_pinned_download(
        tmp_path, wheels, files_server, "ccx.bin", UPSTREAM, download_timeout_s=1.2
    )
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "stopped"
    assert failure.message == "the download of ccx.bin passed its time limit"
    assert "/hop4" not in files_server.requests
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_body_shorter_than_its_content_length_is_refused_even_when_the_prefix_matches(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_then("cut.bin", 100, UPSTREAM, hold=False)
    builder, failure = failed_pinned_download(tmp_path, wheels, files_server, "cut.bin", UPSTREAM)
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "finished"
    assert failure.message == f"the download of cut.bin ended after {len(UPSTREAM)} of its 100 bytes"
    assert leftovers(builder, "cut.bin") == []


@pytest.mark.parametrize("length", ["nineteen", "-19", "+19"])
def test_pinned_file_with_a_malformed_content_length_is_refused(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, length: str
) -> None:
    files_server.serve_with_headers("odd.bin", [("Content-Length", length)], UPSTREAM)
    builder, failure = failed_pinned_download(tmp_path, wheels, files_server, "odd.bin", UPSTREAM)
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "finished"
    assert failure.message == "the download of odd.bin failed: the server sent a malformed Content-Length"
    assert leftovers(builder, "odd.bin") == []


def test_pinned_file_chunked_past_the_size_cap_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    chunks = [b"z" * 400] * 4
    files_server.serve_chunked("big.bin", chunks)
    pinned = files_server.pin("big.bin", b"".join(chunks))
    wanted = request("synthpkg", lock=lock_for(wheels, "1.0"), files=(pinned,))
    builder = builder_in(tmp_path, download_max_bytes=1000)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(wanted)
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "stopped"
    assert raised.value.message == "the file big.bin is larger than the 1000-byte cap"
    assert leftovers(builder, "big.bin") == []


def test_pinned_files_whose_names_differ_only_in_case_are_refused_before_any_download(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    files_server.serve("CCX.bin", b"another file")
    files = (files_server.pin("ccx.bin", UPSTREAM), files_server.pin("CCX.bin", b"another file"))
    builder = builder_in(tmp_path)
    with pytest.raises(EnvironmentBuildFailure) as raised:
        builder.build(request("synthpkg", lock=lock_for(wheels, "1.0"), files=files))
    assert codes(raised.value) == ENVIRONMENT_FAILED
    assert raised.value.state == "finished"
    assert (
        raised.value.message == "the pinned files ccx.bin and CCX.bin have the same name when case is ignored"
    )
    assert files_server.requests == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []


@pytest.mark.parametrize("variable", ["https_proxy", "HTTPS_PROXY"])
def test_pinned_file_download_goes_through_the_proxy_the_environment_names_with_a_connect(
    tmp_path: Path,
    files_server: PinnedServer,
    connect_proxy: ConnectProxy,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
) -> None:
    monkeypatch.setenv(variable, f"http://127.0.0.1:{connect_proxy.port}")
    files_server.serve("ccx.bin", UPSTREAM)
    download_ccx(tmp_path, files_server)
    assert (tmp_path / "ccx.bin").read_bytes() == UPSTREAM
    assert connect_proxy.targets == [f"127.0.0.1:{files_server.server.server_address[1]}"]
    assert files_server.requests == ["/ccx.bin"]


def test_pinned_file_download_to_a_host_no_proxy_names_skips_the_proxy(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", f"http://127.0.0.1:{connect_proxy.port}")
    monkeypatch.setenv("no_proxy", "example.org,127.0.0.1")
    files_server.serve("ccx.bin", UPSTREAM)
    download_ccx(tmp_path, files_server)
    assert (tmp_path / "ccx.bin").read_bytes() == UPSTREAM
    assert connect_proxy.targets == []
    assert files_server.requests == ["/ccx.bin"]


def test_pinned_file_download_sends_the_proxy_credentials_of_the_url_in_the_connect(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", f"http://user:p%40ss@127.0.0.1:{connect_proxy.port}")
    files_server.serve("ccx.bin", UPSTREAM)
    download_ccx(tmp_path, files_server)
    expected = "Basic " + base64.b64encode(b"user:p@ss").decode()
    assert [headers.get("Proxy-Authorization") for headers in connect_proxy.headers] == [expected]


def test_pinned_file_redirect_opens_its_own_connect_to_the_proxy(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", f"http://127.0.0.1:{connect_proxy.port}")
    files_server.redirect("/ccx.bin", "/asset/ccx.bin")
    files_server.serve("asset/ccx.bin", UPSTREAM)
    download_ccx(tmp_path, files_server)
    port = files_server.server.server_address[1]
    assert connect_proxy.targets == [f"127.0.0.1:{port}", f"127.0.0.1:{port}"]
    assert files_server.requests == ["/ccx.bin", "/asset/ccx.bin"]
    assert (tmp_path / "ccx.bin").read_bytes() == UPSTREAM


def download_through(
    proxy_url: str, folder: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("https_proxy", proxy_url)
    download_ccx(folder, files_server)


def download_ccx(folder: Path, files_server: PinnedServer) -> None:
    """The download of the pinned file `ccx.bin`, with the bounds most of these tests use."""
    download_pinned(
        files_server.pin("ccx.bin", UPSTREAM),
        folder,
        timeout_s=10.0,
        max_bytes=1000,
        cancel=threading.Event(),
    )


def refused_proxy_url(
    proxy_url: str, folder: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> DownloadFailed:
    """The failure of a download through a proxy URL that isn't a valid `http://` one."""
    with pytest.raises(DownloadFailed) as raised:
        download_through(proxy_url, folder, files_server, monkeypatch)
    assert str(raised.value) == "the proxy in https_proxy is not a valid http:// URL"
    return raised.value


def chain_text(error: BaseException) -> str:
    """The text of ``error``, its cause and its context, each with its own cause and context."""
    texts: list[str] = []
    pending: list[BaseException | None] = [error]
    while pending:
        if (current := pending.pop()) is not None:
            texts.append(f"{current!r} {current}")
            pending += [current.__cause__, current.__context__]
    return "\n".join(texts)


def test_pinned_file_download_refused_by_the_proxy_reports_only_the_status_code(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = ConnectProxy(status="407 SYNTHREASON Proxy Authentication Required")
    try:
        with pytest.raises(DownloadFailed) as raised:
            download_through(f"http://127.0.0.1:{proxy.port}", tmp_path, files_server, monkeypatch)
    finally:
        proxy.close()
    assert str(raised.value) == "the proxy refused the tunnel (407)"
    assert "SYNTHREASON" not in chain_text(raised.value)
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_whose_proxy_answers_a_malformed_status_line_reports_no_part_of_it(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = ConnectProxy(answer=b"SYNTHMARK this is not http\r\n\r\n")
    try:
        with pytest.raises(DownloadFailed) as raised:
            download_through(f"http://127.0.0.1:{proxy.port}", tmp_path, files_server, monkeypatch)
    finally:
        proxy.close()
    assert str(raised.value) == "the proxy's answer to the tunnel request isn't an HTTP response"
    assert "SYNTHMARK" not in chain_text(raised.value)
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "value",
    ["https://127.0.0.1:3128", "socks5://127.0.0.1:1080", "http://127.0.0.1:0", "http://127.0.0.1:99999"],
)
def test_pinned_file_download_through_a_proxy_that_is_not_a_valid_http_url_fails_closed(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    refused_proxy_url(value, tmp_path, files_server, monkeypatch)
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_through_a_malformed_proxy_url_never_shows_its_password(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The unescaped "#" ends the authority at "user:SYNTHPASSWORD", so the port is "SYNTHPASSWORD".
    failure = refused_proxy_url(
        "http://user:SYNTHPASSWORD#rest@127.0.0.1:3128", tmp_path, files_server, monkeypatch
    )
    assert "SYNTHPASSWORD" not in chain_text(failure)
    assert failure.__cause__ is None
    assert failure.__context__ is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "value",
    ["http://synthuser:#rest@127.0.0.1:3128", "http://synth user:pw@127.0.0.1:3128"],
    ids=["fragment", "space"],
)
def test_pinned_file_download_through_a_proxy_url_with_a_fragment_or_a_space_never_shows_its_userinfo(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    failure = refused_proxy_url(value, tmp_path, files_server, monkeypatch)
    assert failure.__cause__ is None
    assert failure.__context__ is None
    for word in ("synthuser", "synth", "rest"):
        assert word not in chain_text(failure)
    assert files_server.requests == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "value",
    [
        "http://127.0.0.1:3128/path",
        "http://127.0.0.1:3128?query=1",
        "http://127.0.0.1:3128/#fragment",
        "http://bad_host:3128",
        "http://[not-an-address]:3128",
        "http://[::1:3128",
    ],
)
def test_pinned_file_proxy_url_with_a_path_query_fragment_or_bad_host_is_refused(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("https_proxy", value)
    with pytest.raises(DownloadFailed) as raised:
        _proxy_for("example.org", 443)
    assert str(raised.value) == "the proxy in https_proxy is not a valid http:// URL"
    assert raised.value.__context__ is None


@pytest.mark.parametrize(
    "value",
    ["http://127.0.0.1:3128", "http://127.0.0.1:3128/", "http://proxy.example-corp.org", "http://[::1]:3128"],
)
def test_pinned_file_plain_proxy_urls_are_accepted(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("https_proxy", value)
    assert _proxy_for("example.org", 443) is not None


@pytest.mark.parametrize(
    ("entry", "host", "bypassed"),
    [
        ("*", "example.org", True),
        ("*:8443", "example.org", False),  # only a bare * covers everything
        ("*.example.org", "www.example.org", False),
        ("[::1", "::1", False),  # a malformed entry covers nothing
        ("[::1]junk", "::1", False),
        ("[example.com]", "example.com", False),
        ("example.com:", "example.com", False),
        ("example.com:99999999", "example.com", False),
        ("example.com:0443", "example.com", True),  # a port compares as a number
        ("example.com:443", "www.example.com", True),
        ("example.com:8443", "www.example.com", False),
        ("0.2.1:443", "192.0.2.1", False),  # an IP address matches by address, not as a suffix
        ("192.0.2.1", "192.0.2.1", True),
        ("[0:0:0:0:0:0:0:1]", "::1", True),
        ("::1", "[::1]", True),
        ("example.com", "notexample.com", False),
    ],
)
def test_pinned_file_no_proxy_entries_match_by_address_or_label_and_a_malformed_one_covers_nothing(
    monkeypatch: pytest.MonkeyPatch, entry: str, host: str, bypassed: bool
) -> None:
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:3128")
    monkeypatch.setenv("no_proxy", entry)
    assert (_proxy_for(host, 443) is None) is bypassed


def test_pinned_file_proxy_repr_shows_neither_the_credentials_nor_the_header_that_holds_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("https_proxy", "http://user:SYNTHPASSWORD@127.0.0.1:3128")
    proxy = _proxy_for("example.org", 443)
    assert proxy is not None
    encoded = base64.b64encode(b"user:SYNTHPASSWORD").decode()
    assert repr(proxy) == "_Proxy(host='127.0.0.1', port=3128)"
    assert encoded not in repr(proxy)


def test_pinned_file_no_proxy_entry_with_a_port_covers_only_that_port_of_the_destination(
    tmp_path: Path, files_server: PinnedServer, connect_proxy: ConnectProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = files_server.server.server_address[1]
    files_server.serve("ccx.bin", UPSTREAM)
    monkeypatch.setenv("no_proxy", "127.0.0.1:9")  # another port: the proxy is used
    (tmp_path / "other").mkdir()
    download_through(f"http://127.0.0.1:{connect_proxy.port}", tmp_path / "other", files_server, monkeypatch)
    assert connect_proxy.targets == [f"127.0.0.1:{port}"]
    monkeypatch.setenv("no_proxy", f"127.0.0.1:{port}")  # this port: the proxy is skipped
    (tmp_path / "same").mkdir()
    download_through(f"http://127.0.0.1:{connect_proxy.port}", tmp_path / "same", files_server, monkeypatch)
    assert connect_proxy.targets == [f"127.0.0.1:{port}"]
    assert files_server.requests == ["/ccx.bin", "/ccx.bin"]


def test_pinned_file_no_proxy_matches_a_bracketed_ipv6_address_with_or_without_its_brackets_and_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:3128")
    covered: list[bool] = []
    for host, entry in [
        ("::1", "[::1]"),
        ("::1", "::1"),
        ("[::1]", "::1"),
        ("::1", "[::1]:8443"),
        ("::1", "[::1]:9"),
        ("::1", "example.org"),
    ]:
        monkeypatch.setenv("no_proxy", entry)
        covered.append(_proxy_for(host, 8443) is None)
    assert covered == [True, True, True, True, False, False]


@pytest.mark.parametrize("what", ["deadline", "cancel"])
def test_pinned_file_download_stops_while_the_proxy_has_sent_only_part_of_its_status_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    proxy = ConnectProxy(answer=b"HTTP/1.1 20", stall=True)
    cancel = threading.Event()
    clock = frozen_downloads(monkeypatch)
    monkeypatch.setenv("https_proxy", f"http://127.0.0.1:{proxy.port}")
    pinned = PinnedFile(name="px.bin", url="https://127.0.0.1:9/px.bin", sha256=sha(UPSTREAM))
    try:
        # the limit is 1.5 s on the stopped clock either way: a cancel that ends the download in time is not the limit
        downloading = Running(
            lambda: download_pinned(pinned, tmp_path, timeout_s=1.5, max_bytes=1000, cancel=cancel)
        )
        assert proxy.answered.wait(30)  # the proxy has sent its part of the line and holds the connection
        assert downloading.alive()
        if what == "deadline":
            clock.pass_limit(1.5)
        else:
            cancel.set()
        raised = downloading.ended_with()
    finally:
        proxy.close()
    assert isinstance(raised, ToolStopped)
    assert raised.reason == (
        "the download of px.bin passed its time limit"
        if what == "deadline"
        else "the download of px.bin was cancelled"
    )
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_download_cancelled_during_the_handshake_sends_no_request(
    tmp_path: Path, certificate: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, connections: list[str]
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*certificate)
    listener = socket.create_server(("127.0.0.1", 0))
    cancel = threading.Event()
    received: list[bytes] = []

    def serve() -> None:
        """Cancel once the client's hello arrives, then finish the handshake: the client is inside it."""
        with suppress(OSError):
            conn, _ = listener.accept()
            with conn:
                conn.recv(1, socket.MSG_PEEK)
                cancel.set()
                with context.wrap_socket(conn, server_side=True) as tls:
                    tls.settimeout(3)
                    received.append(tls.recv(4096))

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    pinned = PinnedFile(
        name="hs.bin", url=f"https://127.0.0.1:{listener.getsockname()[1]}/hs.bin", sha256=sha(UPSTREAM)
    )
    try:
        with pytest.raises(ToolStopped) as raised:
            download_pinned(pinned, tmp_path, timeout_s=10.0, max_bytes=1000, cancel=cancel)
        thread.join(10)
    finally:
        listener.close()
    assert raised.value.reason == "the download of hs.bin was cancelled"
    assert b"GET" not in b"".join(received)
    assert list(tmp_path.iterdir()) == []


def test_pinned_file_redirect_whose_handshake_uses_up_the_deadline_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, silent_server: tuple[int, threading.Event]
) -> None:
    port, accepted = silent_server
    files_server.redirect("/ccx.bin", f"https://127.0.0.1:{port}/ccx.bin")
    builder, failure = failed_pinned_download(
        tmp_path, wheels, files_server, "ccx.bin", UPSTREAM, download_timeout_s=1.5
    )
    assert accepted.is_set()
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "stopped"
    assert failure.message == "the download of ccx.bin passed its time limit"
    assert leftovers(builder, "ccx.bin") == []


def test_pinned_file_with_a_content_length_of_5000_digits_fails_the_build_stopped(
    tmp_path: Path, wheels: Path, files_server: PinnedServer
) -> None:
    files_server.serve_with_headers("huge.bin", [("Content-Length", "1" + "0" * 4999)], UPSTREAM)
    builder, failure = failed_pinned_download(
        tmp_path, wheels, files_server, "huge.bin", UPSTREAM, download_max_bytes=1000
    )
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "stopped"
    assert failure.message == "the file huge.bin is larger than the 1000-byte cap"
    assert leftovers(builder, "huge.bin") == []


def test_pinned_file_whose_staging_folder_cannot_be_made_fails_the_build_and_leaves_no_file(
    tmp_path: Path, wheels: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    make = tempfile.mkdtemp

    def disk_full(*args: Any, **kwargs: Any) -> str:
        if Path(kwargs.get("dir") or "").name == "files":
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return make(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkdtemp", disk_full)
    builder, failure = failed_pinned_download(tmp_path, wheels, files_server, "ccx.bin", UPSTREAM)
    assert codes(failure) == ENVIRONMENT_FAILED
    assert failure.state == "finished"
    assert failure.message == f"the file ccx.bin can't be staged: {os.strerror(errno.ENOSPC)}"
    assert files_server.requests == []
    assert leftovers(builder, "ccx.bin") == []
    assert partial_folders(builder) == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []
