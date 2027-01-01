# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Renovate for every pin, and the recipes that keep a pinned download's sha256 current (bead bhn-5sk5).

The CLI tests fake the download: `pins.download._open` serves bytes from a dict, and everything after it (the
streaming hash, the scan, the rewrite, the exit code and the message) is the code `task pins-check` and
`task pins-refresh` run. The download tests run the real opener against a local TLS server."""

from __future__ import annotations

import http.server
import json
import re
import shutil
import ssl
import subprocess
import threading
import urllib.error
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from clock_support import SteppedClock
from pins import download
from pins.cli import main
from pins.download import sha256_of_url
from running_support import Running

ROOT = Path(__file__).resolve().parents[1]

CCX_URL = "https://www.dhondt.de/ccx_2.21.src.tar.bz2"
CCX_BYTES = b"ccx source bytes v2"
CCX_SHA = "8dffb395ec9c37d2a8b615803165570762f44e6aca19dcf84a0956c210adbd03"
FREECAD_URL = "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Linux-x86_64.AppImage"
FREECAD_BYTES = b"freecad appimage bytes"
FREECAD_SHA = "13ce5d60219a1d9ba150274f7ad25f6a97777a29ce6464676ab105750623e4d6"
STALE_SHA = "3770188f2b2afb697c0c5238caca76ea9483d244170012cf614925b476f22a7d"
LOCK_SHA = "f6ecd9378144c1b5525ac1aa5a91292284d0445d89ed8607d5bce52e97f852cc"

MANIFEST = f"""\
# A provider whose build downloads CalculiX.
name = "cad-app-freecad"

[environment]
kind = "freecad"

[environment.lock]
path = "locks/requirements.txt"
sha256 = "{LOCK_SHA}"

[[environment.files]]
name = "ccx_2.21.src.tar.bz2"
url = "{CCX_URL}"
sha256 = "{STALE_SHA}"  # the 2.21 source

[[environment.files]]
name = "FreeCAD.AppImage"
url = "{FREECAD_URL}"
sha256 = "{FREECAD_SHA}"
"""

SERVED = {CCX_URL: CCX_BYTES, FREECAD_URL: FREECAD_BYTES}


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Serve SERVED from `urlopen`; the returned list records each URL fetched, in order."""
    fetched: list[str] = []

    def fake_open(url: str, deadline: download.Deadline) -> FakeResponse:
        fetched.append(url)
        if url not in SERVED:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)  # type: ignore[arg-type]
        return FakeResponse(SERVED[url])

    monkeypatch.setattr(download, "_open", fake_open)
    return fetched


class FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.headers: dict[str, str] = {"Content-Length": str(len(data))}

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read1(self, size: int) -> bytes:
        chunk, self._data = self._data[:size], self._data[size:]
        return chunk


def write_manifest(root: Path, text: str = MANIFEST, provider: str = "cad-app") -> Path:
    path = root / "providers" / provider / "benchhand-provider.toml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return path


# Acceptance 1: a renovate.json at the repo root covers uv, pnpm, gomod, github-actions and a regex manager for each
# pinned download.


def renovate() -> dict[str, Any]:
    return json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))


def regex_managers_matching(text: str, path: str) -> list[dict[str, str]]:
    """The named groups of every match, by each custom manager whose file pattern matches `path`."""
    found: list[dict[str, str]] = []
    for manager in renovate()["customManagers"]:
        if not any(re.search(pattern.strip("/"), path) for pattern in manager["managerFilePatterns"]):
            continue
        for match_string in manager["matchStrings"]:
            for match in re.finditer(match_string.replace("(?<", "(?P<").replace("(?P<=", "(?<="), text):
                found.append(match.groupdict())
    return found


def test_renovate_json_at_the_root_covers_uv_pnpm_gomod_and_github_actions() -> None:
    config = renovate()

    assert (
        "github>sjors-agentic/ci-workflows//renovate/default" in config["extends"]
    )  # extends config:recommended, which turns on pep621 (uv.lock), npm (pnpm), gomod, github-actions
    assert "github>sjors-agentic/harness-kit" not in config["extends"]
    # The files those managers read exist, and none is in ignorePaths.
    for managed in [
        "uv.lock",
        "ui/pnpm-lock.yaml",
        "contracts/pnpm-lock.yaml",
        "site/pnpm-lock.yaml",
        "tools/celcheck/go.mod",
    ]:
        assert (ROOT / managed).is_file(), managed
    assert (ROOT / ".github" / "workflows" / "ci.yml").is_file()
    assert config["ignorePaths"] == [
        "**/node_modules/**",
        "**/vendor/**",
        "**/.venv/**",
        "**/third_party/**",
        ".specify/**",
        "reference/**",
        "research/**",
        "tests/fixtures/**",
    ]
    assert not (ROOT / ".github" / "renovate.json5").exists()  # one config, or Renovate reads only the first


