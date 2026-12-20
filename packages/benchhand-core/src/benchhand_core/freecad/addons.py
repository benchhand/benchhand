# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A FreeCAD provider's addons, fetched as the HTTPS archive of each pinned commit and extracted into the
environment's ``Mod/<addon>/`` (spec 015, FR-020, FR-021, FR-059, FR-067, FR-070; research R7; data-model.md,
FreeCAD environment).

For each addon the manifest lists, ``install_addons`` takes the lock's entry for its url and commit
(``FreecadLock.addon``); a missing entry refuses the environment before anything is fetched. The archive is GitHub's
codeload tarball of that commit, fetched through spec 010's streaming fetch (``downloads.download_pinned``), which
keeps it only when its bytes hash to the lock's sha256. The fetch ends at the earliest of
``freecad.addon_fetch_timeout_s``, the build's deadline and its cancel, and past the fixed ``ADDON_FETCH_MAX_BYTES``
(FR-070). The checked archive is extracted by the tar rules of ``unpack.extract_tar`` into a staging folder inside the
environment, and its one top folder is then renamed to ``Mod/<addon>``, where ``<addon>`` is the repository's name.
No git runs: nothing here starts a process.

Each failure is an ``AddonFailure``, spec 010's ``provider-environment-failed`` with a finding that names its kind
and the addon's url and commit: ``freecad.addon_digest_mismatch``, ``freecad.addon_fetch_failed`` or
``freecad.addon_extract_refused``. A passed bound, a cancel or a byte cap leaves the warm-up state ``stopped``. The
text is shown as written, cut at the limit of each sink (spec 010 FR-073; FR-067). The staging folder is removed on
every path, so a failure leaves no ``Mod/<addon>`` of that addon, and the builder writes no ready marker after it.

Stated limit (FR-021): only an addon on GitHub can be pinned, since codeload is the one archive endpoint F4 knows
(``lock._CODELOAD``). An addon whose host serves no archive for a commit can't be locked, so its provider's
environment is refused at the lock.
"""

from __future__ import annotations

import math
import shutil
import tempfile
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.provider.manifest_schema import FreecadAddon, PinnedFile

from benchhand_core.freecad import limits
from benchhand_core.freecad.lock import AddonArchive, FreecadLock
from benchhand_core.freecad.unpack import ExtractRefused, extract_tar
from benchhand_core.providers import sinks
from benchhand_core.providers.environments.builder import EnvironmentBuildFailure, WarmState
from benchhand_core.providers.environments.downloads import (
    DownloadDigestMismatch,
    DownloadFailed,
    DownloadOverCap,
    download_pinned,
)
from benchhand_core.providers.environments.runner import ToolStopped

CODELOAD = "https://codeload.github.com"
"""GitHub's archive endpoint: ``<CODELOAD>/<owner>/<repo>/tar.gz/<commit>`` is a commit's tarball (research R7)."""
MOD_FOLDER = "Mod"
ARCHIVE_NAME = "addon.tar.gz"

ADDON_DIGEST_MISMATCH: Final = "freecad.addon_digest_mismatch"
ADDON_FETCH_FAILED: Final = "freecad.addon_fetch_failed"
ADDON_EXTRACT_REFUSED: Final = "freecad.addon_extract_refused"
FIXES: Final = {
    ADDON_DIGEST_MISMATCH: "lock the addon's commit archive again, or report the changed archive to the provider's author",
    ADDON_FETCH_FAILED: "check the network and that the addon's host serves the commit's archive, then warm the provider again",
    ADDON_EXTRACT_REFUSED: "report the addon's archive to the provider's author",
}


class AddonFailure(EnvironmentBuildFailure):
    """One addon that wasn't installed: ``kind`` is its finding code, and ``url`` and ``commit`` name the addon.
    The message and the finding are cut at their sinks' limits (spec 010 FR-073)."""

    def __init__(self, code: str, archive: AddonArchive, reason: str, *, state: WarmState) -> None:
        message = sinks.cap(
            f"the addon {archive.url} at {archive.commit} wasn't installed: {reason}",
            sinks.ERROR_MESSAGE_BYTES,
        )
        super().__init__(message, state=state)
        self.kind = code
        self.url = archive.url
        self.commit = archive.commit
        self.finding = Finding(
            code=code,
            severity=Severity.error,
            message=message,
            action=sinks.cap(FIXES[code], sinks.FIX_BYTES),
            subject=sinks.cap(f"{archive.url}@{archive.commit}", sinks.EXCERPT_BYTES),
        )


def archive_url(archive: AddonArchive) -> str:
    """The codeload tarball of ``archive``'s commit, read from ``CODELOAD`` at each call."""
    repository = archive.url.removeprefix("https://github.com/")
    return f"{CODELOAD}/{repository}/tar.gz/{archive.commit}"


def addon_name(archive: AddonArchive) -> str:
    """The folder the addon gets under ``Mod/``: its repository's name."""
    return archive.url.rsplit("/", 1)[1]


