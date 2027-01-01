# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A FreeCAD provider's addons: each fetched as the HTTPS archive of its pinned commit through spec 010's streaming
fetch, checked by the lock's sha256 and extracted into ``Mod/<addon>/``, with no git (spec 015, F4; FR-020, FR-021,
FR-059, FR-067, FR-070; research R7).

A local HTTPS server, with a certificate only these tests trust, stands in for GitHub's codeload."""

from __future__ import annotations

import errno
import hashlib
import io
import math
import os
import ssl
import subprocess
import tarfile
import threading
from collections.abc import Callable, Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.manifest_schema import FreecadAddon
from benchhand_core.freecad import addons, limits
from benchhand_core.freecad.addons import AddonFailure, install_addons
from benchhand_core.freecad.lock import FreecadLock, read_lock
from benchhand_core.providers import sinks
from benchhand_core.providers.environments import downloads
from benchhand_core.providers.environments.builder import EnvironmentBuildFailure
from benchhand_core.providers.environments.store import MARKER_FILE
from clock_support import SteppedClock
from running_support import Running

SHEETMETAL = ("shaise", "FreeCAD_SheetMetal", "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c")
ASSEMBLY4 = ("Zolko-123", "FreeCAD_Assembly4", "0a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d")
Route = Callable[[BaseHTTPRequestHandler], None]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tarball(top: str, members: dict[str, bytes]) -> bytes:
    """A gzipped tar of ``members`` under the folder ``top``, as codeload serves a commit; a member whose name
    starts with ``/`` or ``..`` is written as it is."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        folder = tarfile.TarInfo(top)
        folder.type = tarfile.DIRTYPE
        bundle.addfile(folder)
        for name, data in members.items():
            info = tarfile.TarInfo(name if name.startswith(("/", "..")) else f"{top}/{name}")
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def codeload(owner: str, repo: str, commit: str) -> bytes:
    return tarball(f"{repo}-{commit}", {"InitGui.py": f"# {repo}\n".encode(), "README.md": b"an addon\n"})


def addon(owner: str, repo: str, commit: str) -> FreecadAddon:
    return FreecadAddon(url=f"https://github.com/{owner}/{repo}", commit=commit)


def lock_of(*entries: tuple[tuple[str, str, str], bytes]) -> FreecadLock:
    """The provider's lock, pinning each addon's archive at the sha256 of the bytes given."""
    lines = [
        f"{repo.lower()} @ https://codeload.github.com/{owner}/{repo}/tar.gz/{commit} --hash=sha256:{sha(data)}\n"
        for (owner, repo, commit), data in entries
    ]
    text = "".join(lines).encode()
    return read_lock(text, expected_sha256=sha(text))


class Codeload:
    """A local HTTPS server for commit archives: one route per path, and a log of what was asked."""

    def __init__(self, certificate: tuple[Path, Path]) -> None:
        self.routes: dict[str, Route] = {}
        self.requests: list[str] = []
        self.reached = threading.Event()
        self.release = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
                owner.requests.append(self.path)
                route = owner.routes.get(self.path)
                with suppress(OSError):
                    if route is None:
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    else:
                        route(self)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.socket = context.wrap_socket(
            self.server.socket, server_side=True, do_handshake_on_connect=False
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"https://127.0.0.1:{self.server.server_address[1]}"

    def serve(self, pinned: tuple[str, str, str], data: bytes) -> None:
        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)

        self.routes[path_of(pinned)] = route

    def stall(self, pinned: tuple[str, str, str]) -> None:
        """Announce a body, send ten bytes of it and hold the connection open until the test ends."""

        def route(handler: BaseHTTPRequestHandler) -> None:
            handler.send_response(200)
            handler.send_header("Content-Length", "1000000")
            handler.end_headers()
            handler.wfile.write(b"\x1f\x8b" + b"0" * 8)
            handler.wfile.flush()
            self.reached.set()
            self.release.wait(60)

        self.routes[path_of(pinned)] = route

    def close(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(10)


def path_of(pinned: tuple[str, str, str]) -> str:
    owner, repo, commit = pinned
    return f"/{owner}/{repo}/tar.gz/{commit}"


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A self-signed certificate for 127.0.0.1 and its key: only a test that trusts it can reach the server."""
    folder = tmp_path_factory.mktemp("certificate")
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2"]
        + ["-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"]
        + ["-keyout", str(key), "-out", str(cert)],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.fixture
