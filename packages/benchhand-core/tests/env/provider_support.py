# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A real provider host over real manifests, for the doctor's provider checks and setup's environment step (spec
009, FR-019, FR-035, FR-036): the loader reads a user's ``benchhand.toml`` that lists each manifest, discovery
validates them, and a real environment warmer builds a ``uv`` provider's environment with the stand-in for ``uv``
(``fake_uv``), offline from one wheel."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from api.wheel_support import FakeUv, lock_for
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder
from benchhand_core.providers.environments.warmer import EnvironmentWarmer, PrepareOf

UV = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]'
SYSTEM = 'kind = "system"'
FILE_SHA = "a" * 64
FREECAD_WITH_FILES = (
    'kind = "freecad"\n\n[[environment.files]]\nname = "addon.zip"\n'
    f'url = "https://files.test/addon.zip"\nsha256 = "{FILE_SHA}"'
)


def manifest_text(name: str, environment: str = SYSTEM) -> str:
    return f"""name = "{name}"
version = "1.0.0"
kinds = ["solver"]
command = ["python", "provider.py"]

[protocol]
min = 1
max = 1

[[hooks]]
kind = "solver"
id = "solve"

[environment]
{environment}

[needs]
freecad = false
chromium = false
network = false
"""


@dataclass
class Session:
    """The host and warmer of one session, the cache root the warmer builds under, and the name of each provider
    whose build request the warmer asked for, in order."""

    host: ProviderHost
    warmer: EnvironmentWarmer
    cache: Path
    user: Path
    project: Path
    requested: list[str] = field(default_factory=list)


def write_provider(folder: Path, name: str, environment: str = SYSTEM, text: str | None = None) -> str:
    """A manifest in ``folder`` and its location as the user's file lists it, relative to the user's folder."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "benchhand-provider.toml").write_text(
        text if text is not None else manifest_text(name, environment)
    )
    return f"{folder.name}/benchhand-provider.toml"


def session(  # noqa: PLR0913 - the session's folders, then what its manifests and settings hold
    tmp_path: Path,
    wheels: Path,
    fake_uv: FakeUv,
    providers: dict[str, str],
    *,
    select: tuple[str, ...] | None = None,
    raw: dict[str, str] | None = None,
    project_listing: tuple[str, ...] = (),
    linked: bool = False,
    reload: bool = False,
    prepare: PrepareOf | None = None,
) -> Session:
    """A session whose user lists one manifest for each of ``providers`` (name to environment text) and each of
    ``raw`` (folder name to the manifest's own text, which may be broken). ``select`` is ``providers.select``.
    ``project_listing`` are locations only the project's file names. The warmer's request for a provider is its
    ``uv`` lock over the offline wheel, or none for a provider that builds no environment; either way the session
    records that the warmer asked (``Session.requested``). With ``linked``, the user's file and each manifest of
    ``providers`` are links to a file beside them (``as_link``) when the session loads them. With ``reload`` the host
    loads the settings again as it first did, so it takes a valid edit (bead bhn-krsec); ``prepare`` is the warmer's
    preparation of each job, on its worker."""
    user, project = tmp_path / "user", tmp_path / "project"
    project.mkdir(exist_ok=True)
    locations = [write_provider(user / name, name, environment) for name, environment in providers.items()]
    locations += [write_provider(user / folder, folder, text=text) for folder, text in (raw or {}).items()]
    listing = f"[providers]\nmanifests = {json.dumps(locations)}\n"
    if select is not None:
        listing += f"select = {json.dumps(list(select))}\n"
    (user / "benchhand.toml").write_text(listing)
    if linked:
        for each in [
            user / "benchhand.toml",
            *(user / name / "benchhand-provider.toml" for name in providers),
        ]:
            as_link(each)
    if project_listing:
        (project / "benchhand.toml").write_text(
            f"[providers]\nmanifests = {json.dumps(list(project_listing))}\n"
        )
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path / "home"
    )
    cache = tmp_path / "cache"
    lock = lock_for(wheels, "1.0")
    requested: list[str] = []

    def request_of(provider: DiscoveredProvider) -> BuildRequest | None:
        requested.append(provider.name)
        environment = provider.manifest.environment
        if environment.kind != "uv":
            return None
        return BuildRequest(provider.name, environment.requires_python, ("synthpkg",), lock)

    builder = EnvironmentBuilder(str(fake_uv.path), cache)
    warmer = EnvironmentWarmer(builder, request_of, prepare)
    builtin = tmp_path / "builtin"
    builtin.mkdir(exist_ok=True)
    host = ProviderHost(
        load_config(paths),
        project_root=project,
        warmer=warmer,
        builtin_root=builtin,
        roots=[tmp_path / "site"],
        reload=(lambda: load_config(paths)) if reload else None,
    )
    return Session(host, warmer, cache, user, project, requested)


def selected(text: str, *names: str) -> str:
    """The user's file ``text`` with its ``providers.select`` set to ``names``, keeping its manifest locations."""
    kept = [line for line in text.splitlines() if not line.startswith("select =")]
    return "\n".join([*kept, f"select = {json.dumps(list(names))}", ""])


def select(live: Session, *names: str) -> None:
    """Rewrite the user's ``providers.select`` of ``live`` to ``names``, keeping its manifest locations."""
    listing = live.user / "benchhand.toml"
    listing.write_text(selected(listing.read_text(), *names))


def as_link(path: Path) -> None:
    """Move the file ``path`` to ``<name>.1`` beside it and leave a link to that in its place."""
    target = path.with_name(f"{path.name}.1")
    path.rename(target)
    path.symlink_to(target.name)


def switch_link(path: Path, text: str) -> None:
    """Point the link ``path`` at a new file ``<name>.2`` beside it that holds ``text``, in one rename: the file it
    led to stays as it was."""
    target = path.with_name(f"{path.name}.2")
    target.write_text(text)
    staged = path.with_name(f"{path.name}.new")
    staged.symlink_to(target.name)
    staged.replace(path)