def install_addons(  # noqa: PLR0913 - the addons, their lock, the folder and the bounds, read by name
    addons: Sequence[FreecadAddon],
    lock: FreecadLock,
    environment: Path,
    *,
    timeout_s: float,
    cancel: threading.Event,
    build_due: float = math.inf,
) -> None:
    """Fetch each of ``addons`` at its pinned commit and extract it into ``environment / "Mod" / <addon>``.

    Each fetch ends by the earlier of ``timeout_s``, the resolved ``freecad.addon_fetch_timeout_s``, from its start and ``build_due``, the build's deadline on the
    monotonic clock, or at ``cancel``. Raises ``EnvironmentBuildFailure`` for an addon the lock doesn't pin or two
    addons with one folder name, and ``AddonFailure`` for a fetch or an extraction that failed."""
    archives = [
        lock.addon(addon.url, addon.commit) for addon in addons
    ]  # a missing entry refuses before any fetch
    addon_folders(archives)
    mod = environment / MOD_FOLDER
    for archive in archives:
        _install(archive, mod, environment, timeout_s=timeout_s, cancel=cancel, build_due=build_due)


def addon_folders(archives: Sequence[AddonArchive]) -> tuple[str, ...]:
    """The folder of each of ``archives`` under ``Mod/``, in order. Refuses a name that isn't a plain folder name,
    and two addons whose folders are one name when case is ignored, such as two manifest entries for one repository
    that differ only in a trailing ``/``. The build runs it before the key is looked up, so a ready environment
    can't skip it."""
    seen: dict[str, AddonArchive] = {}
    for archive in archives:
        name = addon_name(archive)
        if name.startswith("."):
            raise EnvironmentBuildFailure(
                f"the addon {archive.url} has a repository name that can't name a folder under Mod",
                state="finished",
            )
        if (other := seen.get(name.casefold())) is not None:
            raise EnvironmentBuildFailure(
                f"the addons {other.url} and {archive.url} would share the folder Mod/{name}",
                state="finished",
            )
        seen[name.casefold()] = archive
    return tuple(addon_name(archive) for archive in archives)


def _install(  # noqa: PLR0913 - one addon and the bounds of its fetch
    archive: AddonArchive,
    mod: Path,
    environment: Path,
    *,
    timeout_s: float,
    cancel: threading.Event,
    build_due: float,
) -> None:
    try:
        staging = Path(tempfile.mkdtemp(prefix=".addon-", dir=environment))
    except OSError as error:
        raise AddonFailure(
            ADDON_FETCH_FAILED,
            archive,
            f"its staging folder can't be made: {error.strerror}",
            state="finished",
        ) from None
    try:
        downloaded = _fetch(archive, staging, timeout_s=timeout_s, cancel=cancel, build_due=build_due)
        _extract(archive, downloaded, staging / "tree", mod / addon_name(archive), deadline=build_due)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _extract(archive: AddonArchive, downloaded: Path, tree: Path, target: Path, *, deadline: float) -> None:
    """Extract ``downloaded`` into the new folder ``tree`` and rename its one top folder to ``target``. A refusal,
    or a staging folder that can't be made or read, such as on a full disk, is an ``AddonFailure``."""
    try:
        tree.mkdir()
        extract_tar(downloaded, tree, sha256=archive.sha256, deadline=deadline)
        _place(_top_folder(tree), target)
    except ExtractRefused as refused:
        raise AddonFailure(ADDON_EXTRACT_REFUSED, archive, str(refused), state="finished") from None
    except OSError as error:
        reason = f"its staging folder can't be used: {error.strerror or error}"
        raise AddonFailure(ADDON_EXTRACT_REFUSED, archive, reason, state="finished") from None


def _fetch(
    archive: AddonArchive, staging: Path, *, timeout_s: float, cancel: threading.Event, build_due: float
) -> Path:
    """The archive, downloaded into ``staging`` and kept only when its bytes hash to the lock's sha256."""
    pinned = PinnedFile(name=ARCHIVE_NAME, url=archive_url(archive), sha256=archive.sha256)
    try:
        download_pinned(
            pinned,
            staging,
            timeout_s=timeout_s,
            max_bytes=limits.ADDON_FETCH_MAX_BYTES,
            cancel=cancel,
            build_due=build_due,
        )
    except DownloadDigestMismatch:
        reason = (
            f"its commit archive doesn't hash to the lock's sha256 {archive.sha256}; nothing was extracted"
        )
        raise AddonFailure(ADDON_DIGEST_MISMATCH, archive, reason, state="finished") from None
    except DownloadFailed as failure:
        state: WarmState = "stopped" if isinstance(failure, DownloadOverCap) else "finished"
        raise AddonFailure(ADDON_FETCH_FAILED, archive, str(failure), state=state) from None
    except ToolStopped as stopped:
        raise AddonFailure(ADDON_FETCH_FAILED, archive, stopped.reason, state="stopped") from None
    return staging / ARCHIVE_NAME


def _top_folder(tree: Path) -> Path:
    """The archive's one top folder, such as codeload's ``<repo>-<commit>``. Anything else is refused."""
    entries = list(tree.iterdir())
    if len(entries) != 1 or entries[0].is_symlink() or not entries[0].is_dir():
        raise ExtractRefused("the archive doesn't hold exactly one top folder")
    return entries[0]


def _place(folder: Path, target: Path) -> None:
    """Rename the extracted ``folder`` to ``target``, which must not exist yet."""
    if target.exists() or target.is_symlink():
        raise ExtractRefused(f"{target.parent.name}/{target.name} is already there")
    try:
        target.parent.mkdir(exist_ok=True)
        folder.rename(target)
    except OSError as error:
        raise ExtractRefused(
            f"the addon can't be placed in {target.parent.name}/{target.name}: {error.strerror}"
        ) from None
