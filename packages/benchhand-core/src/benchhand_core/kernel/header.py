# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The inline script header of a part's ``model.py``, read on the host with no kernel (spec 016, FR-008, FR-010,
FR-072; research R4; critique C7).

A part's ``model.py`` carries exactly one PEP 723 block, ``# /// script`` to ``# ///``. It pins the part's
dependencies and one Python, and the kernel it names is the part's kernel: ``cadquery`` or ``build123d``. The host
reads each header once, before it chooses a provider, so this module stands in the core and imports no kernel (spec
010, FR-040). The kernel travels on in ``KernelPartRequest.kernel``, and the provider only checks that it is its
own, so no second parser exists.

- ``parse_header`` and ``read_header`` give a ``Header``, or raise ``HeaderRefused`` with a ``kernel.header_invalid``
  finding that names the file: no block, two blocks, TOML that doesn't parse, no ``requires-python``, a dependency
  that isn't a PEP 508 requirement, or dependencies that name neither kernel or both.
- ``kernel_mismatches`` refuses a kernel that the call names explicitly where a part's header names another one
  (``kernel.kernel_mismatch``, one finding per part), before any kernel runs.
- ``group_by_kernel`` splits a record's parts by the kernel each header names, as a record may mix kernels (FR-010).
- ``incompatibilities`` checks a header against the environment the chosen manifest's lock selects: the
  interpreter and platform it runs on (``TargetEnvironment``) and the locked distributions whose markers apply
  there. It gives one ``kernel.header_incompatible`` finding for the Python and for each dependency that
  environment doesn't satisfy, and for each one it can't check: a direct URL, an extra the lock doesn't name, or a
  marker that reads what the environment doesn't give. The lock selects what runs, and the header declares what the
  part needs.
- ``default_header`` is the build123d header that a part a benchhand tool scaffolds gets (FR-010).

A header must declare a nonempty ``requires-python``, and every dependency must be a PEP 508 requirement whose
marker the lock's marker check reads; anything else is ``kernel.header_invalid``. Versions, specifiers and markers
are read by ``packaging``, and one this module can't read is never satisfied: the check fails closed.
"""

from __future__ import annotations

import re
import tomllib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.provider.protocol_schema import KernelName
from packaging.markers import InvalidMarker, Marker, UndefinedComparison, UndefinedEnvironmentName
from packaging.requirements import InvalidRequirement
from packaging.requirements import Requirement as Pep508Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from benchhand_core.providers.environments.key import ResolvedDistribution
from benchhand_core.providers.environments.pep508 import MarkerError, check_marker, marker_variables

HEADER_INVALID = "kernel.header_invalid"
HEADER_INCOMPATIBLE = "kernel.header_incompatible"
KERNEL_MISMATCH = "kernel.kernel_mismatch"
MAX_MODEL_BYTES = 1 << 20
"""The most of a ``model.py`` the host reads for its header: 1 MiB."""

DEFAULT_REQUIRES_PYTHON = ">=3.12,<3.13"
DEFAULT_DEPENDENCIES = ("build123d==0.14.0", "cadquery-ocp-novtk==8.0.1.1.0")
"""The build123d header of a new part: kernel-build123d's pins of the same two distributions
(``providers/kernel/locks/build123d/pyproject.toml``). A test holds them to that lock. The part SDK's pin joins
them when K8 gives the standalone script (FR-050)."""

_BLOCK = re.compile(r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(?:^#(?:| .*)$\s)+)^# ///$")
"""PEP 723's reference expression for an inline metadata block."""
_KERNEL_OF = {"cadquery": KernelName.cadquery, "build123d": KernelName.build123d}
_WINDOWS_MACHINES = {"win32": "x86", "win-amd64": "AMD64", "win-arm64": "ARM64"}
_MACOS_MACHINES = frozenset({"arm64", "x86_64"})
_UNREADABLE = (InvalidMarker, UndefinedComparison, UndefinedEnvironmentName)


def normalised(name: str) -> str:
    """A distribution name as PEP 503 compares it."""
    return re.sub(r"[-_.]+", "-", name).lower()


