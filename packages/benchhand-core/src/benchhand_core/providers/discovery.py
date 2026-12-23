# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Provider discovery: built-in, settings and entry-point manifests, precedence and execution authority (spec 010,
FR-001, FR-040, FR-042, FR-043, FR-046, FR-053, FR-074; research R13; critique C7; security review S1).

``discover()`` reads what the loader hands over, never a ``benchhand.toml`` itself, and finds three kinds of
provider and starts none of them:

- the built-in providers, whose manifests are package data of ``benchhand_core.providers.builtin``;
- the manifest locations spec 009's loader authorized (``LoadedConfig.providers``): those the user's
  ``benchhand.toml`` lists, each a path relative to the file that lists it;
- the providers that installed packages register under the entry-point group ``benchhand.providers``. The
  manifest is found through ``importlib.metadata`` (``Distribution.locate_file``) and the entry point is never
  loaded: ``importlib.util.find_spec`` on ``pkg.sub`` would import ``pkg``, so it isn't used (FR-040, FR-042).

Each manifest is validated before anything starts. One that fails stays out with ``infra.provider.manifest_invalid``
naming the manifest and the schema path of the broken rule (FR-001). No hash of provider code is computed here
(FR-046); the sha256 of each manifest's bytes it read, valid or not, is kept for the call's file report (FR-066).

Precedence (FR-043, A-7): a manifest listed twice by its resolved path is one provider; then the built-in provider
wins over the settings one, and that over an entry point, and every other provider of the name is refused with
``provider.name_collision`` naming every source. A tie inside the winning class, two listed manifests or two
entry points with one name, refuses every tied entry (critique C7). Two ``cli`` entries of one name in a manifest
are both refused with ``provider.cli_name_taken`` and the provider's other entries stay (FR-053).

Authority (FR-074, security review S1): discovery is inert. Built-in, entry-point and user-listed providers are
authorized. A location that only a project's file names is on the read-only ``unauthorized`` list: discovery reads
no manifest there and creates nothing for it, and a hook that no runnable provider serves gives UNKNOWN with
``infra.provider.unauthorized``, naming each such location with its reason and the fix. The selection
(``providers.select``, which the loader hands over) narrows the authorized providers after precedence, by the
manifest's name, and authorizes none: an unselected provider is inert and a hook only it serves gives UNKNOWN with
``provider.unselected``. The loader already refused a location that leaves its root through ``..``. Discovery
resolves each authorized location again, with its ``..`` parts collapsed in the text first: one that collapses
inside its root is read at the collapsed path, and one that collapses out of its root, or onto it, is refused.
``start_provider`` runs ``check_launch`` on a discovered provider before it builds, hashes or spawns anything. A
link is followed, even out of the root
(FR-074; ADR-0026). An entry point's manifest, links followed, must lie in its provider package folder: the
top-level package folder that the distribution's own ``RECORD`` lists the manifest under, or, when its ``RECORD``
doesn't list it, the folder the manifest was found in. That folder must be no link, itself or on its way from the
distribution's folder, so a package folder redirected to another is refused. It must lie strictly below one of the
server environment's site-packages folders, ``purelib`` or ``platlib``, which are only where discovery searches, and
hold none of them. A
manifest with no such folder isn't read (``infra.provider.outside_root``). ``Discovery.packages`` lists each verified
folder, resolved, and only those are the ``provider`` root a call may read, write or name a file under (spec 002,
FR-046): never a site-packages folder itself, nor a package beside the provider's. A call takes those resolved paths
as they are and refuses one that resolves elsewhere now (``containment``).