def test_a_regex_manager_reads_each_pinned_download_url_in_a_manifest_and_in_the_freecad_list() -> None:
    freecad_list = f'[[versions.platforms]]\nurl = "{FREECAD_URL}"\nsha256 = "{FREECAD_SHA}"\n'

    in_manifest = regex_managers_matching(MANIFEST, "providers/cad-app/benchhand-provider.toml")
    in_list = regex_managers_matching(freecad_list, "freecad-versions.toml")

    release = {
        "depName": "FreeCAD/FreeCAD",
        "currentValue": "1.1.4",
        "asset": "FreeCAD_1.1.4-Linux-x86_64.AppImage",
    }
    assert release in in_manifest
    assert in_list == [release]
    # The CalculiX URL has no Renovate datasource, so no manager claims it; the nightly `pins-check` covers it.
    assert not any("ccx_2.21" in str(match) for match in in_manifest)


def test_a_regex_manager_reads_each_ci_workflows_scanner_pin_and_only_release_tags() -> None:
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    smoke = (ROOT / "tools" / "celcheck" / "wheel_smoke.py").read_text(encoding="utf-8")

    in_release = regex_managers_matching(release, ".github/workflows/release.yml")
    in_smoke = regex_managers_matching(smoke, "tools/celcheck/wheel_smoke.py")

    assert len(in_release) == 1
    assert in_smoke == in_release
    other = f'OLD_SCANNER_REF = "{in_smoke[0]["currentDigest"]}"  # {in_smoke[0]["currentValue"]}\n'
    assert regex_managers_matching(other, "tools/celcheck/wheel_smoke.py") == []
    # ci-workflows also publishes moving tags such as `v3`, which neither matcher could read back.
    [manager] = [
        manager
        for manager in renovate()["customManagers"]
        if manager.get("depNameTemplate") == "sjors-agentic/ci-workflows"
    ]
    extract = manager["extractVersionTemplate"].replace("(?<", "(?P<")
    assert re.search(extract, "v3.11.0")
    assert not re.search(extract, "v3")


def test_dependabot_version_updates_are_not_configured() -> None:
    assert not (ROOT / ".github" / "dependabot.yml").exists()
    assert not (ROOT / ".github" / "dependabot.yaml").exists()


# Acceptance 2: task pins-refresh rewrites a pinned entry's sha256 from the downloaded file.


