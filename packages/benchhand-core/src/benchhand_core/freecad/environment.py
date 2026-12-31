# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``freecad`` environment build: ``site/``, ``Mod/``, the user template and the key, as steps inside spec 010's
builder (spec 015, F4; FR-022 to FR-025, FR-041, FR-059, FR-069; SC-005; research R6; data-model.md, FreeCAD
environment).

``resolve_freecad_environment`` reads the Python tags of the FreeCAD in use, checks the lock's bytes against the
manifest's sha256 and makes spec 010's canonical key with the FreeCAD inputs added: the FreeCAD version, the platform
and ABI tag, each addon's url and commit, the lock's sha256, and (through spec 010) each pinned file's name and
sha256. The platform is the wheel platform the installer targets, with FreeCAD's glibc or running macOS version in
it. A changed input gives another key, so the environment is rebuilt. ``build_freecad_environment`` then hands the
builder that key and the steps below, and the builder owns the lock, the deadline and cancel, staging, publication
and the marker. Any failure leaves no marker and is ``provider-environment-failed`` for the provider (FR-025).

The steps fill the builder's partial folder:

- ``site/``: the lock's packages, hash-pinned, for FreeCAD's Python (``site_packages.install_packages``);
- ``Mod/<addon>/``: each addon, from its commit archive (``addons.install_addons``);
- ``user/``: the template of the FreeCAD user folder, empty;
- ``addons.json``: the environment's key and the addons it holds, an ``AddonsRecord`` (``provider/environment-record``,
  generated from ``contracts/``): ``{"key": <digest>, "addons": [...]}``, each addon ``{url, commit}`` as
  ``Common.Runtime.RuntimeAddon`` has it, sorted by url. The provider reads its runtime report's
  addons from it (``benchhand_cad_app_freecad``) and refuses a record whose key isn't the one in the environment's
  marker, so the report names what this environment holds and nothing a caller supplies.

The built folder is never written again, and nothing here touches the FreeCAD install or the user's own FreeCAD
folders: the tag read only runs the interpreter, with a whole environment of its own and FreeCAD's user folders
in a scratch folder (FR-067). A found folder is reused only when it still holds ``site/``, ``user/``, ``Mod/`` and
each addon's folder, and an ``addons.json`` with exactly the bytes this build writes for its key and addons: a
missing record (a folder built before the record existed) or a stale one makes it rebuilt. Equal keys share the folder, so each job gets its own user, data and
temp folders made by ``job_folders`` in the call's scratch folder, with ``Mod`` in the data folder linked to the
environment's ``Mod/`` (FR-069). The host calls these from its ``freecad`` branch (``providers/host.py``, for a manifest that names a lock) and hands
the built folder to the provider in ``BENCHHAND_FREECAD_ENVIRONMENT``; the
build runs when the environment is warmed or first needed, never as a ``setup`` step (FR-041).
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

from benchhand_contracts.models.common.runtime_schema import RuntimeAddon
from benchhand_contracts.models.provider.environment_record_schema import AddonsRecord
from benchhand_contracts.models.provider.manifest_schema import FreecadAddon, PinnedFile

from benchhand_core.freecad.addons import MOD_FOLDER, addon_folders, install_addons
from benchhand_core.freecad.limits import LIMITS
from benchhand_core.freecad.lock import FreecadLock, WorkspaceWheel, read_lock
from benchhand_core.freecad.python_tags import (
    USER_DATA_VARIABLE,
    USER_HOME_VARIABLE,
    USER_TEMP_VARIABLE,
    PythonTags,
    read_python_tags,
)
from benchhand_core.freecad.site_packages import install_packages
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
    StepContext,
)
from benchhand_core.providers.environments.key import AddonRef, EnvironmentKey, FreecadKeyInputs
from benchhand_core.providers.environments.runner import Bounds, ProgressCallback, ToolStopped
from benchhand_core.providers.environments.sources import LOCK_SOURCES, UvCall
from benchhand_core.providers.environments.store import RootRecord

