# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The companion page as ``benchhand serve``'s front page (design-v8.8-m6 §M6.2; bead bhn-bn3w.9.5).

``benchhand_core/companion/`` is the page ``task companion`` builds from ``ui/companion``. These tests run the real
host on a free loopback port over a saved lamp-fdm and read it with the standard library's client: ``/`` is the page,
the index of the kept builds is at ``/builds``, every file of the page carries a content security policy that allows
its own origin only, and no path outside the page's own files, the builds' roles or the read API is served. The
file-listing rules (links, hidden names, the byte cap) are tested on a folder of the test's own, apart from the host.
The default run blocks sockets, so the module opts in."""

from __future__ import annotations

import http.client
import re
import threading
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from benchhand_core.preview import companion
from benchhand_core.preview.host import LOOPBACK, PreviewHost, start
from project.save_support import World, saved, world

pytestmark = pytest.mark.enable_socket


@dataclass
class Answer:
    status: int
    body: bytes
    headers: dict[str, str]


@dataclass
class Served:
    port: int

    def get(self, path: str, method: str = "GET", headers: dict[str, str] | None = None) -> Answer:
        connection = http.client.HTTPConnection(LOOPBACK, self.port, timeout=30)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return Answer(
                response.status,
                response.read(),
                {name.lower(): value for name, value in response.getheaders()},
            )
        finally:
            connection.close()


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Served, World]]:
    """The lamp saved once as 0.1.0, its host serving in a thread."""
    project = world(tmp_path_factory.mktemp("companion"), lamp=True)
    saved(project.save("the lamp", version="0.1.0"))
    host = start(project.folder)
    assert isinstance(host, PreviewHost), host
    thread = threading.Thread(target=host.serve, daemon=True)
    thread.start()
    yield Served(int(host.url.rsplit(":", 1)[1].rstrip("/"))), project
    host.stop()
    thread.join(10)
    assert not thread.is_alive()


def _page_files() -> list[str]:
    return sorted(
        each.relative_to(companion.ROOT).as_posix() for each in companion.ROOT.rglob("*") if each.is_file()
    )


def test_the_front_page_is_the_companion_and_its_files_are_served_exactly(lamp: tuple[Served, World]) -> None:
    """``/`` and ``/index.html`` are the built ``index.html``; each file it names is that file's exact bytes, with its
    own type; the page's files all answer, and nothing the built folder lacks does."""
    served, _ = lamp
    index = (companion.ROOT / "index.html").read_bytes()
    front, named = served.get("/"), served.get("/index.html")
    assert (front.status, front.body) == (200, index)
    assert (named.status, named.body) == (200, index)
    assert front.headers["content-type"] == "text/html; charset=utf-8"
    assert b"benchhand \xc2\xb7 companion" in index

    types = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
    files = _page_files()
    assert {"index.html", "app.js", "css/app.css", "css/tokens.css", "css/styles/kit.css"} <= set(files)
    for name in files:
        answer = served.get(f"/{name}")
        assert answer.status == 200, name
        assert answer.body == (companion.ROOT / name).read_bytes(), name
        want = types.get(Path(name).suffix)
        if want is not None:
            assert answer.headers["content-type"].startswith(want), name


def test_every_file_of_the_page_carries_the_policy_that_allows_its_own_origin_only(
    lamp: tuple[Served, World],
) -> None:
    """The header is the page's own ``meta`` policy with ``frame-ancestors`` added, which a ``meta`` can't hold; no
    source of it names another site, a wildcard or ``unsafe-*``; and the page loads from nowhere but its own files."""
    served, _ = lamp
    for name in ("/", "/app.js", "/css/app.css", "/vendor/fonts/ibm-plex-sans-latin-400-normal.woff2"):
        assert served.get(name).headers["content-security-policy"] == companion.POLICY, name
    index = (companion.ROOT / "index.html").read_text()
    meta = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', index)
    assert meta is not None
    assert companion.POLICY == f"{meta.group(1)}; frame-ancestors 'none'"
    for directive in companion.POLICY.split("; "):
        sources = directive.split()[1:]
        assert not [each for each in sources if "*" in each or "unsafe" in each or "://" in each], directive
        assert "'self'" in sources or sources in (["'none'"], ["blob:", "data:"]) or "blob:" in sources, (
            directive
        )
    # What the page names is in the folder, and none of it is another site.
    for ref in re.findall(r'(?:src|href)="([^"]+)"', index):
        if ref.startswith(("data:", "#")):
            continue
        assert "://" not in ref and (companion.ROOT / ref).is_file(), ref
    for css in companion.ROOT.rglob("*.css"):
        assert "://" not in re.sub(r"\/\*.*?\*\/", "", css.read_text(), flags=re.S), css.name


def test_the_builds_index_moved_to_builds_and_the_other_pages_stay(lamp: tuple[Served, World]) -> None:
    served, _ = lamp
    index = served.get("/builds")
    assert index.status == 200 and index.headers["content-type"] == "text/html; charset=utf-8"
    assert b"Project" in index.body and b"companion" not in index.body
    assert "content-security-policy" not in index.headers
    assert served.get("/builds", method="HEAD").body == b""
    assert served.get("/api/versions").status == 200
    assert served.get("/v/0.1.0/viewer/index.html").status == 404


