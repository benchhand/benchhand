# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The package sources of a build's ``uv pip`` calls (``sources.py``; spec 010, FR-030; PR #1581 review): the one
default index a lock that names none is keyed by and given, its credentials cut from the key, and every other uv
source refused by the setting's name."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_core.providers.environments.key import environment_key
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.providers.environments.sources import (
    CONFIG_CAP,
    SourceRefused,
    UvCall,
    credential_free,
    uv_sources,
)

A = "a" * 64


@pytest.mark.parametrize(
    ("environ", "given", "keyed"),
    [
        ({}, "https://pypi.org/simple", "https://pypi.org/simple"),
        (
            {"UV_INDEX_URL": "https://mirror.test/simple"},
            "https://mirror.test/simple",
            "https://mirror.test/simple",
        ),
        (
            {"UV_INDEX_URL": "https://old.test/simple", "UV_DEFAULT_INDEX": "https://new.test/simple"},
            "https://new.test/simple",
            "https://new.test/simple",
        ),
        ({"UV_DEFAULT_INDEX": "  "}, "https://pypi.org/simple", "https://pypi.org/simple"),
        (
            {"UV_INDEX_URL": "https://user:s3cret@mirror.test:8443/simple"},
            "https://user:s3cret@mirror.test:8443/simple",
            "https://mirror.test:8443/simple",
        ),
        (
            {"UV_INDEX_URL": "https://token@mirror.test/simple"},
            "https://token@mirror.test/simple",
            "https://mirror.test/simple",
        ),
        (
            {"UV_INDEX_URL": "https://mirror.test/simple?next=a@b"},
            "https://mirror.test/simple?next=a@b",
            "https://mirror.test/simple?next=a@b",
        ),
        (
            {"UV_INDEX_URL": "http://u:p@[::1]:3141/simple"},
            "http://u:p@[::1]:3141/simple",
            "http://[::1]:3141/simple",
        ),
        ({"UV_INDEX_URL": "file:///srv/index"}, "file:///srv/index", "file:///srv/index"),
        ({"UV_INDEX_URL": "/srv/index"}, "/srv/index", "/srv/index"),
    ],
    ids=[
        "none",
        "index-url",
        "default-index-wins",
        "blank",
        "password-cut",
        "token-cut",
        "at-in-query",
        "ipv6-port",
        "file-url",
        "folder",
    ],
)
def test_the_default_index_is_given_to_uv_whole_and_keyed_without_its_credentials(
    environ: dict[str, str], given: str, keyed: str, tmp_path: Path
) -> None:
    sources = uv_sources({**environ, "UV_NO_CONFIG": "1"}, cwd=tmp_path)
    assert (sources.index_url, sources.keyed) == (given, keyed)
    assert sources.call(names_index=False) == UvCall(given, ("--no-config",))
    assert sources.call(names_index=True) == UvCall(
        None, ("--no-config",)
    )  # uv puts it before the lock's own