Presence: discovery records whether an entry was there at every manifest path it probes, whether or not it read a
manifest from it: each built-in folder without a manifest, each nearer candidate of an entry point that held none,
and each location the user's file lists that the loader couldn't resolve. A call then refuses, with
``infra.provider.manifest_changed``, a manifest that appeared at one of them since, which could outrank the
provider discovery chose. Recording a path authorizes nothing.
"""

from __future__ import annotations

import sysconfig
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import partial
from importlib import metadata
from pathlib import Path, PurePosixPath

from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.provider.manifest_schema import CliItem
from benchhand_contracts.models.provider.protocol_schema import HookKind
from benchhand_contracts.models.provider.settings_schema import ProviderSettings
from benchhand_contracts.provider_manifest import ProviderManifest

from benchhand_core.config.load import LoadedConfig
from benchhand_core.config.providers import (
    AuthorizedLocation,
    UnauthorizedLocation,
    UnauthorizedReason,
    collapsed_location,
    resolve_listed,
)
from benchhand_core.providers.calls import HookOutcome, failed, missing_hook
from benchhand_core.providers.diagnostics import ProviderFailure, host_failure, provider_failure
from benchhand_core.providers.inputs import entry_present
from benchhand_core.providers.manifests import MANIFEST_FILE, ManifestInvalid, ManifestProblem, read_manifest

ENTRY_POINT_GROUP = "benchhand.providers"
"""The entry-point group an installed package registers its provider under."""

_INSTALL_FIX = (
    "install the provider into the same environment as benchhand (uv tool install --with <provider> benchhand) "
    "or use a non-editable build"
)
NAME_COLLISION = "provider.name_collision"
"""The one finding every manifest of a shared name carries; every other finding belongs to one manifest."""
_TRUST_FIX = "add the location to providers.manifests in the user's benchhand.toml"
_CORRECT_FIX = "correct the location in providers.manifests of the user's benchhand.toml"


class Source(StrEnum):
    """Where a provider was found, in the order of precedence."""

    BUILTIN = "builtin"
    SETTINGS = "settings"
    ENTRY_POINT = "entry-point"


_PRECEDENCE: tuple[Source, ...] = (Source.BUILTIN, Source.SETTINGS, Source.ENTRY_POINT)


@dataclass(frozen=True)
class ManifestRead:
    """One manifest file discovery read whole, valid or not (FR-066): its real path, the sha256 of the bytes read,
    the label findings name it by, and the provider name its manifest gives, or None for one that was refused."""

    path: Path
    sha256: str
    label: str
    name: str | None = None


@dataclass(frozen=True)
class ManifestLook:
    """One manifest path discovery looked at: the resolved path it tried to read, whether an entry was there (False
    only for one ``lstat`` proved absent), and the label findings name it by."""

    path: Path
    present: bool
    label: str
    by_file: bool = False
    """Whether ``present`` is the predicate discovery chose a manifest by, ``is_file``, rather than the entry's
    presence: a candidate it passed over, such as a dangling link, counts as present only once it leads to a file."""
    lookup: Path | None = None
    """For a path discovery read, the path it was given before links were followed: a call refuses one that leads to
    another file now, such as a link switched to another manifest. None for a path it only probed."""


@dataclass(frozen=True)
class DiscoveredProvider:
    """A validated manifest and where it came from. ``cli`` holds the entries FR-053 keeps."""

    manifest: ProviderManifest
    source: Source
    label: str
    """How a finding names the source: never a host path (FR-065)."""
    path: Path
    """The manifest file, as its real path."""
    cli: tuple[CliItem, ...] = ()
    location: str | None = None
    """For a listed manifest, the location as the file wrote it."""
    holder: Path | None = None
    """For a listed manifest, the directory of the file that lists it."""
    findings: tuple[Finding, ...] = ()
    """The findings about this manifest itself, such as a repeated ``cli`` name; ``Discovery.findings`` lists them
    too."""
    sha256: str = ""
    """The sha256 of the manifest bytes that discovery validated (FR-066): the one read of the file, which a call's
    opener compares its own bytes with."""

    @property
    def name(self) -> str:
        return self.manifest.name

    def serves(self, kind: str, hook_id: str) -> bool:
        return any(hook.kind.value == kind and hook.id == hook_id for hook in self.manifest.hooks)


def _finding(
    code: str, severity: str, message: str, subject: str | None = None, action: str | None = None
) -> Finding:
    fields = {"code": code, "severity": severity, "message": message}
    if subject:
        fields["subject"] = subject
    if action:
        fields["action"] = action
    return Finding.model_validate(fields)


@dataclass(frozen=True)
class Discovery:
    """What ``discover()`` found. ``providers`` are the runnable ones: authorized and selected. ``unselected`` are
    discovered and inert. ``unauthorized`` is the loader's read-only list, never read. ``findings`` hold every
    refusal. ``settings`` are the merged ``providers`` table the loader gave, the project's values over the
    user's, or the defaults when no file sets it. ``refused`` are the valid manifests a name collision refused:
    the inspection lists them, and nothing warms, builds or starts them (FR-043, FR-045)."""

    providers: tuple[DiscoveredProvider, ...]
    unselected: tuple[DiscoveredProvider, ...]
    unauthorized: tuple[UnauthorizedLocation, ...]
    findings: tuple[Finding, ...]
    settings: ProviderSettings = field(default_factory=ProviderSettings)
    refused: tuple[DiscoveredProvider, ...] = ()
    reads: tuple[ManifestRead, ...] = ()
    """Every manifest file read, apart from the candidates: an invalid, unselected or refused one too, so a call's
    report names each file the discovery read (FR-066)."""
    looked: tuple[ManifestLook, ...] = ()
    """Every manifest path discovery looked at, and whether a file was there, so a call refuses one that appeared or
    is gone since."""
    packages: tuple[Path, ...] = ()
    """The provider package folder of each entry point's manifest discovery read, resolved, in the order found: the
    folders of the ``provider`` root (spec 011, FR-065)."""

    def serving(self, kind: str, hook_id: str) -> tuple[DiscoveredProvider, ...]:
        """The runnable providers that declare the hook."""
        return tuple(provider for provider in self.providers if provider.serves(kind, hook_id))

    def unserved_hook(self, kind: str, hook_id: str) -> HookOutcome:
        """The UNKNOWN of a hook that no runnable provider serves: ``provider.unselected`` when an unselected
        provider serves it, else ``infra.provider.unauthorized`` when a project's file names a location that
        stays unstarted, else ``provider.hook_missing`` (FR-016, FR-074)."""
        if self.serving(kind, hook_id):
            raise ValueError(f"a runnable provider serves {kind}/{hook_id}")
        for provider in self.unselected:
            if provider.serves(kind, hook_id):
                return failed(_unselected(provider, kind, hook_id))
        if self.unauthorized:
            return failed(_unauthorized(self.unauthorized, kind, hook_id))
        return missing_hook(kind, hook_id)


def _unselected(provider: DiscoveredProvider, kind: str, hook_id: str) -> ProviderFailure:
    return provider_failure(
        "unselected",
        f"no runnable provider serves {kind}/{hook_id}: {provider.name} serves it, but providers.select "
        "doesn't name it",
        detail={"fix": select_fix(provider.name)},
    )


def select_fix(name: str) -> str:
    """The fix that makes the unselected provider ``name`` runnable (FR-074)."""
    return f"add {name} to providers.select in the project's benchhand.toml"


def unauthorized_fix(item: UnauthorizedLocation) -> str:
    """The fix of one location the loader didn't authorize: name it in the user's file, or correct it there."""
    return _TRUST_FIX if item.reason is UnauthorizedReason.PROJECT_ONLY else _CORRECT_FIX


def _unauthorized(listed: Sequence[UnauthorizedLocation], kind: str, hook_id: str) -> ProviderFailure:
    each = "; ".join(f"{item.location} (named in {item.display}: {item.reason.value})" for item in listed)
    project_only = any(item.reason is UnauthorizedReason.PROJECT_ONLY for item in listed)
    return host_failure(
        "unauthorized",
        f"no runnable provider serves {kind}/{hook_id}, and these provider locations stay unstarted: {each}",
        detail={"fix": _TRUST_FIX if project_only else _CORRECT_FIX},
    )


# ---------------------------------------------------------------------------------------------------- authority


def inside_root(location: str, holder: Path) -> bool:
    """Whether ``collapsed_location`` finds the location inside its root."""
    return collapsed_location(location, holder) is not None


def check_launch(provider: DiscoveredProvider) -> ProviderFailure | None:
    """The refusal of a listed provider whose location, as written, leaves its root, or None. Run it before a
    provider's first start: a refusal starts nothing (FR-074). A link is followed, so one that points out of the
    root is no refusal. Built-in and registered providers have no location to check."""
    if provider.location is None or provider.holder is None:
        return None
    if inside_root(provider.location, provider.holder):
        return None
    return host_failure(
        "outside-root",
        f"the manifest of {provider.name} leaves its root through .., so the provider isn't started",
        detail={"fix": _CORRECT_FIX},
    )


def policy_providers(found: Discovery) -> tuple[DiscoveredProvider, ...]:
    """Each policy provider ``found`` holds, runnable or unselected, that the user's settings list or an entry point
    registers. A built-in provider and one a name collision refused are none of them."""
    providers = (*found.providers, *found.unselected)
    return tuple(
        provider
        for provider in providers
        if provider.source is not Source.BUILTIN and HookKind.policy in provider.manifest.kinds
    )


def policy_folders(found: Discovery) -> tuple[Path, ...]:
    """The folder of each of the ``policy_providers`` of ``found``: the folder its manifest lies in, links resolved.
    ``rules compile`` may write a bundle only inside one of them (spec 009, FR-043)."""
    return tuple(dict.fromkeys(provider.path.parent for provider in policy_providers(found)))


def provider_roots() -> tuple[Path, ...]:
    """The server environment's site-packages, resolved now, links followed: the folders discovery searches for a
    registered manifest's package, which must lie strictly below one of them. They are no root of a call's I/O."""
    paths = (sysconfig.get_paths()[key] for key in ("purelib", "platlib"))
    return tuple(dict.fromkeys(Path(path).resolve() for path in paths))


# --------------------------------------------------------------------------------------------------- reading


class _Scan:
    """The candidates and findings of the three sources, before precedence."""

    def __init__(self) -> None:
        self.candidates: list[DiscoveredProvider] = []
        self.findings: list[Finding] = []
        self.reads: list[ManifestRead] = []
        self.looked: list[ManifestLook] = []
        self.packages: list[Path] = []

    def add(  # noqa: PLR0913 - one candidate's source, name and place
        self, source: Source, label: str, path: Path, location: str | None = None, holder: Path | None = None
    ) -> None:
        """Resolve ``path`` once and read that target; a failure is a finding and no candidate."""
        real = self.resolve(label, path)
        if real is not None:
            self.read(source, label, real, location, holder, lookup=path)

    def resolve(self, label: str, path: Path) -> Path | None:
        """The real path of ``path``, or None, with a finding, for a link loop or a name the OS can't hold."""
        try:
            return path.resolve()
        except (OSError, RuntimeError, ValueError):
            self._invalid(label, ManifestInvalid([ManifestProblem("can't be resolved")]))
            return None

    def read(  # noqa: PLR0913 - one candidate's source, name and place
        self,
        source: Source,
        label: str,
        real: Path,
        location: str | None = None,
        holder: Path | None = None,
        *,
        lookup: Path,
    ) -> None:
        """Read and validate the manifest at ``real``, an already resolved path, and open nothing else. ``lookup``
        is the path ``real`` was resolved from."""
        self.looked.append(ManifestLook(real, entry_present(real) is not False, label, lookup=lookup))
        try:
            manifest, digest = read_manifest(real)
        except ManifestInvalid as invalid:
            if invalid.sha256:
                self.reads.append(ManifestRead(real, invalid.sha256, label))
            self._invalid(label, invalid)
        except (OSError, ValueError):
            self._invalid(label, ManifestInvalid([ManifestProblem("can't be read")]))
        else:
            self.reads.append(ManifestRead(real, digest, label, manifest.name))
            cli = tuple(manifest.cli or ())
            self.candidates.append(
                DiscoveredProvider(manifest, source, label, real, cli, location, holder, sha256=digest)
            )

    def _invalid(self, label: str, invalid: ManifestInvalid) -> None:
        for problem in invalid.problems:
            rule = problem.rule
            where = f" (schema path {problem.schema_path})" if problem.schema_path else ""
            self.findings.append(
                _finding(
                    "infra.provider.manifest_invalid",
                    "error",
                    f"the provider manifest {label} is invalid and stays out of use: {rule}{where}",
                    subject=label,
                    action="fix the manifest so it matches the provider/manifest schema",
                )
            )

    def probe(self, label: str, path: Path, *, by_file: bool = False) -> None:
        """Record a path discovery looked at and read no manifest from, so a call refuses a file that appears there
        later: a manifest there could outrank the provider found instead. With ``by_file`` the path is a candidate
        discovery passed over because ``is_file`` was false, and that is what is recorded, so a dangling link whose
        target appears counts as a change. A path whose entry the system won't tell about is left out, since no
        later answer could be compared with it."""
        if by_file:
            self.looked.append(ManifestLook(path, path.is_file(), label, by_file=True))
            return
        present = entry_present(path)
        if present is not None:
            self.looked.append(ManifestLook(path, present, label))

    def builtin(self, root: Path) -> None:
        if not root.is_dir():
            self.probe("the built-in providers folder", root)
            return
        for folder in sorted(root.iterdir()):
            label = f"built-in {folder.name}"
            if (folder / MANIFEST_FILE).is_file():
                self.add(Source.BUILTIN, label, folder / MANIFEST_FILE)
            elif folder.is_dir():
                self.probe(label, folder / MANIFEST_FILE, by_file=True)

    def builtin_files(self, manifests: Sequence[Path]) -> None:
        """Read each of ``manifests`` as a built-in provider's, labelled by its folder as one in the built-in
        folder is; one that isn't a file is recorded as looked at, so a manifest that appears there later counts as
        a change."""
        for manifest in manifests:
            label = f"built-in {manifest.parent.name}"
            if manifest.is_file():
                self.add(Source.BUILTIN, label, manifest)
            else:
                self.probe(label, manifest, by_file=True)

    def settings(self, authorized: Iterable[AuthorizedLocation]) -> None:
        """Read each location the loader authorized, resolved again now, as launch resolves it (FR-074)."""
        for item in authorized:
            holder = item.file.parent
            label = f"providers.manifests {item.location}"
            try:
                real = resolve_listed(item.location, holder)
            except (OSError, RuntimeError, ValueError):
                self._invalid(label, ManifestInvalid([ManifestProblem("can't be resolved")]))
                continue
            if real is None:
                self.findings.append(_outside_root(item.location, label, "the manifest", _CORRECT_FIX))
            else:
                lookup = collapsed_location(item.location, holder) or real
                self.read(Source.SETTINGS, label, real, item.location, holder, lookup=lookup)

    def unresolved(self, unauthorized: Iterable[UnauthorizedLocation]) -> None:
        """Record each location the user's file lists that the loader couldn't resolve, as the path it names now: a
        manifest created there later is the user's own and outranks an entry point's, so it isn't taken as new.
        This authorizes nothing: the location stays on the unauthorized list."""
        for item in unauthorized:
            if item.reason is not UnauthorizedReason.UNRESOLVED:
                continue
            try:
                named = resolve_listed(item.location, item.file.parent)
            except (OSError, RuntimeError, ValueError):
                continue
            if named is not None:
                self.probe(f"providers.manifests {item.location}", named)

    def entry_points(self, roots: Sequence[Path]) -> None:
        for point in sorted(metadata.entry_points(group=ENTRY_POINT_GROUP), key=_entry_key):
            dist = point.dist.name if point.dist else "unknown"
            label = f"entry point {point.name} of {dist}"
            manifest = _registered_manifest(point, partial(self.probe, label, by_file=True))
            if manifest is None:
                self._invalid(
                    label, ManifestInvalid([ManifestProblem(f"the package has no {MANIFEST_FILE}")])
                )
            else:
                self._entry_point(point, label, manifest, roots)

    def _entry_point(
        self, point: metadata.EntryPoint, label: str, manifest: Path, roots: Sequence[Path]
    ) -> None:
        """Resolve the manifest once: the target checked against its package folder is the target read. One with no
        verified package folder (``provider_package``) isn't read."""
        real = self.resolve(label, manifest)
        if real is None:
            return
        package = provider_package(point.dist, manifest, real, roots)
        if package is None:
            self.findings.append(_outside_root(point.name, label, "the entry point's manifest", _INSTALL_FIX))
            return
        if package not in self.packages:
            self.packages.append(package)
        self.read(Source.ENTRY_POINT, label, real, lookup=manifest)