def server(certificate: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> Iterator[Codeload]:
    monkeypatch.setenv("SSL_CERT_FILE", str(certificate[0]))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    for variable in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(variable, raising=False)
    codeload_server = Codeload(certificate)
    monkeypatch.setattr(addons, "CODELOAD", codeload_server.base)
    yield codeload_server
    codeload_server.close()


@pytest.fixture
def environment(tmp_path: Path) -> Path:
    """The environment's staging folder, as spec 010's builder makes it."""
    folder = tmp_path / "envs" / "key.partial-0000"
    folder.mkdir(parents=True)
    return folder


def install(environment: Path, lock: FreecadLock, *wanted: FreecadAddon, **bounds: Any) -> None:
    bounds.setdefault("timeout_s", 10.0)
    bounds.setdefault("cancel", threading.Event())
    install_addons(wanted, lock, environment, **bounds)


def tree(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*"))


def failure_of(environment: Path, lock: FreecadLock, *wanted: FreecadAddon, **bounds: Any) -> AddonFailure:
    with pytest.raises(AddonFailure) as raised:
        install(environment, lock, *wanted, **bounds)
    return raised.value


def assert_no_marker(environment: Path) -> None:
    assert not (environment / MARKER_FILE).exists()
    assert tree(environment) == []


def test_two_addon_archives_at_their_commits_extract_under_mod(server: Codeload, environment: Path) -> None:
    sheetmetal, assembly4 = codeload(*SHEETMETAL), codeload(*ASSEMBLY4)
    server.serve(SHEETMETAL, sheetmetal)
    server.serve(ASSEMBLY4, assembly4)
    lock = lock_of((SHEETMETAL, sheetmetal), (ASSEMBLY4, assembly4))

    install(environment, lock, addon(*SHEETMETAL), addon(*ASSEMBLY4))

    assert tree(environment) == [
        "Mod",
        "Mod/FreeCAD_Assembly4",
        "Mod/FreeCAD_Assembly4/InitGui.py",
        "Mod/FreeCAD_Assembly4/README.md",
        "Mod/FreeCAD_SheetMetal",
        "Mod/FreeCAD_SheetMetal/InitGui.py",
        "Mod/FreeCAD_SheetMetal/README.md",
    ]
    assert (environment / "Mod/FreeCAD_SheetMetal/InitGui.py").read_bytes() == b"# FreeCAD_SheetMetal\n"
    assert server.requests == [path_of(SHEETMETAL), path_of(ASSEMBLY4)]


def test_the_fetch_goes_through_spec_010s_streaming_fetch(
    server: Codeload, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-059: the archive comes through ``downloads.download_pinned``, with the fixed byte cap and the bounds."""
    assert addons.download_pinned is downloads.download_pinned
    calls: list[dict[str, Any]] = []

    def spy(pinned: Any, folder: Path, **bounds: Any) -> None:
        calls.append({"url": pinned.url, "sha256": pinned.sha256, **bounds})
        downloads.download_pinned(pinned, folder, **bounds)

    monkeypatch.setattr(addons, "download_pinned", spy)
    data = codeload(*SHEETMETAL)
    server.serve(SHEETMETAL, data)
    cancel = threading.Event()

    install(
        environment,
        lock_of((SHEETMETAL, data)),
        addon(*SHEETMETAL),
        timeout_s=7.0,
        cancel=cancel,
        build_due=99e9,
    )

    assert calls == [
        {
            "url": f"{server.base}{path_of(SHEETMETAL)}",
            "sha256": sha(data),
            "timeout_s": 7.0,
            "max_bytes": 536_870_912,
            "cancel": cancel,
            "build_due": 99e9,
        }
    ]


def test_an_archive_served_with_other_bytes_is_a_digest_mismatch_and_nothing_is_extracted(
    server: Codeload, environment: Path
) -> None:
    server.serve(SHEETMETAL, codeload("someone", "Other", SHEETMETAL[2]))
    lock = lock_of((SHEETMETAL, codeload(*SHEETMETAL)))

    failure = failure_of(environment, lock, addon(*SHEETMETAL))

    assert failure.kind == "freecad.addon_digest_mismatch"
    assert failure.finding.code == "freecad.addon_digest_mismatch"
    assert failure.state == "finished"
    assert_no_marker(environment)


def test_an_addon_missing_from_the_lock_is_refused_before_any_fetch(
    server: Codeload, environment: Path
) -> None:
    data = codeload(*SHEETMETAL)
    server.serve(SHEETMETAL, data)
    server.serve(ASSEMBLY4, codeload(*ASSEMBLY4))

    with pytest.raises(EnvironmentBuildFailure) as raised:
        install(environment, lock_of((SHEETMETAL, data)), addon(*SHEETMETAL), addon(*ASSEMBLY4))

    assert raised.value.message == (
        f"the lock pins no commit archive for the addon https://github.com/Zolko-123/FreeCAD_Assembly4 at {ASSEMBLY4[2]}"
    )
    assert server.requests == []
    assert_no_marker(environment)


@pytest.mark.parametrize("escaping", ["../escaped.txt", "/tmp/escaped-addon-member.txt"])  # noqa: S108 - a name in a tar
def test_an_archive_with_an_escaping_member_is_refused_and_nothing_is_written_outside_staging(
    server: Codeload, environment: Path, tmp_path: Path, escaping: str
) -> None:
    data = tarball(f"FreeCAD_SheetMetal-{SHEETMETAL[2]}", {"InitGui.py": b"#\n", escaping: b"out\n"})
    server.serve(SHEETMETAL, data)

    failure = failure_of(environment, lock_of((SHEETMETAL, data)), addon(*SHEETMETAL))

    assert failure.kind == "freecad.addon_extract_refused"
    assert failure.message == (
        f"the addon https://github.com/shaise/FreeCAD_SheetMetal at {SHEETMETAL[2]} wasn't installed: "
        f"the tar member {escaping!r} escapes the staging folder"
    )
    assert [path.name for path in tmp_path.rglob("escaped*")] == []
    assert not Path("/tmp/escaped-addon-member.txt").exists()  # noqa: S108 - the name the archive tried
    assert_no_marker(environment)


def test_an_archive_whose_files_alias_on_a_case_insensitive_volume_is_refused(
    server: Codeload, environment: Path
) -> None:
    """A git tree can hold ``Readme.md`` and ``README.md``; on a case-insensitive volume the second overwrites the
    first. The archive is refused on every volume, and nothing is placed under Mod."""
    data = tarball(f"FreeCAD_SheetMetal-{SHEETMETAL[2]}", {"Readme.md": b"one\n", "README.md": b"two\n"})
    server.serve(SHEETMETAL, data)

    failure = failure_of(environment, lock_of((SHEETMETAL, data)), addon(*SHEETMETAL))

    top = f"FreeCAD_SheetMetal-{SHEETMETAL[2]}"
    assert failure.kind == "freecad.addon_extract_refused"
    assert failure.message.endswith(
        f"the member '{top}/README.md' lands on '{top}/Readme.md' where case or Unicode normalization is ignored"
    )
    assert_no_marker(environment)


@pytest.mark.parametrize("failing", ["mkdir", "iterdir"])
def test_a_staging_folder_that_cant_be_made_or_read_is_a_typed_extract_refusal(
    server: Codeload, environment: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """A full disk when the extraction folder is made, or a read of it that fails, is
    ``freecad.addon_extract_refused``, not an ``OSError``, and the staging folder is still removed."""
    data = codeload(*SHEETMETAL)
    server.serve(SHEETMETAL, data)
    real = getattr(Path, failing)

    def fail(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == "tree" and self.parent.name.startswith(".addon-"):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, failing, fail)

    failure = failure_of(environment, lock_of((SHEETMETAL, data)), addon(*SHEETMETAL))

    assert failure.kind == "freecad.addon_extract_refused"
    assert failure.state == "finished"
    assert failure.message.endswith(
        "wasn't installed: its staging folder can't be used: No space left on device"
    )
    assert_no_marker(environment)


def test_a_transfer_past_the_patched_byte_cap_fails_the_fetch(
    server: Codeload, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = codeload(*SHEETMETAL)
    server.serve(SHEETMETAL, data)
    monkeypatch.setattr(limits, "ADDON_FETCH_MAX_BYTES", len(data) - 1)

    failure = failure_of(environment, lock_of((SHEETMETAL, data)), addon(*SHEETMETAL))

    assert failure.kind == "freecad.addon_fetch_failed"
    assert failure.message == (
        f"the addon https://github.com/shaise/FreeCAD_SheetMetal at {SHEETMETAL[2]} wasn't installed: "
        f"the file addon.tar.gz is larger than the {len(data) - 1}-byte cap"
    )
    assert failure.state == "stopped"
    assert_no_marker(environment)


def test_a_stalled_transfer_ends_at_the_fetch_timeout(
    server: Codeload, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.stall(SHEETMETAL)
    clock = SteppedClock()
    monkeypatch.setattr(
        downloads, "time", clock
    )  # the limits of the fetch read this clock, which the test moves

    fetching = Running(
        lambda: install(
            environment, lock_of((SHEETMETAL, b"x")), addon(*SHEETMETAL), timeout_s=1.0, build_due=math.inf
        )
    )
    assert server.reached.wait(30)
    assert fetching.alive()  # the server holds the transfer and the 1 s have not passed
    clock.now += 2.0
    failure = fetching.ended_with()

    assert isinstance(failure, AddonFailure)
    assert failure.kind == "freecad.addon_fetch_failed"
    assert failure.message.endswith("wasn't installed: the download of addon.tar.gz passed its time limit")
    assert failure.state == "stopped"
    assert_no_marker(environment)


def test_a_stalled_transfer_ends_at_the_build_deadline_when_that_comes_first(
    server: Codeload, environment: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.stall(SHEETMETAL)
    clock = SteppedClock()
    monkeypatch.setattr(downloads, "time", clock)

    fetching = Running(
        lambda: install(
            environment,
            lock_of((SHEETMETAL, b"x")),
            addon(*SHEETMETAL),
            timeout_s=600.0,
            build_due=clock.now + 1.0,
        )
    )
    assert server.reached.wait(30)
    assert fetching.alive()
    clock.now += 2.0  # the build's 1 s have passed; the fetch's own 600 s have not
    failure = fetching.ended_with()

    assert isinstance(failure, AddonFailure)
    assert failure.kind == "freecad.addon_fetch_failed"
    assert failure.message.endswith("wasn't installed: the download of addon.tar.gz passed its time limit")
    assert failure.state == "stopped"
    assert_no_marker(environment)


def test_a_cancelled_build_ends_the_fetch(server: Codeload, environment: Path) -> None:
    server.stall(SHEETMETAL)
    cancel = threading.Event()
    fetching = Running(
        lambda: install(
            environment, lock_of((SHEETMETAL, b"x")), addon(*SHEETMETAL), timeout_s=600.0, cancel=cancel
        )
    )
    assert server.reached.wait(30)
    assert fetching.alive()
    cancel.set()
    failure = fetching.ended_with()  # with the server still holding the transfer: the cancel ended the fetch

    assert not server.release.is_set()
    assert isinstance(failure, AddonFailure)
    assert failure.kind == "freecad.addon_fetch_failed"
    assert failure.message.endswith("wasn't installed: the download of addon.tar.gz was cancelled")
    assert failure.state == "stopped"
    assert_no_marker(environment)


def test_the_fetch_runs_no_git(
    server: Codeload, environment: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-021: with no git on PATH, and no process allowed at all, the addons still install."""
    data = codeload(*SHEETMETAL)
    server.serve(SHEETMETAL, data)
    empty = tmp_path / "no-git"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"a process was started: {args}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(os, "posix_spawn", refuse)

    install(environment, lock_of((SHEETMETAL, data)), addon(*SHEETMETAL))

    assert (environment / "Mod/FreeCAD_SheetMetal/InitGui.py").is_file()


def test_a_fetch_failure_is_a_typed_finding_with_its_kind_and_the_addons_url_and_commit(
    server: Codeload, environment: Path
) -> None:
    failure = failure_of(
        environment, lock_of((SHEETMETAL, b"x")), addon(*SHEETMETAL)
    )  # the server has no route

    message = (
        f"the addon https://github.com/shaise/FreeCAD_SheetMetal at {SHEETMETAL[2]} wasn't installed: "
        "the download of addon.tar.gz failed: the server answered 404"
    )
    assert (failure.kind, failure.url, failure.commit) == (
        "freecad.addon_fetch_failed",
        "https://github.com/shaise/FreeCAD_SheetMetal",
        SHEETMETAL[2],
    )
    assert failure.diagnostic == "provider-environment-failed"
    assert failure.message == message
    assert failure.finding.model_dump(mode="json", exclude_none=True) == {
        "code": "freecad.addon_fetch_failed",
        "severity": "error",
        "message": message,
        "action": "check the network and that the addon's host serves the commit's archive, then warm the provider again",
        "subject": f"https://github.com/shaise/FreeCAD_SheetMetal@{SHEETMETAL[2]}",
    }
    assert_no_marker(environment)


def test_a_fetch_failures_text_reaches_each_sink_as_written_cut_at_the_sinks_limit(
    server: Codeload, environment: Path
) -> None:
    """Spec 010 FR-073, FR-067: nothing is masked; the message is cut at ERROR_MESSAGE_BYTES and the subject at
    EXCERPT_BYTES, each keeping its start."""
    long_repo = ("shaise", "R" * 5000, SHEETMETAL[2])

    failure = failure_of(environment, lock_of((long_repo, b"x")), addon(*long_repo))

    full = f"the addon https://github.com/shaise/{'R' * 5000} at {SHEETMETAL[2]} wasn't installed: "
    assert failure.kind == "freecad.addon_fetch_failed"
    assert len(failure.message.encode()) == sinks.ERROR_MESSAGE_BYTES == 4096
    assert failure.message == full[:4096]
    assert failure.finding.message == failure.message
    assert failure.finding.subject == f"https://github.com/shaise/{'R' * 5000}"[:512]
    assert failure.url == f"https://github.com/shaise/{'R' * 5000}"