class HeaderRefused(ValueError):
    """A ``model.py`` whose header can't be used. ``finding`` names the file."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


@dataclass(frozen=True)
class Requirement:
    """One dependency of a header, as ``packaging`` reads it: its normalised name, its specifier (``""`` for none),
    its extras, normalised and sorted, its marker (``""`` for none) and its direct URL (``""`` for none)."""

    name: str
    specifier: str
    extras: tuple[str, ...] = ()
    marker: str = ""
    url: str = ""

    @property
    def pin(self) -> str | None:
        """The version of an exact ``==`` pin with no wildcard, or None."""
        clauses = list(SpecifierSet(self.specifier))
        if len(clauses) == 1 and clauses[0].operator == "==" and "*" not in clauses[0].version:
            return clauses[0].version
        return None


@dataclass(frozen=True)
class Header:
    """A part's inline script header: its Python, its dependencies and the kernel they name."""

    requires_python: str
    requirements: tuple[Requirement, ...]
    kernel: KernelName

    def dependency_names(self) -> frozenset[str]:
        """The normalised names of the dependencies."""
        return frozenset(each.name for each in self.requirements)

    def pinned(self, name: str) -> str:
        """The version ``name`` is pinned to with ``==``. A dependency the header lacks, or has as a range, is a
        ``ValueError``."""
        wanted = normalised(name)
        for each in self.requirements:
            if each.name == wanted:
                if each.pin is None:
                    raise ValueError(f"{name} is not an exact pin: {each.specifier or 'no specifier'}")
                return each.pin
        raise ValueError(f"{name} is not a dependency of the header")


@dataclass(frozen=True)
class PartHeader:
    """A part's number, its ``model.py``'s path relative to the project root, and its parsed header."""

    pn: str
    path: str
    header: Header


def _refused(path: str, message: str) -> HeaderRefused:
    return HeaderRefused(
        Finding(
            code=HEADER_INVALID,
            severity=Severity.error,
            path=path,
            message=f"{path}: {message}",
            action="Give the model.py one `# /// script` block that pins its dependencies and one Python.",
        )
    )


def _table(text: str, path: str) -> dict[str, object]:
    blocks = [found for found in _BLOCK.finditer(text) if found["type"] == "script"]
    if len(blocks) != 1:
        raise _refused(path, f"it holds {len(blocks)} `# /// script` blocks, and a part needs exactly one")
    lines = blocks[0]["content"].splitlines(keepends=True)
    toml = "".join(line[2:] if line.startswith("# ") else line[1:] for line in lines)
    try:
        return tomllib.loads(toml)
    except tomllib.TOMLDecodeError as error:
        raise _refused(path, f"its script block isn't TOML: {error}") from None


def _requirement(text: str, path: str) -> Requirement:
    try:
        parsed = Pep508Requirement(text)
    except InvalidRequirement as error:
        raise _refused(path, f"its dependency {text!r} isn't a PEP 508 requirement: {error}") from None
    marker = str(parsed.marker) if parsed.marker is not None else ""
    if marker:
        try:
            check_marker(marker)
        except MarkerError as error:
            raise _refused(path, f"the marker of its dependency {text!r} can't be read: {error}") from None
    extras = tuple(sorted({normalised(each) for each in parsed.extras}))
    return Requirement(normalised(parsed.name), str(parsed.specifier), extras, marker, parsed.url or "")


def _requirements(table: Mapping[str, object], path: str) -> tuple[Requirement, ...]:
    declared = table.get("dependencies", [])
    if not isinstance(declared, list) or not all(isinstance(each, str) for each in declared):
        raise _refused(path, "its `dependencies` isn't a list of requirement strings")
    return tuple(_requirement(each, path) for each in declared)


def _requires_python(table: Mapping[str, object], path: str) -> str:
    python = table.get("requires-python")
    if python is None:
        raise _refused(path, "it declares no `requires-python`, and a part pins one Python")
    if not isinstance(python, str):
        raise _refused(path, "its `requires-python` isn't a string")
    try:
        clauses = SpecifierSet(python)
    except InvalidSpecifier:
        raise _refused(path, f"its `requires-python` {python!r} isn't a PEP 440 specifier") from None
    if not len(clauses):
        raise _refused(path, "its `requires-python` is empty, and a part pins one Python")
    return python


def _kernel(requirements: Sequence[Requirement], path: str) -> KernelName:
    named = sorted({_KERNEL_OF[each.name] for each in requirements if each.name in _KERNEL_OF}, key=str)
    if len(named) != 1:
        count = "neither kernel" if not named else "both kernels"
        raise _refused(
            path, f"its dependencies name {count}, and a part has exactly one of cadquery and build123d"
        )
    return named[0]


def parse_header(text: str, path: str) -> Header:
    """The header of the ``model.py`` whose text is ``text``, at ``path`` relative to the project root. Raises
    ``HeaderRefused`` for no block, two, a block that isn't TOML, a missing or empty ``requires-python``, a
    dependency that isn't a PEP 508 requirement, or dependencies that don't name one kernel."""
    table = _table(text, path)
    python = _requires_python(table, path)
    requirements = _requirements(table, path)
    return Header(python, requirements, _kernel(requirements, path))