def provider_package(
    dist: metadata.Distribution | None, manifest: Path, real: Path, roots: Sequence[Path]
) -> Path | None:
    """The provider package folder of the manifest ``manifest`` that ``dist`` located, whose resolved path is
    ``real``, or None when it has none. It is the top-level folder that ``dist``'s own ``RECORD`` lists the manifest
    under, else the folder the manifest was found in. A ``RECORD`` that lists the manifest decides: its folder is the
    only one judged. The folder is verified (``_verified_package``): no link, neither itself nor on its way from the
    distribution's folder, and strictly below one of ``roots``, the site-packages folders discovery searches, while
    holding none of them, so neither a root, nor a package beside the provider's, nor a folder a link redirects to is
    ever one. It must hold ``real``."""
    if dist is None:
        return None
    folder = _recorded_package(dist, manifest) or _located_package(dist, manifest)
    resolved = None if folder is None else _verified_package(dist, folder, roots)
    return resolved if resolved is not None and real.is_relative_to(resolved) else None


def _verified_package(dist: metadata.Distribution, folder: Path, roots: Sequence[Path]) -> Path | None:
    """``folder``, a package folder below ``dist``'s own folder and unresolved, resolved, or None when it isn't a
    provider package folder: a link itself by ``lstat``, or one whose resolved path differs from its unresolved path
    taken from the distribution's resolved folder, so a link on the way from that folder to it redirected it (fail
    closed); one that equals or holds any of ``roots``; or one below none of them."""
    base = Path(str(dist.locate_file("")))
    try:
        if folder.is_symlink():
            return None
        resolved = folder.resolve()
        unresolved = base.resolve() / folder.relative_to(base)
    except (OSError, RuntimeError, ValueError):
        return None
    if resolved != unresolved or any(root.is_relative_to(resolved) for root in roots):
        return None
    return resolved if any(resolved.is_relative_to(root) for root in roots) else None


