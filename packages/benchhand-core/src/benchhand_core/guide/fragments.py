# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Guide fragments: a ``FlowGuideFragment`` resolved to a file and a heading, read by name from the shipped guide
resources (spec 008, B5; FR-021, FR-050, FR-052; ADR-0026).

A fragment such as ``guides/parts-units.md#part-unit`` is a path relative to the shipped ``flow.toml`` and an optional
heading anchor. ``resolve`` splits the two after checking the fragment against the contract's
``FlowGuideFragment`` pattern, so ``..``, an absolute path or a stray character is refused before any file is
read. ``GuideReader`` then reads the file, or the tool notes ``tools.md``, by name from the package resources
with ``importlib.resources`` and slices the section under the heading.

Each file read goes once to the reader's sink as a ``ReportedInput`` of spec 011 under the named root
``package``, its path relative to the package folder. The ``flow.guide`` binding (bead ``bhn-itwi``) hands them
to the call's ``ToolReport``. A missing or unreadable file, or a heading the file lacks, raises
``FragmentInvalid``: status ``error`` with ``guide.fragment_invalid``, whose message is fixed and quotes no path,
heading, file content or OS error text, only the errno name. No default text stands in. A failed read of the
shipped flow raises the ``OSError`` itself, which the guide service maps.
"""

from __future__ import annotations

import errno
import hashlib
import posixpath
import re
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.middleware.containment import NamedRoot
from benchhand_core.middleware.step import ReportedInput
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES as MAX_GUIDE_BYTES
from benchhand_core.storage.inside import FileOverCapError, read_regular

__all__ = [
    "FRAGMENT_INVALID",
    "SHIPPED_FLOW",
    "TOOL_NOTES",
    "FragmentInvalid",
    "FragmentTarget",
    "GuidePackage",
    "GuideReader",
    "PackageReadSink",
    "resolve",
    "section",
    "slug",
]

FRAGMENT_INVALID = "guide.fragment_invalid"
"""A fragment or tool-notes path outside the guide folder, or a heading the file lacks (data-model.md)."""
SHIPPED_FLOW = "flow/data/flow.toml"
"""The shipped flow, relative to the package folder. A fragment is relative to its folder."""
TOOL_NOTES = "tools.md"
"""The tool notes, one heading per tool name, in the guide folder (FR-032)."""

_GUIDES = "guides"
_EXAMPLES = "examples"
_EXAMPLE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*(?:/[a-z0-9][a-z0-9_-]*)*\.[a-z0-9]+")
_EXAMPLE_SUBJECT = "guide example"
_NOT_AN_EXAMPLE = "A guide example is not a file name under examples/."
_FLOW_SCHEMA = contract_id("flow/flow.schema.json")
_FRAGMENT_DEF = f"{_FLOW_SCHEMA}#/$defs/FlowGuideFragment"
_FRAGMENT_SUBJECT = "guide fragment"
_NOTES_SUBJECT = "tool notes"
_NOT_A_FRAGMENT = "A guide fragment is not a Markdown file under guides/ with an optional heading anchor."
_UNREADABLE = "A guide file could not be read ({errno})."
_NOT_TEXT = "A guide file is not UTF-8 text."
_NO_HEADING = "A guide file holds no heading for the anchor it was asked for."

_HEADING = re.compile(r"(#{1,6}) +(.+?)")
_FENCE_OPENING = re.compile(r"( {0,3})(`{3,}(?=[^`]*$)|~{3,})(.*)")
"""A fence opens with three or more backticks or tildes, indented by at most three spaces (CommonMark). The info
string of a backtick fence holds no backtick."""

type PackageReadSink = Callable[[ReportedInput], None]
"""Where a reader reports each package file it read: spec 011's ``ReportedInput``, under ``package``."""