@pytest.mark.parametrize(
    "path",
    [
        "/../README.md",
        "/%2e%2e/%2e%2e/Taskfile.yml",
        "/css/../../host.py",
        "/css/%2e%2e/%2e%2e/host.py",
        "/vendor/fonts/../../index.html",
        "/css/..%2f..%2fhost.py",
        "/%5c..%5chost.py",
        "/css\\app.css",
        "/css/",
        "/css",
        "/vendor",
        "/app.js%00",
        "/app.js/",
        "/.git/config",
        "/.hidden",
        "/css/.hidden",
        "//etc/passwd",
        "/etc/passwd",
        "/__init__.py",
        "/index.htm",
        "/INDEX.HTML",
        "/builds/",
        "/builds/x",
    ],
)
def test_a_path_outside_the_page_s_files_the_builds_and_the_api_is_404(
    lamp: tuple[Served, World], path: str
) -> None:
    served, _ = lamp
    answer = served.get(path)
    assert answer.status in (400, 404), path
    assert b"import" not in answer.body and b"<html" not in answer.body.lower(), path
    assert "content-security-policy" not in answer.headers


def test_a_request_aimed_at_another_site_reads_no_page(lamp: tuple[Served, World]) -> None:
    served, _ = lamp
    refused = served.get("/", headers={"Host": f"evil.example:{served.port}"})
    assert refused.status == 400 and b"<html" not in refused.body.lower()
    assert served.get("/app.js", headers={"Origin": "http://evil.example"}).status == 400


def test_serving_the_page_writes_nothing_in_the_project(lamp: tuple[Served, World]) -> None:
    served, project = lamp
    before = sorted(each for each in project.folder.rglob("*"))
    for name in ("/", "/app.js", "/builds", "/nothing"):
        served.get(name)
    assert sorted(project.folder.rglob("*")) == before


# ---- The file listing, on a folder of the test's own ----


def _folder(tmp_path: Path) -> Path:
    page = tmp_path / "page"
    (page / "css").mkdir(parents=True)
    (page / "index.html").write_text("<!doctype html>")
    (page / "css" / "a.css").write_text("a{}")
    return page


def test_a_regular_file_of_the_folder_is_served_with_its_type_and_the_index_is_the_front(
    tmp_path: Path,
) -> None:
    page = _folder(tmp_path)
    assert companion.page("/", page) == companion.Asset(b"<!doctype html>", "text/html; charset=utf-8")
    assert companion.page("/css/a.css", page) == companion.Asset(b"a{}", "text/css; charset=utf-8")
    (page / "data.bin").write_bytes(b"\x00")
    assert companion.page("/data.bin", page) == companion.Asset(b"\x00", "application/octet-stream")


def test_a_link_a_hidden_name_and_a_file_under_a_link_are_not_served(tmp_path: Path) -> None:
    page = _folder(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    (page / "link.txt").symlink_to(outside / "secret.txt")
    (page / "out").symlink_to(outside, target_is_directory=True)
    (page / ".hidden").write_text("h")
    (page / ".dir").mkdir()
    (page / ".dir" / "x.css").write_text("x")
    for path in (
        "/link.txt",
        "/out/secret.txt",
        "/.hidden",
        "/.dir/x.css",
        "/css/../link.txt",
        "/../outside/secret.txt",
    ):
        assert companion.page(path, page) is None, path


def test_a_file_over_the_cap_and_a_folder_that_is_missing_serve_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _folder(tmp_path)
    monkeypatch.setattr(companion, "MOST_BYTES", 2)
    assert companion.page("/css/a.css", page) is None
    assert companion.page("/index.html", page) is None
    assert companion.page("/", tmp_path / "missing") is None


def test_the_packaged_folder_is_the_built_one() -> None:
    """The wheel ships what is here: the page, its script, styles, fonts with their licences, and icons."""
    files = _page_files()
    assert "app.js" in files and "index.html" in files
    assert {
        "vendor/fonts/LICENSE-IBM-Plex-Sans",
        "vendor/fonts/LICENSE-IBM-Plex-Mono",
        "vendor/lucide/LICENSE",
    } <= set(files)
    assert not [
        name for name in files if "three@" in name or name.startswith(("node_modules", "fixtures", "api/"))
    ]


REPO_ROOT = Path(__file__).resolve().parents[4]
_NOTICE_LINE = re.compile(r"^Copyright (?:\(c\)|\u00a9) (\d{4}(?:-\d{4})?) (.+)$", re.MULTILINE)


def _banner() -> str:
    script = (companion.ROOT / "app.js").read_text(encoding="utf-8")
    return script[: script.index("*/")]


def _reuse_holders() -> set[str]:
    annotations = tomllib.loads((REPO_ROOT / "REUSE.toml").read_text(encoding="utf-8"))["annotations"]
    (entry,) = (
        a for a in annotations if a["path"] == "packages/benchhand-core/src/benchhand_core/companion/app.js"
    )
    return {holder for holder in entry["SPDX-FileCopyrightText"] if "Sjors Robroek" not in holder}


def test_the_script_banner_carries_ajv_s_mit_notice_in_full() -> None:
    """The generated validators import Ajv's runtime helpers, so Ajv's MIT licence travels with the script."""
    banner = _banner()
    assert "Ajv (https://github.com/ajv-validator/ajv)" in banner
    assert "Copyright (c) 2015-2021 Evgeny Poberezkin" in banner
    assert "Permission is hereby granted, free of charge, to any person obtaining a copy" in banner
    assert "fast-deep-equal (https://github.com/epoberezkin/fast-deep-equal)" in banner
    assert "Copyright (c) 2017 Evgeny Poberezkin" in banner


def test_reuse_lists_the_holder_of_every_notice_in_the_script_banner_and_no_other() -> None:
    """`reuse lint` reads REUSE.toml and the wheel reads the banner: the two hold the same third-party holders."""
    in_banner = {f"{years} {holder.strip()}" for years, holder in _NOTICE_LINE.findall(_banner())}
    assert in_banner == {
        "2010-2026 three.js authors",
        "2026 Arjun Barrett",
        "2015-2021 Evgeny Poberezkin",
        "2017 Evgeny Poberezkin",
    }
    assert _reuse_holders() == in_banner