@pytest.mark.parametrize(
    "value",
    [
        "http://one.test\\repo@two.test/simple",
        "http://a:p@w@mirror.test/simple",
        "http://u:p@[::1/simple",
        "https://mirror.test/simple#frag",
        "https://mirror.test/sim ple",
        "https://mirror.test/simple\t",
        "http:mirror.test/simple",
        "http:/mirror.test/simple",
        "http:///mirror.test/simple",
        "http://user@/simple",
        "http://mirror.test:99999/simple",
        "ftp://mirror.test/simple",
        "relative/index",
        "file://user@host/srv/index",
    ],
    ids=[
        "backslash",
        "two-at",
        "unparsable-host",
        "fragment",
        "space",
        "tab",
        "no-slashes",
        "one-slash",
        "three-slashes",
        "no-host",
        "bad-port",
        "other-scheme",
        "relative",
        "file-userinfo",
    ],
)
def test_a_default_index_two_parsers_could_read_differently_is_refused_without_quoting_it(value: str) -> None:
    """PR #1581 review, P0: the user-name regex cut ``http://one.test\\repo@two.test/simple`` to
    ``http://two.test/simple``, while uv's URL parser reads the backslash as a path separator and keeps
    ``one.test``. Such a spelling is refused, never normalised, and the refusal quotes no URL."""
    with pytest.raises(SourceRefused) as refused:
        credential_free(value, "UV_DEFAULT_INDEX")
    assert refused.value.setting == "UV_DEFAULT_INDEX"
    assert value not in f"{refused.value} {refused.value.fix}"
    assert refused.value.fix.startswith("Set UV_DEFAULT_INDEX to an http, https or file URL")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("UV_INDEX", "mirror=https://mirror.test/simple"),
        ("UV_EXTRA_INDEX_URL", "https://extra.test/simple"),
        ("UV_FIND_LINKS", "/srv/wheels"),
        ("UV_NO_INDEX", "1"),
        ("UV_TORCH_BACKEND", "cpu"),
    ],
)
def test_a_uv_variable_that_adds_a_source_is_refused_by_its_name(
    name: str, value: str, tmp_path: Path
) -> None:
    with pytest.raises(SourceRefused) as refused:
        uv_sources({"UV_DEFAULT_INDEX": "https://mirror.test/simple", name: value}, cwd=tmp_path)
    assert refused.value.setting == name
    assert (
        refused.value.fix
        == f"Unset {name}, and set UV_DEFAULT_INDEX to the one index uv takes packages from."
    )


@pytest.mark.parametrize(
    ("where", "text", "key"),
    [
        ("user", '[[index]]\nurl = "https://mirror.test/simple"\n', "index"),
        ("user", 'extra-index-url = ["https://extra.test/simple"]\n', "extra-index-url"),
        ("user", '[pip]\nfind-links = ["/srv/wheels"]\n', "pip.find-links"),
        ("config-file", 'index-url = "https://mirror.test/simple"\n', "index-url"),
        ("project-uv", "no-index = true\n", "no-index"),
        ("project-pyproject", '[tool.uv]\nindex-url = "https://mirror.test/simple"\n', "index-url"),
        ("system", '[pip]\ntorch-backend = "cpu"\n', "pip.torch-backend"),
    ],
    ids=[
        "index-table",
        "extra-index",
        "pip-find-links",
        "config-file",
        "project-uv-toml",
        "pyproject",
        "system",
    ],
)
def test_a_uv_settings_file_that_names_a_source_is_refused_by_its_path_and_key(
    tmp_path: Path, where: str, text: str, key: str
) -> None:
    """``--no-config`` keeps uv from reading the file, so benchhand refuses it rather than ignore what it names."""
    cwd = tmp_path / "project" / "cache" / "envs"
    cwd.mkdir(parents=True)
    environ = {"XDG_CONFIG_HOME": str(tmp_path / "xdg"), "XDG_CONFIG_DIRS": str(tmp_path / "etc")}
    path = {
        "user": tmp_path / "xdg" / "uv" / "uv.toml",
        "config-file": tmp_path / "given.toml",
        "project-uv": tmp_path / "project" / "uv.toml",
        "project-pyproject": tmp_path / "project" / "pyproject.toml",
        "system": tmp_path / "etc" / "uv" / "uv.toml",
    }[where]
    if where == "config-file":
        environ["UV_CONFIG_FILE"] = str(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SourceRefused) as refused:
        uv_sources(environ, cwd=cwd)
    assert refused.value.setting == f"uv's settings file {path}"
    assert str(refused.value).endswith(f"sets {key}, a package source")
    assert refused.value.fix.startswith(f"Remove {key} from {path}")
    assert (
        uv_sources({**environ, "UV_NO_CONFIG": "1"}, cwd=cwd).keyed == "https://pypi.org/simple"
    )  # uv reads none