def _relative(dist: metadata.Distribution, manifest: Path) -> PurePosixPath | None:
    """The path of ``manifest`` as ``dist`` locates it, relative to the distribution's own folder, or None for one
    outside that folder or in no folder below it."""
    try:
        relative = Path(str(manifest)).relative_to(Path(str(dist.locate_file(""))))
    except ValueError:
        return None
    return PurePosixPath(relative.as_posix()) if len(relative.parts) > 1 else None


def _located_package(dist: metadata.Distribution, manifest: Path) -> Path | None:
    """The folder ``dist`` located the manifest in, unresolved, or None."""
    relative = _relative(dist, manifest)
    return None if relative is None else Path(str(dist.locate_file(relative.parent)))


def _recorded_package(dist: metadata.Distribution, manifest: Path) -> Path | None:
    """The top-level folder ``dist``'s ``RECORD`` lists the manifest under, unresolved, or None when its ``RECORD``
    can't be read or doesn't list the manifest."""
    relative = _relative(dist, manifest)
    try:
        files = dist.files
    except (OSError, ValueError):
        return None
    if relative is None or not files:
        return None
    if relative.as_posix() not in {PurePosixPath(each).as_posix() for each in files}:
        return None
    return Path(str(dist.locate_file(relative.parts[0])))