SITE_FOLDER = "site"
USER_FOLDER = "user"
ADDONS_FILE = "addons.json"
"""The file of the environment's root that records its key and its addons (``RuntimeAddon`` entries, sorted by
url)."""
DEFAULT_ADDON_FETCH_TIMEOUT_S = float(
    next(e for e in LIMITS if e.name == "freecad.addon_fetch_timeout_s").default
)
"""The default of ``freecad.addon_fetch_timeout_s``; a caller passes the resolved value."""
PYTHONPATH_VARIABLE = "PYTHONPATH"


@dataclass(frozen=True)
class FreecadEnvironment:
    """What one ``freecad`` provider's environment is built from.

    ``interpreter`` is the selected FreeCAD's ``freecadcmd`` and ``freecad_version`` the version the lookup read.
    ``lock`` holds the bytes of the provider's lock, and ``lock_sha256`` is the manifest's ``lock.sha256``: the
    build refuses a lock whose bytes differ. ``addon_fetch_timeout_s`` is the resolved
    ``freecad.addon_fetch_timeout_s``. ``workspace_wheels``, in development and CI, replace the lock's entries of
    benchhand's own distributions with wheels built from the workspace (FR-060); a release build passes none."""

    provider: str
    interpreter: Path
    freecad_version: str
    lock: bytes
    lock_sha256: str
    addons: tuple[FreecadAddon, ...] = ()
    files: tuple[PinnedFile, ...] = ()
    addon_fetch_timeout_s: float = DEFAULT_ADDON_FETCH_TIMEOUT_S
    workspace_wheels: tuple[WorkspaceWheel, ...] = ()


@dataclass(frozen=True)
class FreecadSteps:
    """FreeCAD's steps in the builder's partial folder. ``lock`` is what they install: the manifest's lock with the
    workspace wheels in place, whose ``installer_requirements`` the installer reads."""

    lock: FreecadLock
    tags: PythonTags
    addons: tuple[FreecadAddon, ...]
    addon_fetch_timeout_s: float
    sources: UvCall = LOCK_SOURCES
    """The installer's package sources, decided with the key (``UvSources.call``)."""

    def __call__(self, partial: Path, context: StepContext) -> None:
        site = partial / SITE_FOLDER
        site.mkdir()
        install_packages(
            self.lock,
            self.tags,
            site,
            uv=context.uv,
            bounds=context.bounds,
            cwd=context.cwd,
            held_fds=context.held_fds,
            wheelhouse=context.wheelhouse,
            sources=self.sources,
        )
        (partial / MOD_FOLDER).mkdir()
        install_addons(
            self.addons,
            self.lock,
            partial,
            timeout_s=self.addon_fetch_timeout_s,
            cancel=context.cancel,
            build_due=context.due,
        )
        (partial / USER_FOLDER).mkdir()
        (partial / ADDONS_FILE).write_bytes(addons_record(context.key, self.addons))


def addons_record(key: EnvironmentKey, addons: tuple[FreecadAddon, ...]) -> bytes:
    """The bytes of ``addons.json`` for the environment of ``key`` that holds ``addons``: a JSON object with the key's
    digest and the list of ``RuntimeAddon`` entries sorted by url, the url as the key reads it (without a trailing
    ``/``). The same key and addons always give the same bytes, which a found folder's record must hold."""
    entries = sorted(
        (RuntimeAddon(url=addon.url.rstrip("/"), commit=addon.commit) for addon in addons),
        key=lambda entry: entry.url,
    )
    record = AddonsRecord(key=key.digest, addons=entries)
    return json.dumps(record.model_dump(mode="json", by_alias=True, exclude_none=True)).encode("utf-8")