class FragmentInvalid(Exception):
    """A guide file that may not be read or lacks its heading; ``finding`` is its ``guide.fragment_invalid``,
    which the guide service returns on a result of status ``status``."""

    status = EnvelopeStatus.error

    def __init__(self, subject: str, message: str) -> None:
        super().__init__(message)
        fields = {"code": FRAGMENT_INVALID, "severity": Severity.error.value, "subject": subject}
        self.finding = Finding.model_validate(fields | {"message": message})


@dataclass(frozen=True)
class FragmentTarget:
    """A fragment resolved: its file relative to the guide folder with ``/`` separators, and its heading anchor,
    or None for the whole file."""

    file: str
    anchor: str | None


@dataclass(frozen=True)
class GuidePackage:
    """The package resource folder, the named root ``package``, and the shipped flow's path inside it."""

    root: Traversable
    flow: str = SHIPPED_FLOW

    @classmethod
    def shipped(cls) -> GuidePackage:
        """The installed ``benchhand_core`` package and its shipped flow."""
        return cls(root=files("benchhand_core"))

    @property
    def guides(self) -> str:
        """The guide folder relative to the package folder: ``guides/`` beside the flow."""
        return posixpath.join(posixpath.dirname(self.flow), _GUIDES)


def resolve(fragment: str) -> FragmentTarget:
    """Split ``fragment`` into its file and its heading anchor, or raise ``FragmentInvalid`` when it breaks the
    contract's ``FlowGuideFragment`` pattern. No file is looked at."""
    if violations(_FRAGMENT_DEF, fragment):
        raise FragmentInvalid(_FRAGMENT_SUBJECT, _NOT_A_FRAGMENT)
    path, _, anchor = fragment.partition("#")
    return FragmentTarget(file=path.removeprefix(f"{_GUIDES}/"), anchor=anchor or None)


def slug(heading: str) -> str:
    """The anchor of a heading, as Markdown renderers write it: the text stripped and lower-cased, every character
    other than a word character, whitespace, ``-`` or ``_`` dropped, and each whitespace character made a
    hyphen. Two headings can share a slug. An anchor then names the first of them (see ``section``)."""
    return re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", heading.strip().lower()))


def section(text: str, anchor: str) -> str | None:
    """The section of ``text`` under the first heading whose slug is ``anchor``: from that heading's line up to
    the next heading of the same or a higher level, or the end. A line inside a fenced block is never a heading:
    a fence is a backtick or tilde fence as CommonMark has it, and only a run of its own character, as long or
    longer, closes it. Where two headings share the slug, the first is the section. None when no heading has that
    slug."""
    lines = text.splitlines(keepends=True)
    start, level = -1, 0
    for index, depth, title in _headings(lines):
        if start < 0:
            if slug(title) == anchor:
                start, level = index, depth
        elif depth <= level:
            return "".join(lines[start:index])
    return "".join(lines[start:]) if start >= 0 else None


def _headings(lines: list[str]) -> Iterator[tuple[int, int, str]]:
    """Each ATX heading of ``lines`` outside a fenced block: its line index, its level and its text. A fence that
    never closes runs to the end."""
    fence: str | None = None
    for index, line in enumerate(lines):
        bare = (line.splitlines() or [""])[0]
        if fence is not None:
            fence = None if _closes(bare, fence) else fence
        elif opening := _FENCE_OPENING.fullmatch(bare):
            fence = opening[2]
        elif match := _HEADING.fullmatch(bare):
            yield index, len(match[1]), match[2]


def _closes(line: str, fence: str) -> bool:
    """Whether ``line`` closes the fence ``fence`` opened: at most three spaces of indent, a run of the same
    character at least as long, and only spaces or tabs after it."""
    return re.fullmatch(rf" {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*", line) is not None


