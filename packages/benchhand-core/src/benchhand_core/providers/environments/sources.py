# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The package sources of a build's ``uv pip`` calls (spec 010, FR-030; PR #1581 review, the lead's ruling).

An environment key says where each distribution comes from. A lock that names its own ``--index-url`` says it; for
one that names none, benchhand decides the one index, the configured default: ``UV_DEFAULT_INDEX``, else
``UV_INDEX_URL``, else PyPI's, as uv reads them. Every ``uv pip`` call of the build (the index lookup, the compile
and the sync or install) gets ``--no-config`` and runs in an environment without any uv variable that names a
package source or a settings file (``UvCall``), but with that index as ``UV_DEFAULT_INDEX``: as a variable, not an
option, so a credential in its URL isn't on a command line other users can list. A lock that names its own index
gets no ``UV_DEFAULT_INDEX``, since uv puts it before the lock's own. So the lock's sources, or the one index the
key names, are the only ones uv sees.

What the key can't hold is refused, never ignored: a uv variable that adds a source (``UV_INDEX``,
``UV_EXTRA_INDEX_URL``, ``UV_FIND_LINKS``, ``UV_NO_INDEX``, ``UV_TORCH_BACKEND``), a source setting in a uv
settings file uv would read (``UV_CONFIG_FILE``, the user's and the system's ``uv.toml``, and the nearest
``uv.toml`` or ``pyproject.toml`` with a ``[tool.uv]`` table above the folder uv runs in; none with
``UV_NO_CONFIG`` set), and a default index that
``urllib.parse`` can't split or that two URL parsers could read as different hosts: one with a backslash, a space
or a control character, a fragment, or more than one ``@`` before its host. A settings file that can't be read, or
isn't a regular file, is refused too: benchhand can't tell what it names.

The key holds the default index without its user name and password: the scheme, host, port, path and query as
given. No refusal quotes a URL, which may hold a credential.
"""

from __future__ import annotations

import os
import stat
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

DEFAULT_INDEX = "https://pypi.org/simple"
"""The index uv uses when nothing configures one: the effective default of a lock that names none (FR-030)."""
DEFAULT_INDEX_VARIABLES = ("UV_DEFAULT_INDEX", "UV_INDEX_URL")
"""The environment variables that name uv's default index, in the order uv reads them."""
SOURCE_VARIABLES = ("UV_INDEX", "UV_EXTRA_INDEX_URL", "UV_FIND_LINKS", "UV_NO_INDEX", "UV_TORCH_BACKEND")
"""The environment variables that give uv a package source besides the default index, or take it away."""
CLEARED_VARIABLES = (*DEFAULT_INDEX_VARIABLES, *SOURCE_VARIABLES, "UV_CONFIG_FILE")
"""The variables removed from the environment of each ``uv pip`` call, which gets its sources as options."""
SOURCE_KEYS = ("index-url", "extra-index-url", "index", "find-links", "no-index", "torch-backend")
"""The settings of a uv settings file, at its top or in its ``[pip]`` table, that name a package source."""
CONFIG_CAP = 1024 * 1024
"""The most of a uv settings file read to look for a source setting."""
_ONE_INDEX = "set UV_DEFAULT_INDEX to the one index uv takes packages from"
_SCHEMES = ("http", "https", "file")
_TRUE = ("1", "true", "yes", "on", "t", "y")
"""The values of ``UV_NO_CONFIG`` uv reads as set."""


class SourceRefused(ValueError):
    """A uv setting benchhand can't key: ``setting`` names it, a variable or a settings file, and ``fix`` says how
    to name the one index instead."""

    def __init__(self, setting: str, why: str, fix: str) -> None:
        super().__init__(f"{setting} {why}")
        self.setting = setting
        self.fix = fix


def _bad_url(setting: str, why: str) -> SourceRefused:
    return SourceRefused(
        setting,
        why,
        f"Set {setting} to an http, https or file URL with no space, backslash, fragment or second @ before its "
        "host, or to an absolute folder.",
    )


