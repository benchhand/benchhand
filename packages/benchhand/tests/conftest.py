# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures of the CLI tests: an edge built over a host whose user configuration directory is a scratch folder,
so no test reads the real user's ``benchhand.toml``."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

import benchhand_core
import pytest
import typer
from benchhand.cli import edge as edge_module
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge, Host, build_edge, parse_limit_options, read_invocation
from benchhand.flags import file_provider
from benchhand_core.middleware import BodyFactory
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from benchhand_core.providers.discovery import provider_roots
from benchhand_core.tools import wiring
from openfeature.provider import FeatureProvider

MakeEdge = Callable[..., Edge]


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
def plain_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make Typer's error and help panels plain text at a fixed width. CI sets ``GITHUB_ACTIONS``, which makes
    Typer force a terminal, so Rich would add ANSI styling that splits the text a test looks for. ``TERM=dumb``
    turns the styling off and ``NO_COLOR`` backs it up; ``NO_COLOR`` alone leaves bold. ``COLUMNS`` pins the wrap."""
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "200")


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
    given, replace the wiring's body factories for the test, as the edge can't take bodies itself (FR-060). The
    registered providers are this environment's, as ``Host.current()`` finds them (benchhand-kernel's two kernels),
    unless ``provider_dir`` names a site-packages folder of the test's own."""

    def make(  # noqa: PLR0913 - the argv, then each part of the host a test may replace
        argv: Sequence[str] = (),
        *,
        app: typer.Typer = cli_app,
        provider: Callable[[], FeatureProvider] = file_provider,
        bodies: Mapping[str, BodyFactory] | None = None,
        registry_folder: Path | None = None,
        provider_dir: Path | None = None,
    ) -> Edge:
        host = Host(
            cwd=Path.cwd(),
            user_config_dir=user_config_dir,
            home=tmp_path,
            package_dir=Path(benchhand_core.__file__).parent,
            flag_provider=provider,
            registry_folder=REGISTRY_FOLDER if registry_folder is None else registry_folder,
            environ=edge_environ,
            provider_dirs=provider_roots() if provider_dir is None else (provider_dir,),
        )
        if bodies is not None:
            monkeypatch.setattr(wiring, "BODIES", MappingProxyType(dict(bodies)))
        invocation = read_invocation(app, argv)
        return build_edge(invocation.project, host, parse_limit_options(invocation.limits))

    return make
