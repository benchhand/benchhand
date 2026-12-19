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
  finding that names the file: no block, two blocks, TOML that doesn't parse, or dependencies that name neither
  kernel or both.
- ``kernel_mismatches`` refuses a kernel that the call names explicitly where a part's header names another one
  (``kernel.kernel_mismatch``, one finding per part), before any kernel runs.
- ``group_by_kernel`` splits a record's parts by the kernel each header names, as a record may mix kernels (FR-010).
- ``incompatibilities`` checks a header against the environment the chosen manifest's lock selects, an interpreter
  and the locked distributions, and gives one ``kernel.header_incompatible`` finding for each Python or pin the lock
  doesn't satisfy. The lock selects what runs, and the header declares what the part needs.
- ``default_header`` is the build123d header that a part a benchhand tool scaffolds gets (FR-010).

A header with no ``requires-python`` asks nothing of the interpreter. A version or specifier that this module can't
read as a release number is never satisfied: the check fails closed.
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

from benchhand_core.providers.environments.key import ResolvedDistribution

HEADER_INVALID = "kernel.header_invalid"
HEADER_INCOMPATIBLE = "kernel.header_incompatible"
KERNEL_MISMATCH = "kernel.kernel_mismatch"
MAX_MODEL_BYTES = 1 << 20
"""The most of a ``model.py`` the host reads for its header: 1 MiB."""

DEFAULT_REQUIRES_PYTHON = ">=3.12,<3.13"
DEFAULT_DEPENDENCIES = ("build123d==0.13.0", "cadquery-ocp-novtk==8.0.1.1.0")
"""The build123d header of a new part: kernel-build123d's pins of the same two distributions
(``providers/kernel/locks/build123d/pyproject.toml``). A test holds them to that lock. The part SDK's pin joins
them when K8 gives the standalone script (FR-050)."""

_BLOCK = re.compile(r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(?:^#(?:| .*)$\s)+)^# ///$")
"""PEP 723's reference expression for an inline metadata block."""
_NAME = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*(?:\[[^\]]*\])?\s*(?P<rest>.*)$"
)
_RELEASE = re.compile(r"^(?P<release>[0-9]+(?:\.[0-9]+)*)$")
_CLAUSE = re.compile(r"^(?P<op>===|==|!=|~=|<=|>=|<|>)\s*(?P<version>[0-9A-Za-z.*+!_-]+)$")
_KERNEL_OF = {"cadquery": KernelName.cadquery, "build123d": KernelName.build123d}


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
    """One dependency of a header: its normalised name and its specifier as written, ``""`` for none."""

    name: str
    specifier: str

    @property
    def pin(self) -> str | None:
        """The version of an exact ``==`` pin with no wildcard, or None."""
        clause = _CLAUSE.match(self.specifier)
        if clause and clause["op"] == "==" and "*" not in clause["version"] and "," not in self.specifier:
            return clause["version"]
        return None


@dataclass(frozen=True)
class Header:
    """A part's inline script header: its Python, its dependencies and the kernel they name."""

    requires_python: str | None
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


def _requirement(text: str) -> Requirement | None:
    found = _NAME.match(text.split(";", 1)[0])
    if found is None:
        return None
    rest = found["rest"].strip()
    return Requirement(normalised(found["name"]), "" if rest.startswith("@") else re.sub(r"\s+", "", rest))


def _requirements(table: Mapping[str, object], path: str) -> tuple[Requirement, ...]:
    declared = table.get("dependencies", [])
    if not isinstance(declared, list) or not all(isinstance(each, str) for each in declared):
        raise _refused(path, "its `dependencies` isn't a list of requirement strings")
    parsed = [_requirement(each) for each in declared]
    if None in parsed:
        raise _refused(path, "one of its dependencies isn't a requirement")
    return tuple(each for each in parsed if each is not None)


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
    ``HeaderRefused`` for no block, two, a block that isn't TOML, or dependencies that don't name one kernel."""
    table = _table(text, path)
    python = table.get("requires-python")
    if python is not None and not isinstance(python, str):
        raise _refused(path, "its `requires-python` isn't a string")
    requirements = _requirements(table, path)
    return Header(python, requirements, _kernel(requirements, path))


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


def _release(version: str) -> tuple[int, ...] | None:
    found = _RELEASE.match(version)
    return tuple(int(each) for each in found["release"].split(".")) if found else None


def _padded(left: tuple[int, ...], right: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    size = max(len(left), len(right))
    return left + (0,) * (size - len(left)), right + (0,) * (size - len(right))


def _compare(op: str, have: tuple[int, ...], want: tuple[int, ...]) -> bool:
    left, right = _padded(have, want)
    return {"==": left == right, "!=": left != right, ">=": left >= right, "<=": left <= right, ">": left > right,
            "<": left < right}[op]  # fmt: skip


def _wildcard(op: str, have: tuple[int, ...], want: str) -> bool:
    prefix = _release(want.removesuffix(".*"))
    if prefix is None:
        return False
    matches = have[: len(prefix)] == prefix
    return matches if op == "==" else not matches


def _compatible(have: tuple[int, ...], want: tuple[int, ...]) -> bool:
    return len(want) > 1 and _compare(">=", have, want) and have[: len(want) - 1] == want[:-1]


def _clause_holds(version: str, clause: str) -> bool:
    parts = _CLAUSE.match(clause)
    if parts is None:
        return False
    op, want = parts["op"], parts["version"]
    if op == "===":
        return version == want
    have = _release(version)
    if have is None:
        return False
    if want.endswith(".*"):
        return op in {"==", "!="} and _wildcard(op, have, want)
    target = _release(want)
    if target is None:
        return False
    return _compatible(have, target) if op == "~=" else _compare(op, have, target)


def satisfies(version: str, specifier: str) -> bool:
    """Whether ``version``, a release such as ``3.12.7``, meets ``specifier``, comma-separated PEP 440 clauses. No
    specifier is met by any version. A version or clause this can't read as a release number is not met."""
    clauses = [each for each in specifier.split(",") if each.strip()]
    return all(_clause_holds(version, each.strip()) for each in clauses)


def locked_versions(distributions: Iterable[ResolvedDistribution]) -> dict[str, str]:
    """The version of each locked distribution by its normalised name, from the resolved set that spec 010's
    accessor or ``parse_resolved_set`` gives."""
    return {normalised(each.name): each.version for each in distributions}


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


def incompatibilities(part: PartHeader, python: str, locked: Mapping[str, str]) -> tuple[Finding, ...]:
    """One finding for the header's Python if the selected interpreter ``python`` (``3.12.7``) doesn't meet it, and
    one for each dependency the lock doesn't hold or holds at a version the header's specifier doesn't allow. The
    lock is ``locked_versions`` of the chosen manifest's resolved set (FR-072)."""
    header = part.header
    found: list[Finding] = []
    if header.requires_python is not None and not satisfies(python, header.requires_python):
        found.append(
            _incompatible(
                part.path,
                part.pn,
                f"the header requires Python {header.requires_python} and the lock selects {python}",
            )
        )
    for each in header.requirements:
        have = locked.get(each.name)
        if have is None:
            found.append(
                _incompatible(part.path, part.pn, f"the header needs {each.name} and the lock holds none")
            )
        elif not satisfies(have, each.specifier):
            found.append(
                _incompatible(
                    part.path,
                    part.pn,
                    f"the header pins {each.name}{each.specifier} and the lock holds {have}",
                )
            )
    return tuple(found)