def _entry_key(point: metadata.EntryPoint) -> tuple[str, str]:
    return (point.name, point.dist.name if point.dist else "")


def _outside_root(name: str, label: str, what: str, fix: str) -> Finding:
    return _finding(
        "infra.provider.outside_root",
        "error",
        f"{what} of {name} lies outside its root, so it isn't read",
        subject=label,
        action=fix,
    )


def _registered_manifest(point: metadata.EntryPoint, missed: Callable[[Path], None]) -> Path | None:
    """The manifest of a registered package: ``benchhand-provider.toml`` in the entry point's module folder, or in
    the nearest parent package that has one, found from the distribution's metadata. No module is imported. Each
    nearer candidate that holds no file is given to ``missed``, and so is each when none is found."""
    if point.dist is None:
        return None
    parts = point.module.split(".")
    while parts:
        candidate = Path(str(point.dist.locate_file(PurePosixPath(*parts, MANIFEST_FILE))))
        if candidate.is_file():
            return candidate
        missed(candidate)
        parts.pop()
    return None


# ------------------------------------------------------------------------------------------------ precedence


def _distinct(candidates: Iterable[DiscoveredProvider]) -> list[DiscoveredProvider]:
    """The candidates in precedence order, with a repeat of one manifest file, by its real path, dropped."""
    ordered = sorted(candidates, key=lambda candidate: _PRECEDENCE.index(candidate.source))
    seen: set[Path] = set()
    kept: list[DiscoveredProvider] = []
    for candidate in ordered:
        if candidate.path not in seen:
            seen.add(candidate.path)
            kept.append(candidate)
    return kept