def resolve_freecad_environment(
    builder: EnvironmentBuilder, environment: FreecadEnvironment, *, cancel: threading.Event | None = None
) -> ResolvedBuild:
    """The key and steps of ``environment``: it reads FreeCAD's tags and the lock and builds nothing. A lock that
    doesn't match its sha256, or doesn't pin an addon, and two addons with one folder under ``Mod/``, are refused
    here, before any fetch and before the key is looked up, so a ready environment can't skip the check. The
    environment's workspace wheels then take the place of their lock entries, so the install and the key hold them.
    The key's
    platform is the wheel platform the installer targets (``PythonTags.wheel_platform``). The resolved build carries
    the ``addons.json`` of the key and addons, so a found folder with another record, or none, is rebuilt. Raises
    ``EnvironmentBuildFailure``."""
    sources = builder.sources()
    lock = read_lock(
        environment.lock, expected_sha256=environment.lock_sha256, default_index=sources.keyed
    ).with_workspace_wheels(environment.workspace_wheels)
    folders = addon_folders([lock.addon(addon.url, addon.commit) for addon in environment.addons])
    builder.cache.mkdir(parents=True, exist_ok=True)
    bounds = Bounds(time.monotonic() + builder.build_timeout_s, cancel or threading.Event())
    try:
        tags = read_python_tags(environment.interpreter, bounds=bounds, cwd=builder.cache)
    except ToolStopped as stopped:
        raise EnvironmentBuildFailure(stopped.reason, state="stopped", output=stopped.output) from None
    refs = tuple(AddonRef(addon.url.rstrip("/"), addon.commit) for addon in environment.addons)
    inputs = FreecadKeyInputs(tags.tag, environment.lock_sha256, refs)
    installer = sources.call(names_index=lock.names_index)
    steps = FreecadSteps(lock, tags, environment.addons, environment.addon_fetch_timeout_s, installer)
    request = BuildRequest(environment.provider, "", (), None, environment.files)
    resolved = builder.resolve_freecad(
        request,
        freecad_version=environment.freecad_version,
        platform=tags.wheel_platform,
        packages=lock.packages,
        inputs=inputs,
        steps=steps,
        layout=freecad_layout(folders),
    )
    record = RootRecord(ADDONS_FILE, addons_record(resolved.key, environment.addons))
    return replace(resolved, records=(record,))


def freecad_layout(addons: tuple[str, ...]) -> tuple[str, ...]:
    """The folders a built ``freecad`` environment holds, relative to it: ``site/``, ``user/``, ``Mod/`` and
    ``Mod/<addon>`` of each addon. A found folder that lacks one is rebuilt, never reused."""
    return (SITE_FOLDER, USER_FOLDER, MOD_FOLDER, *(f"{MOD_FOLDER}/{name}" for name in addons))


def build_freecad_environment(
    builder: EnvironmentBuilder,
    environment: FreecadEnvironment,
    *,
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> BuiltEnvironment:
    """The finished ``freecad`` environment of ``environment``, built under spec 010's builder when it isn't there.
    Raises ``EnvironmentBuildFailure``, which is ``provider-environment-failed``."""
    resolved = resolve_freecad_environment(builder, environment, cancel=cancel)
    return builder.build_resolved(resolved, progress=progress, cancel=cancel)


@dataclass(frozen=True)
class JobFolders:
    """One job's own FreeCAD user, data and temp folders, made in its scratch folder, and the variables that point
    FreeCAD and its Python at them and at the environment's ``site/`` (FR-069)."""

    user: Path
    data: Path
    temp: Path
    site: Path

    def variables(self) -> dict[str, str]:
        return {
            PYTHONPATH_VARIABLE: str(self.site),
            USER_HOME_VARIABLE: str(self.user),
            USER_DATA_VARIABLE: str(self.data),
            USER_TEMP_VARIABLE: str(self.temp),
        }


def job_folders(environment: Path, scratch: Path) -> JobFolders:
    """Make a job's user, data and temp folders in ``scratch``, a folder of the job's own outside the environment
    and the user's FreeCAD folders. The user folder starts as a copy of the environment's ``user/`` template, and
    ``Mod`` in the data folder is a link to the environment's ``Mod/``. The environment itself isn't written."""
    user, data, temp = scratch / "user", scratch / "data", scratch / "temp"
    shutil.copytree(environment / USER_FOLDER, user, symlinks=True)
    data.mkdir()
    temp.mkdir()
    (data / MOD_FOLDER).symlink_to(environment / MOD_FOLDER, target_is_directory=True)
    return JobFolders(user, data, temp, environment / SITE_FOLDER)
