# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures of the CLI tests: an edge built over a host whose user configuration directory is a scratch folder,
so no test reads the real user's ``benchhand.toml``."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

import benchhand_core
import pytest
import typer
import typer.rich_utils
from benchhand.cli import edge as edge_module
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge, Host, build_edge, parse_limit_options, read_invocation
from benchhand.flags import file_provider
from benchhand_core.middleware import BodyFactory
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from benchhand_core.providers.discovery import provider_roots
from benchhand_core.tools import wiring
from openfeature.provider import FeatureProvider
from repo_support import CHECKOUT
from rich.console import Console

MakeEdge = Callable[..., Edge]
REPO_ROOT = CHECKOUT


def _build_celcheck(tmp_path_factory: pytest.TempPathFactory, *tags: str) -> Path:
    """The compile tool built from ``tools/celcheck/`` with the build ``tags``. A missing ``go`` skips locally; in CI
    it fails, so the cases can't drop out unseen."""
    if shutil.which("go") is None:
        if os.environ.get("CI"):
            pytest.fail("go not installed: the compile cases need the compile tool, and CI installs go")
        pytest.skip("go not installed: run `mise install` to build the compile tool")
    out = tmp_path_factory.mktemp("celcheck") / "benchhand-celcheck"
    environment = {**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"}
    flags = [f"-tags={','.join(tags)}"] if tags else []
    subprocess.run(  # noqa: S603
        ["go", "build", "-trimpath", *flags, "-o", str(out), "."],  # noqa: S607
        cwd=REPO_ROOT / "tools" / "celcheck",
        env=environment,
        check=True,
    )
    return out


@pytest.fixture(scope="session")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The compile tool, built once per session from ``tools/celcheck/`` as spec 002's tests build it."""
    return _build_celcheck(tmp_path_factory)


@pytest.fixture(scope="session")
def celcheck_failing_sync(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The compile tool built with ``celcheck_fault_sync``, whose destination folder sync after the rename fails
    with EIO (``tools/celcheck/internal/bundle/fault_sync.go``): a fault injected at that one step."""
    return _build_celcheck(tmp_path_factory, "celcheck_fault_sync")


@pytest.fixture(autouse=True)
def private_user_state(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep HOME and the XDG folders in a folder of the test's own, and leave ``BENCHHAND_STATE_DIR`` unset: a
    chain call with no project writes its audit entry under the user state folder (spec 011, FR-045). The managed
    FreeCAD root lies in the data folder, so a FreeCAD installed on the host, or a root a lane exports, is never the
    one a test reads."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(home / name.lower()))
    monkeypatch.delenv("BENCHHAND_STATE_DIR", raising=False)
    for name in ("BENCHHAND_FREECAD_ROOT", "FREECADCMD"):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.fixture(autouse=True)
def no_process_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ``benchhand mcp``, run in the test's process, from setting the SDK up as the process's meter provider
    (ADR-0035): the API takes a provider once, so the first test that did would leave every later test of the same
    worker, such as the core's metric tests, with a reader that records nothing. The metrics tests pass their own
    environment to :func:`benchhand.metrics.readers_for` and :func:`benchhand.metrics.start`."""
    monkeypatch.setenv("BENCHHAND_METRICS", "off")
    monkeypatch.delenv("BENCHHAND_METRICS_OTLP", raising=False)


TERMINAL_COLUMNS = 200
"""The width of the help and error panels the tests read."""
TERMINAL_LINES = 50
"""Their height, which Rich wants with the width."""


@pytest.fixture(autouse=True)
def plain_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make Typer's error and help panels plain text at a fixed width. CI sets ``GITHUB_ACTIONS``, which makes
    Typer force a terminal, so Rich would add ANSI styling that splits the text a test looks for. ``TERM=dumb``
    turns the styling off and ``NO_COLOR`` backs it up; ``NO_COLOR`` alone leaves bold. Rich gives a forced ``dumb``
    terminal 80 columns whatever ``COLUMNS`` says (and whatever ``width`` alone says: it needs the height too), so the
    size is set on each console Typer makes. Without that, a help line wrapped in CI and not on a laptop
    (bead bhn-8vt9p)."""
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", str(TERMINAL_COLUMNS))
    make_console = typer.rich_utils._get_rich_console  # noqa: SLF001 - Typer's one place that builds its consoles

    def sized(stderr: bool = False) -> Console:
        console = make_console(stderr)
        console.size = (TERMINAL_COLUMNS, TERMINAL_LINES)
        return console

    monkeypatch.setattr(typer.rich_utils, "_get_rich_console", sized)


@pytest.fixture
def user_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The scratch user configuration directory, which ``main()`` also uses."""
    folder = tmp_path / "user-config"
    folder.mkdir()
    monkeypatch.setattr(edge_module, "user_config_path", lambda _name: folder)
    return folder


@pytest.fixture
def edge_environ() -> Mapping[str, str]:
    """The environment ``make_edge`` gives its host: empty, unless a test module overrides this fixture."""
    return {}


@pytest.fixture
def make_edge(
    tmp_path: Path, user_config_dir: Path, edge_environ: Mapping[str, str], monkeypatch: pytest.MonkeyPatch
) -> MakeEdge:
    """Build an edge as ``main()`` does, from ``argv`` of ``app`` in the current working directory. ``bodies``, when
    given, replace the wiring's body factories for the test, as the edge can't take bodies itself (FR-060).
    ``package_dir`` is the first folder of the ``package`` root, by default the production one, the ``benchhand_core``
    package, as ``Host.current()`` gives it; the built-in providers and the packaged CEL profiles follow it, as there.
    ``provider_dirs`` are the site-packages folders discovery searches for an installed provider's package. By default
    (``None``) they are this environment's, as ``Host.current()`` finds them (benchhand-kernel's two kernels); a tuple,
    even an empty one, replaces them. ``uv`` is the host's ``uv``, by default none, so no environment is built.
    ``environ``, when given, is the host's environment in place of ``edge_environ``."""

    def make(  # noqa: PLR0913 - the argv, then each part of the host a test may replace
        argv: Sequence[str] = (),
        *,
        app: typer.Typer = cli_app,
        provider: Callable[[], FeatureProvider] = file_provider,
        bodies: Mapping[str, BodyFactory] | None = None,
        registry_folder: Path | None = None,
        package_dir: Path | None = None,
        provider_dirs: tuple[Path, ...] | None = None,
        uv: str | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> Edge:
        host = Host(
            cwd=Path.cwd(),
            user_config_dir=user_config_dir,
            home=tmp_path,
            package_dir=Path(benchhand_core.__file__).parent if package_dir is None else package_dir,
            flag_provider=provider,
            registry_folder=REGISTRY_FOLDER if registry_folder is None else registry_folder,
            environ=edge_environ if environ is None else environ,
            provider_dirs=provider_roots() if provider_dirs is None else provider_dirs,
            uv=uv,
        )
        if bodies is not None:
            monkeypatch.setattr(wiring, "BODIES", MappingProxyType(dict(bodies)))
        invocation = read_invocation(app, argv)
        return build_edge(
            invocation.project, host, parse_limit_options(invocation.limits), command=invocation.command
        )

    return make