def _unreadable(path: Path, why: str) -> SourceRefused:
    return SourceRefused(
        f"uv's settings file {path}",
        why,
        f"Make {path} a regular TOML file of at most {CONFIG_CAP} bytes, or remove it.",
    )


@dataclass(frozen=True)
class UvCall:
    """The package sources of one ``uv pip`` call: ``index``, the default index it is given, or None for one whose
    lock names its own, and always ``--no-config``."""

    index: str | None = None
    options: tuple[str, ...] = ("--no-config",)

    def environ(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        """The call's whole environment: the server's without uv's source and settings variables, then ``extra``,
        then ``UV_DEFAULT_INDEX`` when the call has an index."""
        environ = {**tool_environ(), **(extra or {})}
        if self.index is not None:
            environ["UV_DEFAULT_INDEX"] = self.index
        return environ


LOCK_SOURCES = UvCall()
"""The sources of a call given no default index: those its lock names, and none from uv's settings."""


@dataclass(frozen=True)
class UvSources:
    """The one default index of a build's ``uv pip`` calls: ``index_url`` as uv gets it, credentials and all, and
    ``keyed``, the same URL without its user name and password, which the key holds."""

    index_url: str
    keyed: str

    def call(self, *, names_index: bool) -> UvCall:
        """The sources of each ``uv pip`` call of a lock: the default index unless the lock ``names_index`` itself,
        which uv's default index would take the place of."""
        return UvCall(None if names_index else self.index_url)


def tool_environ(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """``environ``, by default the server's own, without the uv variables that name a source or a settings file."""
    base = os.environ if environ is None else environ
    return {name: value for name, value in base.items() if name not in CLEARED_VARIABLES}


def uv_sources(environ: Mapping[str, str], *, cwd: Path) -> UvSources:
    """The default index of an index-less lock under ``environ``, with ``cwd`` the folder uv runs in. Raises
    ``SourceRefused`` for any other source uv's environment or settings name, and for a default index that can't
    be keyed."""
    for name in SOURCE_VARIABLES:
        if environ.get(name, "").strip():
            raise SourceRefused(
                name,
                "names a package source besides the one default index",
                f"Unset {name}, and {_ONE_INDEX}.",
            )
    if environ.get("UV_NO_CONFIG", "").strip().lower() not in _TRUE:  # else uv reads no settings file
        for path in config_files(environ, cwd=cwd):
            _refuse_sources(path)
    for name in DEFAULT_INDEX_VARIABLES:
        if value := environ.get(name, "").strip():
            return UvSources(value, credential_free(value, name))
    return UvSources(DEFAULT_INDEX, DEFAULT_INDEX)


def credential_free(value: str, setting: str) -> str:
    """``value``, an index URL or an absolute folder, without the user name and password before its host. Raises
    ``SourceRefused``, naming ``setting``, for one ``urlsplit`` can't split or two URL parsers could read
    differently."""
    if any(char.isspace() or not char.isprintable() for char in value):
        raise _bad_url(setting, "holds a space or a control character")
    if "\\" in value:
        raise _bad_url(setting, "holds a backslash, which URL parsers split at different places")
    if value.startswith("/"):
        return value  # an absolute folder holds no credential
    try:
        parts = urlsplit(value)
        host, _ = parts.hostname, parts.port
    except ValueError:
        raise _bad_url(setting, "doesn't parse as a URL") from None
    prefix = f"{parts.scheme}://"
    if parts.scheme not in _SCHEMES or value[: len(prefix)].lower() != prefix:
        raise _bad_url(setting, "isn't an http, https or file URL, or an absolute folder")
    if "#" in value:
        raise _bad_url(setting, "holds a fragment")
    netloc = parts.netloc
    if netloc.count("@") > 1 or (parts.scheme == "file" and "@" in netloc):
        raise _bad_url(setting, "holds more than one @ before its host")
    if parts.scheme != "file" and not host:
        raise _bad_url(setting, "names no host")
    start = len(prefix)
    if value[start : start + len(netloc)] != netloc:
        raise _bad_url(setting, "doesn't parse as a URL")
    return value[:start] + netloc.rpartition("@")[2] + value[start + len(netloc) :]


def config_files(environ: Mapping[str, str], *, cwd: Path) -> tuple[Path, ...]:
    """The uv settings files uv would read for a ``uv pip`` call in ``cwd`` under ``environ``: ``UV_CONFIG_FILE``,
    the nearest project file above ``cwd``, the user's and the system's. Only the project file is checked to
    exist; the others may be absent."""
    files: list[Path] = []
    if given := environ.get("UV_CONFIG_FILE", "").strip():
        files.append(cwd / given)
    if (project := _project_file(cwd)) is not None:
        files.append(project)
    home = environ.get("XDG_CONFIG_HOME", "").strip()
    if home or environ.get("HOME", "").strip():
        files.append(Path(home or Path(environ["HOME"]) / ".config") / "uv" / "uv.toml")
    system = [Path(folder) for folder in environ.get("XDG_CONFIG_DIRS", "").split(":") if folder.strip()]
    files += [folder / "uv" / "uv.toml" for folder in system or [Path("/etc/xdg")]]
    files.append(Path("/etc/uv/uv.toml"))
    return tuple(files)


def _project_file(cwd: Path) -> Path | None:
    """The nearest ``uv.toml``, or ``pyproject.toml`` with a ``[tool.uv]`` table, in ``cwd`` or a folder above."""
    for folder in (cwd, *cwd.parents):
        if (folder / "uv.toml").exists():
            return folder / "uv.toml"
        pyproject = folder / "pyproject.toml"
        try:
            if "uv" in _table(_settings(pyproject), "tool"):
                return pyproject
        except FileNotFoundError:
            continue
    return None


def _refuse_sources(path: Path) -> None:
    """Raise ``SourceRefused`` when the settings file ``path`` names a package source. An absent file names none."""
    try:
        settings = _settings(path)
    except FileNotFoundError:
        return
    table = _table(_table(settings, "tool"), "uv") if path.name == "pyproject.toml" else settings
    for scope, values in (("", table), ("pip.", _table(table, "pip"))):
        if found := next((key for key in SOURCE_KEYS if key in values), None):
            raise SourceRefused(
                f"uv's settings file {path}",
                f"sets {scope}{found}, a package source",
                f"Remove {scope}{found} from {path}, and {_ONE_INDEX}.",
            )


def _table(settings: Mapping[str, object], key: str) -> Mapping[str, object]:
    """The table ``settings`` holds at ``key``, or an empty one when it holds none."""
    value = settings.get(key)
    return cast("Mapping[str, object]", value) if isinstance(value, dict) else {}


def _settings(path: Path) -> dict[str, object]:
    """The TOML of ``path``, read up to ``CONFIG_CAP`` from a regular file. Raises ``FileNotFoundError`` for an
    absent one and ``SourceRefused`` for one that can't be read."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except (FileNotFoundError, NotADirectoryError):
        raise FileNotFoundError(path) from None
    except OSError as error:
        raise _unreadable(path, f"can't be read ({error.strerror or error})") from None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise _unreadable(path, "isn't a regular file")
        data = _read_capped(descriptor)
    except OSError as error:
        raise _unreadable(path, f"can't be read ({error.strerror or error})") from None
    finally:
        os.close(descriptor)
    if len(data) > CONFIG_CAP:
        raise _unreadable(path, f"is over {CONFIG_CAP} bytes")
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise _unreadable(path, "isn't TOML that can be read") from None


def _read_capped(descriptor: int) -> bytes:
    """The bytes of the open file ``descriptor``, at most ``CONFIG_CAP + 1`` of them."""
    chunks: list[bytes] = []
    size = 0
    while size <= CONFIG_CAP and (chunk := os.read(descriptor, CONFIG_CAP + 1 - size)):
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)