def test_settings_files_that_name_no_source_and_a_pyproject_without_tool_uv_are_read_past(
    tmp_path: Path,
) -> None:
    cwd = tmp_path / "project" / "cache"
    cwd.mkdir(parents=True)
    (tmp_path / "project" / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    (tmp_path / "uv.toml").write_text('[[index]]\nurl = "https://far.test/simple"\n', encoding="utf-8")
    (tmp_path / "xdg" / "uv").mkdir(parents=True)
    (tmp_path / "xdg" / "uv" / "uv.toml").write_text('python-preference = "only-managed"\n', encoding="utf-8")
    environ = {"XDG_CONFIG_HOME": str(tmp_path / "xdg"), "XDG_CONFIG_DIRS": str(tmp_path / "etc")}
    with pytest.raises(SourceRefused) as refused:  # the nearest project file is the one uv reads
        uv_sources(environ, cwd=cwd)
    assert refused.value.setting == f"uv's settings file {tmp_path / 'uv.toml'}"
    (tmp_path / "project" / "uv.toml").write_text("", encoding="utf-8")  # a nearer one hides it
    assert uv_sources(environ, cwd=cwd).keyed == "https://pypi.org/simple"


@pytest.mark.parametrize("kind", ["fifo", "folder", "oversized", "not-toml"])
def test_a_settings_file_that_cant_be_read_is_refused_not_taken_as_naming_nothing(
    tmp_path: Path, kind: str
) -> None:
    path = tmp_path / "xdg" / "uv" / "uv.toml"
    path.parent.mkdir(parents=True)
    if kind == "fifo":
        os.mkfifo(path)  # no writer: a blocking open would wait for one
    elif kind == "folder":
        path.mkdir()
    elif kind == "oversized":
        path.write_bytes(b"#" * (CONFIG_CAP + 1))
    else:
        path.write_text("index-url = [", encoding="utf-8")
    with pytest.raises(SourceRefused) as refused:
        uv_sources(
            {"XDG_CONFIG_HOME": str(tmp_path / "xdg"), "XDG_CONFIG_DIRS": str(tmp_path / "etc")}, cwd=tmp_path
        )
    assert refused.value.setting == f"uv's settings file {path}"


def test_a_uv_pip_call_gets_no_source_variable_of_the_server_and_its_own_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cleared = (
        "UV_INDEX_URL",
        "UV_INDEX",
        "UV_EXTRA_INDEX_URL",
        "UV_FIND_LINKS",
        "UV_NO_INDEX",
        "UV_TORCH_BACKEND",
    )
    for name in (*cleared, "UV_DEFAULT_INDEX", "UV_CONFIG_FILE"):
        monkeypatch.setenv(name, "set")
    monkeypatch.setenv("UV_CACHE_DIR", "/kept")
    given = UvCall("https://user:s3cret@mirror.test/simple").environ({"UV_PYTHON": "3.11"})
    assert {name for name in given if name in (*cleared, "UV_CONFIG_FILE")} == set()
    assert (given["UV_DEFAULT_INDEX"], given["UV_CACHE_DIR"], given["UV_PYTHON"]) == (
        "https://user:s3cret@mirror.test/simple",
        "/kept",
        "3.11",
    )
    assert given["PATH"] == os.environ["PATH"]
    assert "UV_DEFAULT_INDEX" not in UvCall().environ()  # a lock that names its own index keeps it


def test_a_lock_with_no_index_is_keyed_by_the_configured_index_and_a_credential_changes_no_key(
    tmp_path: Path,
) -> None:
    """A mirror holds other bytes than PyPI's only by mistake, but the key says where each distribution came from
    (FR-030): the same lock text under two configured indexes gives two keys, and a credential changes neither."""
    lock = f"numpy==2.1.0 --hash=sha256:{A}\n"

    def keyed(environ: dict[str, str]) -> str:
        sources = uv_sources({**environ, "UV_NO_CONFIG": "1"}, cwd=tmp_path)
        resolved = parse_resolved_set(lock, default_index=sources.keyed)
        return environment_key("3.12.3", "linux-x86_64", resolved, ()).digest

    mirror = keyed({"UV_INDEX_URL": "https://mirror.test/simple"})
    assert keyed({}) != mirror
    assert keyed({"UV_INDEX_URL": "https://user:s3cret@mirror.test/simple"}) == mirror
    assert (
        keyed({"UV_INDEX_URL": "https://mirror.test/simple?token=t"}) != mirror
    )  # the query is part of the URL