def _collision(name: str, group: list[DiscoveredProvider]) -> tuple[DiscoveredProvider | None, Finding]:
    """The winner of providers sharing a name, or None for a tie in the winning class, and the finding that names
    every source."""
    top = [item for item in group if item.source is group[0].source]
    sources = ", ".join(item.label for item in group)
    if len(top) > 1:
        what = f"every {group[0].source.value} provider of that name is refused, and so are the others"
        winner = None
    else:
        what = f"{group[0].label} is used and the others are refused"
        winner = group[0]
    finding = _finding(
        NAME_COLLISION,
        "warning" if winner else "error",
        f"the provider name {name} is used by {sources}: {what}",
        subject=name,
        action="rename the provider in its manifest, or remove all but one source",
    )
    return winner, finding


def _by_precedence(
    candidates: list[DiscoveredProvider],
) -> tuple[list[DiscoveredProvider], list[DiscoveredProvider], list[Finding]]:
    """The winner of each name, the providers a collision refused, and the collision findings."""
    groups: dict[str, list[DiscoveredProvider]] = {}
    for candidate in _distinct(candidates):
        groups.setdefault(candidate.name, []).append(candidate)
    winners: list[DiscoveredProvider] = []
    refused: list[DiscoveredProvider] = []
    findings: list[Finding] = []
    for name, group in groups.items():
        if len(group) == 1:
            winners.append(group[0])
            continue
        winner, finding = _collision(name, group)
        findings.append(finding)
        if winner:
            winners.append(winner)
        refused.extend(item for item in group if item is not winner)
    return winners, refused, findings