def has_script_block(text: str) -> bool:
    """Whether ``text`` holds a PEP 723 ``# /// script`` block: a model with none pins nothing, and its kernel is
    the one its ``part.toml`` or the project names."""
    return any(found["type"] == "script" for found in _BLOCK.finditer(text))


def read_header(file: Path, path: str) -> Header:
    """The header of ``file``, read once, at most ``MAX_MODEL_BYTES`` of it. ``path`` is its path relative to the
    project root, for the finding. Raises ``HeaderRefused`` for a file that can't be read or isn't UTF-8 text."""
    try:
        with file.open("rb") as stream:
            data = stream.read(MAX_MODEL_BYTES + 1)
    except OSError as error:
        raise _refused(path, f"it can't be read: {error.strerror or error}") from None
    if len(data) > MAX_MODEL_BYTES:
        raise _refused(path, f"it is over {MAX_MODEL_BYTES} bytes")
    try:
        return parse_header(data.decode("utf-8"), path)
    except UnicodeDecodeError:
        raise _refused(path, "it isn't UTF-8 text") from None


def default_header() -> str:
    """The build123d header of a part that a benchhand tool scaffolds (FR-010)."""
    pins = "".join(f'#     "{each}",\n' for each in DEFAULT_DEPENDENCIES)
    return (
        "# /// script\n"
        f'# requires-python = "{DEFAULT_REQUIRES_PYTHON}"\n'
        f"# dependencies = [\n{pins}# ]\n"
        "# ///\n"
    )


def kernel_mismatches(explicit: KernelName, parts: Iterable[PartHeader]) -> tuple[Finding, ...]:
    """One finding for each part whose header names a kernel other than ``explicit``, the one the call names. A
    build with any is refused before a kernel runs (FR-008)."""
    return tuple(
        Finding(
            code=KERNEL_MISMATCH,
            severity=Severity.error,
            path=each.path,
            subject=each.pn,
            message=f"{each.pn}: the call names {explicit.value} and the header of {each.path} names "
            f"{each.header.kernel.value}",
            action="Leave the kernel out of the call, or change it to the kernel of every part.",
        )
        for each in parts
        if each.header.kernel is not explicit
    )


def group_by_kernel(parts: Iterable[PartHeader]) -> dict[KernelName, tuple[PartHeader, ...]]:
    """The parts of a record by the kernel each header names, in the order given: a record may mix kernels."""
    grouped: defaultdict[KernelName, list[PartHeader]] = defaultdict(list)
    for each in parts:
        grouped[each.header.kernel].append(each)
    return {kernel: tuple(found) for kernel, found in grouped.items()}


def satisfies(version: str, specifier: str) -> bool:
    """Whether ``version``, such as ``3.12.7``, meets ``specifier``, comma-separated PEP 440 clauses, as ``packaging``
    reads them. No specifier is met by any version. A version or specifier ``packaging`` can't read is not met."""
    try:
        return SpecifierSet(specifier).contains(Version(version), prereleases=True)
    except (InvalidSpecifier, InvalidVersion):
        return False


def _platform_markers(platform: str) -> dict[str, str]:
    """The PEP 508 variables a sysconfig platform tag fixes; none for a platform this module doesn't know."""
    if platform in _WINDOWS_MACHINES:
        return {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt",
                "platform_machine": _WINDOWS_MACHINES[platform]}  # fmt: skip
    system, _, machine = platform.partition("-")
    if system == "linux" and machine:
        return {
            "sys_platform": "linux",
            "platform_system": "Linux",
            "os_name": "posix",
            "platform_machine": machine,
        }
    if system == "macosx":
        found = {"sys_platform": "darwin", "platform_system": "Darwin", "os_name": "posix"}
        machine = platform.rsplit("-", 1)[-1]
        return found | ({"platform_machine": machine} if machine in _MACOS_MACHINES else {})
    return {}


@dataclass(frozen=True)
class TargetEnvironment:
    """The environment a chosen manifest selects: its interpreter's exact version (``3.12.7``) and its platform as
    the environment builder's probe reports it, ``sysconfig.get_platform()`` (``linux-x86_64``)."""

    python: str
    platform: str

    def markers(self) -> dict[str, str]:
        """The PEP 508 variables this environment fixes. A marker that reads any other can't be decided here."""
        short = ".".join(self.python.split(".")[:2])
        found = {"python_full_version": self.python, "python_version": short, "extra": ""}
        return found | _platform_markers(self.platform)

    def __str__(self) -> str:
        return f"Python {self.python} on {self.platform}"