class GuideReader:
    """Reads the shipped flow, guide fragments and tool notes of one package for one call, reporting each file
    once to ``sink`` the first time it is read. ``served`` is the tools the call's server serves
    (:func:`~benchhand_core.middleware.registry.served_tool_names`): the only tools a guide it reads may name.
    ``off`` is each tool a feature flag the run has off leaves out, with that flag: the rendered prose marks each
    mention of one off and says how to turn it on (:func:`~benchhand_core.guide.generated.fill`)."""

    def __init__(
        self,
        package: GuidePackage,
        sink: PackageReadSink,
        served: Collection[str],
        off: Mapping[str, str] | None = None,
    ) -> None:
        self._package = package
        self._sink = sink
        self.served = frozenset(served)
        self.off: Mapping[str, str] = dict(off or {})
        self._read_files: dict[str, bytes] = {}

    def flow(self) -> bytes:
        """The bytes of the shipped flow. A failed read raises its ``OSError``."""
        return self._read("", self._package.flow)

    def fragment(self, fragment: str) -> str:
        """The text of ``fragment``: the section under its anchor, or the whole file without one."""
        target = resolve(fragment)
        text = self._guide_text(target.file, _FRAGMENT_SUBJECT)
        return text if target.anchor is None else _section_of(text, target.anchor, _FRAGMENT_SUBJECT)

    def tool_note(self, tool: str) -> str:
        """The section of the tool notes under the heading of ``tool``'s name."""
        return _section_of(self._guide_text(TOOL_NOTES, _NOTES_SUBJECT), slug(tool), _NOTES_SUBJECT)

    def example(self, name: str) -> str:
        """The text of the shipped example file ``name``, such as ``part/model.py``, a path under ``examples/`` beside
        the flow of lower-case words, digits, ``-``, ``_`` and one ``.`` suffix per part, so it can't leave that
        folder. A name of another form, or a file that can't be read, raises ``FragmentInvalid``."""
        if _EXAMPLE_NAME.fullmatch(name) is None:
            raise FragmentInvalid(_EXAMPLE_SUBJECT, _NOT_AN_EXAMPLE)
        folder = posixpath.join(posixpath.dirname(self._package.flow), _EXAMPLES)
        try:
            data = self._read(folder, name)
        except OSError as failure:
            code = errno.errorcode.get(failure.errno or 0, "OSError")
            raise FragmentInvalid(_EXAMPLE_SUBJECT, _UNREADABLE.format(errno=code)) from None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise FragmentInvalid(_EXAMPLE_SUBJECT, _NOT_TEXT) from None

    def _guide_text(self, file: str, subject: str) -> str:
        try:
            data = self._read(self._package.guides, file)
        except OSError as failure:
            name = errno.errorcode.get(failure.errno or 0, "OSError")
            raise FragmentInvalid(subject, _UNREADABLE.format(errno=name)) from None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise FragmentInvalid(subject, _NOT_TEXT) from None

    def _read(self, folder: str, file: str) -> bytes:
        """Read ``file`` in the package's ``folder`` (the package folder itself for ``""``) by name, and report it
        the first time under ``package`` at its path in the package."""
        reported = posixpath.join(folder, file)
        if reported in self._read_files:
            return self._read_files[reported]
        data = _read_capped(self._package.root.joinpath(*reported.split("/")))
        self._read_files[reported] = data
        self._sink(
            ReportedInput(root=NamedRoot.package, path=reported, sha256=hashlib.sha256(data).hexdigest())
        )
        return data


def _read_capped(resource: Traversable) -> bytes:
    """A packaged file's bytes, at most `MAX_GUIDE_BYTES`. On disk it must be a regular file, read without
    blocking; a link to one is followed. A resource that isn't on disk, such as one in a zip, is read up to the cap."""
    if isinstance(resource, Path):
        return read_regular(resource, MAX_GUIDE_BYTES)
    with resource.open("rb") as stream:
        data = stream.read(MAX_GUIDE_BYTES + 1)
    if len(data) > MAX_GUIDE_BYTES:
        raise FileOverCapError(Path(resource.name), MAX_GUIDE_BYTES)
    return data


def _section_of(text: str, anchor: str, subject: str) -> str:
    found = section(text, anchor)
    if found is None:
        raise FragmentInvalid(subject, _NO_HEADING)
    return found