def test_pins_refresh_rewrites_the_stale_sha256_from_the_downloaded_bytes(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_manifest(tmp_path)

    code = main(["refresh", "--root", str(tmp_path)])

    assert code == 0
    assert path.read_text(encoding="utf-8") == MANIFEST.replace(
        f'"{STALE_SHA}"', f'"{CCX_SHA}"'
    )  # comments kept
    assert served == [CCX_URL, FREECAD_URL]
    out = capsys.readouterr().out
    assert f"sha256 {STALE_SHA} -> {CCX_SHA}" in out
    assert "2 pinned downloads, 1 rewritten" in out


def test_pins_refresh_leaves_every_file_alone_when_a_download_fails(
    tmp_path: Path, served: list[str]
) -> None:
    broken = MANIFEST.replace(FREECAD_URL, "https://example.org/gone.AppImage")
    path = write_manifest(tmp_path, broken)

    code = main(["refresh", "--root", str(tmp_path)])

    assert code == 1
    assert path.read_text(encoding="utf-8") == broken


def test_pins_refresh_only_downloads_the_pins_that_differ_from_the_ref(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_manifest(tmp_path, MANIFEST.replace(STALE_SHA, CCX_SHA))
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    newer = "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.5/FreeCAD_1.1.5-Linux-x86_64.AppImage"
    SERVED[newer] = b"newer appimage bytes"
    try:
        path.write_text(path.read_text(encoding="utf-8").replace(FREECAD_URL, newer), encoding="utf-8")

        code = main(["refresh", "--root", str(tmp_path), "--since", "HEAD"])
    finally:
        del SERVED[newer]

    assert code == 0
    assert served == [newer]
    assert "2 pinned downloads" not in capsys.readouterr().out
    text = path.read_text(encoding="utf-8")
    assert f'url = "{newer}"\nsha256 = "' in text
    assert FREECAD_SHA not in text
    assert CCX_SHA in text


def test_pins_refresh_since_checks_a_new_pin_that_repeats_a_stale_url_and_hash(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    entry = f'[[environment.files]]\nname = "{{}}"\nurl = "{CCX_URL}"\nsha256 = "{STALE_SHA}"\n'
    write_manifest(tmp_path, entry.format("a"))
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    manifest = tmp_path / "providers" / "cad-app" / "benchhand-provider.toml"
    manifest.write_text(entry.format("a") + "\n" + entry.format("b"), encoding="utf-8")

    code = main(["check", "--root", str(tmp_path), "--since", "HEAD"])

    assert code == 1
    assert served == [CCX_URL]
    out = capsys.readouterr().out
    assert f"stale: {manifest}:9: {CCX_URL}" in out
    assert "1 of 1 pinned downloads have a stale sha256" in out


def test_pins_refresh_writes_no_file_when_a_later_file_cannot_be_rewritten(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    first = write_manifest(tmp_path, provider="a")
    repeated = MANIFEST.replace(
        f'sha256 = "{STALE_SHA}"  # the 2.21 source', f'sha256 = "{STALE_SHA}"  # {STALE_SHA}'
    )
    second = write_manifest(tmp_path, repeated, provider="b")

    code = main(["refresh", "--root", str(tmp_path)])

    assert code == 1
    assert "no longer holds the digest" in capsys.readouterr().out
    assert first.read_text(encoding="utf-8") == MANIFEST
    assert second.read_text(encoding="utf-8") == repeated


# Acceptance 3: a CI check fails on a stale hash and names the recipe.


def test_pins_check_fails_a_stale_hash_and_names_just_pins_refresh(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_manifest(tmp_path)

    code = main(["check", "--root", str(tmp_path)])

    assert code == 1
    assert path.read_text(encoding="utf-8") == MANIFEST  # a check never writes
    out = capsys.readouterr().out
    assert (
        f"stale: {path}:14: {CCX_URL} is pinned to sha256 {STALE_SHA}, but the download hashes to {CCX_SHA}"
        in out
    )
    assert "pins-check: 1 of 2 pinned downloads have a stale sha256. Run `task pins-refresh`" in out


def test_pins_check_passes_when_every_hash_matches(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    write_manifest(tmp_path, MANIFEST.replace(STALE_SHA, CCX_SHA))

    assert main(["check", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "pins-check: 2 pinned downloads match their sha256\n"


def test_pins_check_fails_when_a_download_fails(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    write_manifest(tmp_path, MANIFEST.replace(CCX_URL, "https://example.org/gone.tar.bz2"))

    assert main(["check", "--root", str(tmp_path)]) == 1
    assert (
        "pins check: https://example.org/gone.tar.bz2: download failed: HTTP Error 404: Not Found"
        in capsys.readouterr().out
    )


def test_pins_check_refuses_a_pin_it_cannot_place_instead_of_skipping_it(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    inline = f'[environment]\nkind = "uv"\nfiles = [{{ name = "a.tgz", url = "{CCX_URL}", sha256 = "{STALE_SHA}" }}]\n'
    write_manifest(tmp_path, inline)

    assert main(["check", "--root", str(tmp_path)]) == 1
    assert "has a layout this tool can't rewrite" in capsys.readouterr().out
    assert served == []


def test_pins_check_refuses_a_download_that_is_not_https(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    write_manifest(tmp_path, MANIFEST.replace("https://www.dhondt.de", "http://www.dhondt.de"))

    assert main(["check", "--root", str(tmp_path)]) == 1
    assert "a pinned download must use https" in capsys.readouterr().out
    assert served == []


# The real opener, against a local TLS server: the deadline, the size, the redirects.


class Stub:
    def __init__(self, server: http.server.ThreadingHTTPServer, release: threading.Event) -> None:
        self.server = server
        self.release = release
        self.routes: dict[str, Callable[[http.server.BaseHTTPRequestHandler], None]] = {}
        self.hits: list[str] = []

    def url(self, path: str) -> str:
        return f"https://127.0.0.1:{self.server.server_address[1]}{path}"


@pytest.fixture
def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, socket_enabled: None) -> Iterator[Stub]:
    if shutil.which("openssl") is None:
        pytest.skip("openssl is needed to make the stub server's certificate")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
         "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )  # fmt: skip
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert, key)
    client_context = ssl.create_default_context(cafile=str(cert))
    monkeypatch.setattr(ssl, "_create_default_https_context", lambda: client_context)
    holder: list[Stub] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            holder[0].hits.append(self.path)
            holder[0].routes[self.path](self)

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.socket = server_context.wrap_socket(server.socket, server_side=True)
    release = threading.Event()
    holder.append(Stub(server, release))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield holder[0]
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def send(handler: http.server.BaseHTTPRequestHandler, body: bytes, declared: int | None = None) -> None:
    handler.send_response(200)
    handler.send_header("Content-Length", str(len(body) if declared is None else declared))
    handler.end_headers()
    handler.wfile.write(body)
    handler.wfile.flush()


def redirect(handler: http.server.BaseHTTPRequestHandler, location: str) -> None:
    handler.send_response(302)
    handler.send_header("Location", location)
    handler.end_headers()


def test_a_download_hashes_the_bytes_it_is_served(stub: Stub) -> None:
    stub.routes["/f"] = lambda h: send(h, CCX_BYTES)

    assert sha256_of_url(stub.url("/f")) == CCX_SHA


def test_a_download_cut_short_of_its_content_length_is_refused(stub: Stub) -> None:
    stub.routes["/f"] = lambda h: send(h, CCX_BYTES[:5], declared=len(CCX_BYTES))

    with pytest.raises(download.PinsError, match=f"announced {len(CCX_BYTES)} bytes and sent 5"):
        sha256_of_url(stub.url("/f"))


def test_a_stalled_download_stops_at_the_deadline(stub: Stub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(download, "DEADLINE_SECONDS", 1)
    monkeypatch.setattr(
        download, "TIMEOUT_SECONDS", 600
    )  # a read that waited its own timeout would outlast the test
    clock = SteppedClock()
    monkeypatch.setattr(download, "time", clock)  # the deadline reads this clock, which the test moves
    asked: list[float] = []
    socket_timeout = download.Deadline.socket_timeout

    def noting(self: download.Deadline) -> float:
        asked.append(socket_timeout(self))
        return asked[-1]

    monkeypatch.setattr(download.Deadline, "socket_timeout", noting)
    held = threading.Event()

    def stall(handler: http.server.BaseHTTPRequestHandler) -> None:
        send(handler, b"0123456789", declared=1000)
        held.set()
        stub.release.wait(600)

    stub.routes["/f"] = stall
    downloading = Running(lambda: sha256_of_url(stub.url("/f")))
    assert held.wait(30)  # the server holds the body; the deadline has not passed on the stopped clock
    assert downloading.alive()
    clock.now += 2.0  # the 1 s deadline passes; the socket's wait is cut to what is left of it

    raised = downloading.ended_with()

    assert isinstance(raised, download.PinsError)
    assert "took longer than 1 s" in str(raised)
    assert asked == [1.0]  # the socket waits what is left of the deadline, not its own 600 s


def test_a_redirect_to_https_is_followed_without_reading_its_body(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(download, "TIMEOUT_SECONDS", 4)

    def redirect_with_endless_body(handler: http.server.BaseHTTPRequestHandler) -> None:
        handler.send_response(302)
        handler.send_header("Location", stub.url("/f"))
        handler.send_header("Content-Length", str(10**9))
        handler.end_headers()
        handler.wfile.write(b"x" * 100)
        handler.wfile.flush()
        stub.release.wait(30)

    stub.routes["/r"] = redirect_with_endless_body
    stub.routes["/f"] = lambda h: send(h, CCX_BYTES)

    assert sha256_of_url(stub.url("/r")) == CCX_SHA


def test_a_redirect_to_http_is_refused(stub: Stub) -> None:
    stub.routes["/r"] = lambda h: redirect(h, stub.url("/f").replace("https://", "http://"))

    with pytest.raises(download.PinsError, match="must use https"):
        sha256_of_url(stub.url("/r"))
    assert stub.hits == ["/r"]


def test_a_chain_of_more_than_five_redirects_is_refused(stub: Stub) -> None:
    for hop in range(10):
        stub.routes[f"/{hop}"] = lambda h, hop=hop: redirect(h, stub.url(f"/{hop + 1}"))  # type: ignore[misc]
    stub.routes["/10"] = lambda h: send(h, CCX_BYTES)

    with pytest.raises(download.PinsError, match="more than 5 redirects"):
        sha256_of_url(stub.url("/0"))
    assert stub.hits == ["/0", "/1", "/2", "/3", "/4", "/5"]


def test_a_chain_of_five_redirects_is_followed(stub: Stub) -> None:
    for hop in range(5):
        stub.routes[f"/{hop}"] = lambda h, hop=hop: redirect(h, stub.url(f"/{hop + 1}"))  # type: ignore[misc]
    stub.routes["/5"] = lambda h: send(h, CCX_BYTES)

    assert sha256_of_url(stub.url("/0")) == CCX_SHA