def _with_cli_names(provider: DiscoveredProvider) -> tuple[DiscoveredProvider, list[Finding]]:
    """``provider`` without the ``cli`` entries whose name repeats in its manifest (FR-053)."""
    counts = Counter(item.name for item in provider.cli)
    repeated = [name for name, count in counts.items() if count > 1]
    findings = [
        _finding(
            "provider.cli_name_taken",
            "error",
            f"the provider {provider.name} lists the cli entry {name} {counts[name]} times, so none of them is mounted",
            subject=provider.name,
            action="give each cli entry of the manifest its own name",
        )
        for name in repeated
    ]
    kept = tuple(item for item in provider.cli if counts[item.name] == 1)
    return replace(provider, cli=kept, findings=tuple(findings)), findings


def _select(
    providers: list[DiscoveredProvider], selected: frozenset[str] | None
) -> tuple[list[DiscoveredProvider], list[DiscoveredProvider], list[Finding]]:
    """Split ``providers`` by the selection, by manifest name, and name the selected names no provider has."""
    if selected is None:
        return providers, [], []
    runnable = [provider for provider in providers if provider.name in selected]
    inert = [provider for provider in providers if provider.name not in selected]
    known = {provider.name for provider in providers}
    findings = [
        _finding(
            "settings.provider_not_selectable",
            "warning",
            f"providers.select names {name}, which no authorized provider has",
            subject=name,
            action="select a provider the user's benchhand.toml or an installed package provides, or remove the name",
        )
        for name in sorted(selected - known)
    ]
    return runnable, inert, findings


def discover(
    loaded: LoadedConfig[BenchhandConfig],
    *,
    builtin_root: Path | None = None,
    builtin_manifests: Sequence[Path] = (),
    roots: Sequence[Path] | None = None,
) -> Discovery:
    """Find the built-in, listed and registered providers; validate, order and select them; start nothing.
    ``loaded`` is spec 009's loader output: its ``providers`` handoff gives the authorized locations, the
    read-only unauthorized list and the selection, and its merged ``providers`` table the settings. The merged
    ``manifests`` and ``select`` are never read (FR-061). ``builtin_root`` and ``roots`` (the site-packages a
    registered manifest must lie under) default to the installed package data and the server environment's.
    ``builtin_manifests`` are read as built-in too: the edge gives a source checkout's ``checkout_builtins``."""
    from benchhand_core.providers import builtin

    scan = _Scan()
    scan.builtin(builtin_root or Path(builtin.__file__).parent)
    scan.builtin_files(builtin_manifests)
    scan.settings(loaded.providers.authorized)
    scan.unresolved(loaded.providers.unauthorized)
    scan.entry_points([root.resolve() for root in (roots if roots is not None else provider_roots())])
    winners, refused, findings = _by_precedence(scan.candidates)
    findings = [*scan.findings, *findings]
    named: list[DiscoveredProvider] = []
    for winner in winners:
        provider, cli_refused = _with_cli_names(winner)
        named.append(provider)
        findings.extend(cli_refused)
    runnable, inert, not_selectable = _select(named, loaded.providers.selected)
    return Discovery(
        tuple(runnable),
        tuple(inert),
        loaded.providers.unauthorized,
        tuple([*findings, *not_selectable]),
        loaded.config.providers or ProviderSettings(),
        tuple(refused),
        tuple(scan.reads),
        tuple(scan.looked),
        tuple(scan.packages),
    )