def _applies(marker: str, known: Mapping[str, str]) -> bool | None:
    """Whether ``marker`` holds where ``known`` gives the variables, or None when it reads one ``known`` lacks."""
    if not marker:
        return True
    try:
        if not marker_variables(marker) <= known.keys():
            return None
        return Marker(marker).evaluate(dict(known))
    except (MarkerError, *_UNREADABLE):
        return None


@dataclass(frozen=True)
class AppliedLock:
    """The lock entries that apply to one environment, by normalised name, and the names of entries it can't
    decide: a marker that reads a variable the environment doesn't give, or two entries of one name that apply."""

    entries: dict[str, ResolvedDistribution]
    undecided: frozenset[str]


def applied_lock(distributions: Iterable[ResolvedDistribution], target: TargetEnvironment) -> AppliedLock:
    """The entries of a resolved set, from spec 010's accessor or ``parse_resolved_set``, whose markers hold in
    ``target``. An entry whose marker is false there is left out, as the installer leaves it out."""
    known = target.markers()
    entries: dict[str, ResolvedDistribution] = {}
    undecided: set[str] = set()
    for each in distributions:
        name = normalised(each.name)
        applies = _applies(each.marker, known)
        if applies is None or (applies and name in entries):
            undecided.add(name)
        elif applies:
            entries[name] = each
    return AppliedLock(entries, frozenset(undecided))


def _incompatible(path: str, pn: str | None, message: str) -> Finding:
    return Finding(
        code=HEADER_INCOMPATIBLE,
        severity=Severity.error,
        path=path,
        subject=pn,
        message=f"{path}: {message}",
        action="Change the header to what the kernel's environment holds, or build the part on a provider whose "
        "lock satisfies it.",
    )


def _problem(requirement: Requirement, target: TargetEnvironment, lock: AppliedLock) -> str | None:
    """Why ``lock`` in ``target`` doesn't satisfy ``requirement``, or can't be shown to; None when it does."""
    name = requirement.name
    applies = _applies(requirement.marker, target.markers())
    if applies is None:
        return f"the marker of {name}, {requirement.marker}, reads what {target} doesn't fix"
    if not applies:
        return None
    if requirement.url:
        return f"the header gives {name} as a direct URL, which can't be checked against the lock"
    if name in lock.undecided:
        return f"the lock's entries for {name} can't be decided for {target}"
    entry = lock.entries.get(name)
    if entry is None:
        return f"the header needs {name} and the lock holds none for {target}"
    missing = sorted(set(requirement.extras) - set(entry.extras))
    if missing:
        return f"the header asks for {name}[{','.join(missing)}] and the lock names no such extra"
    if not satisfies(entry.version, requirement.specifier):
        return f"the header pins {name}{requirement.specifier} and the lock holds {entry.version or 'a direct URL'}"
    return None


def _unpinned_kernel(header: Header, target: TargetEnvironment) -> str | None:
    """Why no requirement naming the header's kernel applies in ``target``, or None when one does or may. An
    undecidable marker already has its own finding, so only requirements whose markers are all false count."""
    named = [each for each in header.requirements if _KERNEL_OF.get(each.name) is header.kernel]
    if any(_applies(each.marker, target.markers()) is not False for each in named):
        return None
    return f"the header selects {header.kernel.value} and no pin of it applies on {target.platform}"


def incompatibilities(
    part: PartHeader, target: TargetEnvironment, distributions: Iterable[ResolvedDistribution]
) -> tuple[Finding, ...]:
    """One finding for the header's Python if the selected interpreter doesn't meet it, and one for each dependency
    that applies in ``target`` and that the lock entries applying there don't satisfy or can't be shown to
    (FR-072). ``distributions`` is the chosen manifest's resolved set. A dependency whose marker is false in
    ``target`` doesn't apply there, as the installer would leave it out, but the kernel the header selects must
    have a requirement that applies, or the lock's kernel would build the part unchecked."""
    header = part.header
    found: list[Finding] = []
    if not satisfies(target.python, header.requires_python):
        message = f"the header requires Python {header.requires_python} and the lock selects {target.python}"
        found.append(_incompatible(part.path, part.pn, message))
    unpinned = _unpinned_kernel(header, target)
    if unpinned is not None:
        found.append(_incompatible(part.path, part.pn, unpinned))
    lock = applied_lock(distributions, target)
    for each in header.requirements:
        problem = _problem(each, target, lock)
        if problem is not None:
            found.append(_incompatible(part.path, part.pn, problem))
    return tuple(found)
