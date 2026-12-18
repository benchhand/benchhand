# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's judgement of a rule list's bundle, by the list's origin (spec 002, FR-024, FR-025, FR-039, FR-045,
FR-046, FR-048; research R12; data-model.md, "How the host judges a bundle").

``load_bundle`` first loads the list's scope, which verifies the packaged manifest and descriptor set (FR-023): a
descriptor set that differs from its manifest refuses the load for every origin, with the action "reinstall
benchhand", before any bundle is read and never with a recompile (FR-024 step 1). It reads the list's bytes, then
its bundle, and judges the bundle in FR-045's one order. Every step before the last reads only the bundle's JSON
and its base64-decoded payload bytes:

1. no file is ``missing``;
2. the size against the fixed 4 MiB cap, which stops the read (an oversized bundle is ``malformed``, and past the
   cap refused with ``cel.limit.exceeded`` when its list isn't a project's), and the JSON depth bound;
3. the JSON against ``Cel.Bundle``, a payload's base64 form included: ``malformed``;
4. ``rule_list`` against the list's path, scope, kind and output type: ``wrong_list``;
5. the recorded profile digest, the checker and the source hash: ``profile_changed``, ``checker_changed`` and
   ``source_changed``; then that the bundle holds an explanation exactly when the list's choices have one, or
   ``source_changed`` (a list that doesn't read as a rule list is the same);
6. each payload's SHA-256 over its decoded bytes: ``payload_mismatch``;
7. only then each payload is deserialized, and one that isn't a ``CheckedExpr`` is ``malformed``.

The recovery is one table for every result but valid. A project's list is compiled once, through the caller's
``Compiler``, and the bundle it wrote is judged again; one that is still not valid refuses the load. One of
benchhand's own lists, or a provider's, refuses the load with the file named and ``benchhand rules compile``. No
function here writes: the compile is the caller's, so a provider's package is never opened for writing (FR-039).
A bundle isn't signed: there is no MAC and no per-user key (ADR-0026).

A list, a bundle and a project's compile read and write only inside the root of the list's origin, and a file
that isn't regular is refused (FR-046). With an ``Opener`` (spec 011's ``ToolReport.open_input``), the list and
the bundle are read once through it, and those bytes are the ones judged and evaluated; without one, the read is
the confined default of ``storage.inside``. A verified bundle gives ``Program`` values that ``CelHost.eval``
runs without checking them again (FR-025)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from io import BufferedIOBase
from pathlib import Path
from typing import Final

from benchhand_contracts.models.cel.bundle_schema import (
    CompiledExpression,
    CompileReason,
    OutputType,
    RuleListCompile,
    RuleListKind,
    RulesBundle,
)
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.validation import violations
from pydantic import JsonValue, ValidationError

from benchhand_core.cel.findings import COMPILE_FAILED, LIMIT_EXCEEDED
from benchhand_core.cel.host import (
    SLOT_OUTPUT_TYPES,
    CelHost,
    LoadedScope,
    PayloadRefused,
    Program,
    ProgramRole,
    _verified_bundle_program,
)
from benchhand_core.cel.limits import MAX_ARTIFACT_BYTES, MAX_JSON_DEPTH
from benchhand_core.cel.profile import ScopeProfile, ScopeRefused
from benchhand_core.middleware.containment import InputOutsideRoots
from benchhand_core.middleware.parse import nests_deeper_than
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES, parse_yaml
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)

BUNDLE_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/cel/bundle.schema.json"
LIST_SUFFIX: Final = ".celpolicy"
BUNDLE_SUFFIX: Final = ".celbundle.json"
PROJECT_LISTS: Final = "design/rules"
"""A project's lists, relative to the project folder."""
PROJECT_BUNDLES: Final = ".benchhand/rules"
"""A project's bundles, relative to the project folder (FR-013)."""

BUNDLE_MISSING = "cel.bundle.missing"
BUNDLE_STALE = "cel.bundle.stale"
BUNDLE_PAYLOAD_MISMATCH = "cel.bundle.payload_mismatch"
BUNDLE_MALFORMED = "cel.bundle.malformed"
BUNDLE_WRONG_LIST = "cel.bundle.wrong_list"
PATH_OUTSIDE_ROOT = "cel.path.outside_root"

COMPILE_ACTION = "Compile the list again with `benchhand rules compile`."
SOURCE_ACTION = "Make the list's source smaller."

Opener = Callable[[Path], BufferedIOBase]
"""Opens a file for reading, as spec 011's ``ToolReport.open_input`` does; the caller closes nothing, the read does."""


class Origin(StrEnum):
    """Who owns a rule list (data-model.md, ``RuleListSource``), which decides what follows a bundle that isn't
    valid."""

    benchhand = "benchhand"
    provider = "provider"
    project = "project"


@dataclass(frozen=True)
class BundleFile:
    """A file the load read, by its spec 011 root and the path relative to it: ``package`` or ``provider``, or
    None for a path in the project folder (FR-050)."""

    root: str | None
    path: str

    @property
    def name(self) -> str:
        return self.path if self.root is None else f"{self.root}:{self.path}"


@dataclass(frozen=True)
class RuleListSource:
    """One rule list to load. ``file`` is the list's path relative to its origin's root, as ``CompiledRuleList.file``
    records it (FR-012). ``root`` is benchhand's package data folder, the provider's package folder, or the project
    folder, whose list is then ``design/rules/<file>`` and whose bundle is ``.benchhand/rules/<stem>.celbundle.json``
    (FR-013). The bundle of the other two origins sits beside the list."""

    origin: Origin
    kind: RuleListKind
    file: str
    root: Path
    provider: str | None = None
    """The registered name of the policy provider that owns a provider's list, which a load report names once the
    list is applied (FR-050). None for any other origin."""

    def __post_init__(self) -> None:
        if not self.file.endswith(LIST_SUFFIX):
            raise ValueError(f"a rule list's file name ends in {LIST_SUFFIX}")
        if self.provider is not None and self.origin is not Origin.provider:
            raise ValueError("only a provider's list names a provider")

    @property
    def scope(self) -> str:
        return f"rule_list.{self.kind.value}"

    @property
    def output_type(self) -> OutputType:
        return OutputType(SLOT_OUTPUT_TYPES[ScopeSlot(self.kind.value)])

    @property
    def bundle_file(self) -> str:
        """The bundle's path relative to its folder: the list's, with ``.celpolicy`` replaced."""
        return self.file.removesuffix(LIST_SUFFIX) + BUNDLE_SUFFIX

    @property
    def list_root(self) -> Path:
        return self.root / PROJECT_LISTS if self.origin is Origin.project else self.root

    @property
    def bundle_root(self) -> Path:
        return self.root / PROJECT_BUNDLES if self.origin is Origin.project else self.root

    @property
    def list_place(self) -> BundleFile:
        return self._place(PROJECT_LISTS, self.file)

    @property
    def bundle_place(self) -> BundleFile:
        return self._place(PROJECT_BUNDLES, self.bundle_file)

    def _place(self, project_folder: str, relative: str) -> BundleFile:
        if self.origin is Origin.project:
            return BundleFile(None, f"{project_folder}/{relative}")
        return BundleFile("package" if self.origin is Origin.benchhand else "provider", relative)


Compiler = Callable[[RuleListSource, bytes, CompileReason, ScopeProfile], RuleListCompile]
"""Compiles a project's list once and writes its bundle under ``.benchhand/rules/``: given the source, the list's
bytes (read once, FR-046), the reason and the scope's profile as the load read it, it returns the compile it ran,
whose ``sha256`` the bundle the load then judges must match. It is ``compile.compile_rule_list``;
a failed compile raises ``CompileRefused``, which stops the load with no older bundle evaluated (FR-040)."""


@dataclass(frozen=True, eq=False)
class LoadedBundle:
    """A verified bundle: the contract model, the output's program and the explanation's, when the list has one,
    each ready for ``CelHost.eval`` without a second check (FR-025). ``compiled`` is the compile the load ran, for
    a project's list that needed one. ``read`` lists each file the load read, in order. ``text`` is the list's
    bytes, read once: the bytes the bundle was judged against."""

    source: RuleListSource
    bundle: RulesBundle
    output: Program
    explanation: Program | None
    compiled: RuleListCompile | None
    read: tuple[BundleFile, ...]
    text: bytes


class BundleRefused(Exception):
    """A bundle the load refuses. ``findings`` holds the refusal, ``compiled`` the compile the load ran before it
    (a project's list whose new bundle still isn't valid) and ``read`` each file read before the refusal."""

    def __init__(
        self,
        findings: list[Finding],
        read: list[BundleFile],
        compiled: RuleListCompile | None = None,
    ) -> None:
        super().__init__("; ".join(finding.message for finding in findings))
        self.findings = tuple(finding.model_copy(deep=True) for finding in findings)
        self.read = tuple(read)
        self.compiled = compiled


class CompileRefused(Exception):
    """A compile that stops the load of its list (FR-040): no trusted tool, a tool not of record, a list that
    doesn't compile or a bound passed. ``findings`` holds the refusal."""

    def __init__(self, findings: list[Finding]) -> None:
        super().__init__("; ".join(finding.message for finding in findings))
        self.findings = tuple(finding.model_copy(deep=True) for finding in findings)


def load_bundle(
    host: CelHost,
    source: RuleListSource,
    *,
    opener: Opener | None = None,
    compiler: Compiler | None = None,
) -> LoadedBundle:
    """The verified bundle of ``source``, judged in FR-045's order, or ``BundleRefused``.

    ``host`` must type the scope ``rule_list.<kind>`` by the slot of the same name. A project's list whose bundle
    isn't valid is compiled once through ``compiler`` and the new bundle judged again; with no ``compiler`` it is
    refused like any other list. A list that isn't there is refused with ``cel.bundle.missing``, as the project
    loader refuses it."""
    files = _Files(source, opener)
    try:
        loaded = host.load(source.scope)
    except ScopeRefused as refused:
        raise BundleRefused(list(refused.findings), files.reads) from None
    text = files.list_bytes()
    judge = _Judge(host, loaded, source, text)
    try:
        return judge.verified(files.bundle_bytes(), files.reads, None)
    except _NotValid as first:
        if first.reason is None or source.origin is not Origin.project or compiler is None:
            raise BundleRefused([first.finding], files.reads) from None
        try:
            # once; the bytes are the ones read once, and the profile the one loaded (FR-046)
            compiled = compiler(source, text, first.reason, loaded.profile)
        except CompileRefused as refused:
            raise BundleRefused(list(refused.findings), files.reads) from None
    written = files.written_bundle_bytes()
    if isinstance(written, bytes) and hashlib.sha256(written).hexdigest() != compiled.sha256:
        place = source.bundle_place
        message = f"{place.name}: the bundle changed after the compile published it"
        raise BundleRefused([_finding(source, place, COMPILE_FAILED, message)], files.reads, compiled)
    try:
        return judge.verified(written, files.reads, compiled)
    except _NotValid as again:
        raise BundleRefused([again.finding], files.reads, compiled) from None


# --- reading, confined to the root of the origin (FR-046, FR-048) -----------------------------------------------


@dataclass(frozen=True)
class _Oversized:
    """A bundle past ``MAX_ARTIFACT_BYTES``: the read stopped at the cap."""


class _OutsideRoot(Exception):
    """A path outside its root, or a file that isn't regular."""

    def __init__(self, given: str, why: str) -> None:
        super().__init__(why)
        self.given = given
        self.why = why


class _Files:
    """The reads of one load: the list and the bundle, each inside the root of the list's origin, through the
    caller's opener when it gave one. ``reads`` lists each file read, in order."""

    def __init__(self, source: RuleListSource, opener: Opener | None) -> None:
        self._source = source
        self._opener = opener
        self.reads: list[BundleFile] = []

    def list_bytes(self, within: Path | None = None) -> bytes:
        """The list's bytes, read once. Raises ``BundleRefused`` for a path outside its root, a file that isn't
        regular, no file and a list past the text-read cap. ``within``, a resolved folder under the list's root,
        confines the read further: the list is resolved once against it, checked, and that resolved path is read,
        while the list keeps its name from the root (FR-069)."""
        source = self._source
        place = source.list_place
        root, relative = source.list_root, source.file
        if within is not None:
            root, relative = within, os.path.relpath(source.list_root.resolve() / source.file, within)
        try:
            return self._read(root, relative, MAX_TEXT_BYTES, place, self._opener)
        except FileNotFoundError:
            message = f"{place.name}: the list isn't there"
            raise BundleRefused([_finding(source, place, BUNDLE_MISSING, message)], self.reads) from None
        except FileOverCapError:
            message = f"{place.name}: the list is larger than {MAX_TEXT_BYTES} bytes, the fixed text-read cap (FR-048)"
            raise BundleRefused(
                [_finding(source, place, LIMIT_EXCEEDED, message, SOURCE_ACTION)], self.reads
            ) from None
        except _OutsideRoot as outside:
            raise self._outside(_OutsideRoot(source.file, outside.why)) from None

    def bundle_bytes(self) -> bytes | _Oversized | None:
        """The bundle's bytes, ``_Oversized`` when the cap stopped the read, or None when it has no file."""
        return self._bundle(self._opener)

    def written_bundle_bytes(self) -> bytes | _Oversized | None:
        """The bundle the compile just wrote, which is an output of the load and not an input, so no opener."""
        before = len(self.reads)
        try:
            return self._bundle(None)
        finally:
            del self.reads[before:]

    def _bundle(self, opener: Opener | None) -> bytes | _Oversized | None:
        source = self._source
        place = source.bundle_place
        try:
            return self._read(source.bundle_root, source.bundle_file, MAX_ARTIFACT_BYTES, place, opener)
        except FileNotFoundError:
            return None
        except FileOverCapError:
            return _Oversized()
        except _OutsideRoot as outside:
            raise self._outside(outside) from None

    def _outside(self, outside: _OutsideRoot) -> BundleRefused:
        message = f"the path {outside.given} {outside.why}"
        return BundleRefused([_finding(self._source, None, PATH_OUTSIDE_ROOT, message)], self.reads)

    def _read(self, root: Path, relative: str, cap: int, place: BundleFile, opener: Opener | None) -> bytes:
        """The bytes of ``relative`` below ``root``, at most ``cap`` of them. Raises ``_OutsideRoot`` for a path that
        resolves outside ``root`` or a file that isn't regular, ``FileOverCapError`` past the cap and
        ``FileNotFoundError`` for no file."""
        try:
            path = inside(root, relative)
        except PathOutsideRootError:
            raise _OutsideRoot(relative, "resolves outside its root") from None
        try:
            data = read_regular(path, cap) if opener is None else _opened(opener, path, cap)
        except NotRegularFileError:
            raise _OutsideRoot(relative, "isn't a regular file") from None
        except InputOutsideRoots:
            raise _OutsideRoot(relative, "resolves outside every root of the call") from None
        except FileOverCapError:
            self.reads.append(place)
            raise
        self.reads.append(place)
        return data


def _opened(opener: Opener, path: Path, cap: int) -> bytes:
    with opener(path) as handle:
        data = handle.read(cap + 1)
    if len(data) > cap:
        raise FileOverCapError(path, cap)
    return data


# --- the judgement (FR-045) -------------------------------------------------------------------------------------


class _NotValid(Exception):
    """A bundle that isn't valid: its reason (a ``RuleListCompile`` reason) and its refusal. A reason of None is a
    refusal that no recompile follows, for any origin: a bundle nested past the depth bound (FR-048)."""

    def __init__(self, reason: CompileReason | None, finding: Finding) -> None:
        super().__init__(finding.message)
        self.reason = reason
        self.finding = finding


def _finding(
    source: RuleListSource,
    place: BundleFile | None,
    code: str,
    message: str,
    action: str | None = None,
    **location: int | str,
) -> Finding:
    """A refusal about ``place``: a project file by its ``path``, any other by its root and relative path as
    ``host_path``; ``place`` None for a path as given that may not be one (``cel.path.outside_root``, whose message
    names it). ``location`` may hold ``line``, ``column`` and ``pointer``."""
    fields: dict[str, object] = {
        "code": code,
        "severity": Severity.error,
        "subject": source.scope,
        "message": message,
    }
    if place is not None:
        fields["path" if place.root is None else "host_path"] = place.name
    if action is not None:
        fields["action"] = action
    return Finding.model_validate(fields | dict(location))


class _Judge:
    """FR-045's judgement of one list's bundle against the scope the host loaded and the list's bytes."""

    def __init__(self, host: CelHost, loaded: LoadedScope, source: RuleListSource, text: bytes) -> None:
        self._host = host
        self._loaded = loaded
        self._source = source
        self._text = text
        self._digest = hashlib.sha256(text).hexdigest()

    def verified(
        self, data: bytes | _Oversized | None, reads: list[BundleFile], compiled: RuleListCompile | None
    ) -> LoadedBundle:
        """The ``LoadedBundle`` of the bundle bytes ``data``; raises ``_NotValid`` for any other result."""
        bundle = self._contract(self._readable(data))
        self._wrong_list(bundle)
        self._stale(bundle)
        self._explained(bundle)
        decoded = self._payloads(bundle)
        output = self._program(decoded[0], ProgramRole.output)
        explanation = None if len(decoded) == 1 else self._program(decoded[1], ProgramRole.explanation)
        return LoadedBundle(self._source, bundle, output, explanation, compiled, tuple(reads), self._text)

    def _fail(
        self,
        reason: CompileReason | None,
        code: str,
        message: str,
        action: str | None = COMPILE_ACTION,
        **where: int | str,
    ) -> _NotValid:
        place = self._source.bundle_place
        finding = _finding(self._source, place, code, f"{place.name}: {message}", action, **where)
        return _NotValid(reason, finding)

    def _readable(self, data: bytes | _Oversized | None) -> bytes:
        if data is None:
            raise self._fail(CompileReason.missing, BUNDLE_MISSING, "the list has no bundle")
        if isinstance(data, _Oversized):
            message = f"the bundle is larger than {MAX_ARTIFACT_BYTES} bytes, the fixed bound MAX_ARTIFACT_BYTES (FR-048)"
            raise self._fail(CompileReason.malformed, LIMIT_EXCEEDED, message)
        return data

    def _contract(self, data: bytes) -> RulesBundle:
        """The bundle's JSON against ``Cel.Bundle``: ``malformed`` for text that isn't JSON, a contract failure
        and a payload that isn't base64; ``cel.limit.exceeded`` past the depth bound."""
        document = self._document(data)
        found = violations(BUNDLE_SCHEMA_ID, document)
        if found:
            at = found[0].pointer or "/"
            raise self._fail(
                CompileReason.malformed,
                BUNDLE_MALFORMED,
                f"the bundle breaks its contract Cel.Bundle at {at}",
            )
        try:
            return RulesBundle.model_validate(document)
        except ValidationError:
            raise self._fail(
                CompileReason.malformed, BUNDLE_MALFORMED, "the bundle breaks its contract Cel.Bundle"
            ) from None

    def _document(self, data: bytes) -> JsonValue:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise self._fail(
                CompileReason.malformed, BUNDLE_MALFORMED, "the bundle isn't UTF-8 JSON"
            ) from None
        if nests_deeper_than(text, MAX_JSON_DEPTH):
            message = f"the bundle is nested deeper than {MAX_JSON_DEPTH} levels, the fixed bound MAX_JSON_DEPTH (FR-048)"
            raise self._fail(None, LIMIT_EXCEEDED, message)
        try:
            return json.loads(text, object_pairs_hook=_unique_members)
        except json.JSONDecodeError as bad:
            raise self._fail(
                CompileReason.malformed,
                BUNDLE_MALFORMED,
                "the bundle isn't JSON",
                line=bad.lineno,
                column=bad.colno,
            ) from None
        except (ValueError, RecursionError):
            raise self._fail(CompileReason.malformed, BUNDLE_MALFORMED, "the bundle isn't JSON") from None

    def _wrong_list(self, bundle: RulesBundle) -> None:
        """``rule_list`` against the list's path, scope, kind and output type. A project's path is the list's
        under ``design/rules/``, never the bundle's folder."""
        named, source = bundle.rule_list, self._source
        for what, found, expected in (
            ("path", named.file, source.file),
            ("scope", named.scope, source.scope),
            ("kind", named.kind, source.kind),
            ("output type", named.output_type, source.output_type),
        ):
            if found != expected:
                message = f"the bundle is of another list: its {what} differs"
                raise self._fail(CompileReason.wrong_list, BUNDLE_WRONG_LIST, message)

    def _stale(self, bundle: RulesBundle) -> None:
        """The profile digest, the checker and the source hash, in that order (FR-024 step 3)."""
        if bundle.profile_sha256 != self._loaded.profile_digest:
            raise self._stale_reason(CompileReason.profile_changed)
        if not self._checker_of_record(bundle):
            raise self._stale_reason(CompileReason.checker_changed)
        if bundle.rule_list.source_sha256 != self._digest:
            raise self._stale_reason(CompileReason.source_changed)

    def _explained(self, bundle: RulesBundle) -> None:
        """The bundle holds an explanation exactly when the list's choices have explanations (FR-019), judged
        before any payload hash like the Go verifier does: a bundle that differs, or a list that can't be read as
        a rule list, is ``source_changed``."""
        if _calls_for_explanation(self._text) is not (bundle.explanation is not None):
            raise self._stale_reason(CompileReason.source_changed)

    def _stale_reason(self, reason: CompileReason) -> _NotValid:
        return self._fail(reason, BUNDLE_STALE, f"the bundle is stale, reason {reason.value}")

    def _checker_of_record(self, bundle: RulesBundle) -> bool:
        checker = bundle.checker
        return any(
            record.engine.value == checker.engine
            and record.version == checker.version
            and record.cel_go == checker.cel_go
            for record in self._loaded.manifest.checkers_of_record
        )

    def _payloads(self, bundle: RulesBundle) -> list[bytes]:
        """Each payload's bytes, the output's first, once every SHA-256 matches its decoded bytes."""
        named = [("output", bundle.output)]
        if bundle.explanation is not None:
            named.append(("explanation", bundle.explanation))
        return [self._payload(name, expression) for name, expression in named]

    def _payload(self, name: str, expression: CompiledExpression) -> bytes:
        try:
            decoded = base64.b64decode(expression.payload, validate=True)
        except binascii.Error:
            raise self._fail(
                CompileReason.malformed, BUNDLE_MALFORMED, f"the {name} payload isn't base64"
            ) from None
        if hashlib.sha256(decoded).hexdigest() != expression.sha256:
            message = f"the {name} payload's SHA-256 differs from its bytes"
            raise self._fail(CompileReason.payload_mismatch, BUNDLE_PAYLOAD_MISMATCH, message)
        return decoded

    def _program(self, payload: bytes, role: ProgramRole) -> Program:
        """The program of a payload whose hash matched: the one deserialization of the judgement."""
        checked = _verified_bundle_program(
            self._source.scope, self._loaded.profile_digest, payload, role=role
        )
        try:
            return self._host.program(self._source.scope, checked)
        except PayloadRefused:
            message = f"the {role.value} payload isn't a CheckedExpr this scope's environment reads"
            raise self._fail(CompileReason.malformed, BUNDLE_MALFORMED, message) from None


def _calls_for_explanation(text: bytes) -> bool | None:
    """Whether the list's first choice has an explanation, the field the Go verifier reads (``HasExplanations``:
    the walker refuses a list where only some choices have one). None when the text isn't a list of that shape,
    which matches no bundle, so the judgement fails closed."""
    try:
        document = parse_yaml(text.decode("utf-8"))
    except ValueError:  # UnicodeDecodeError and FormatError, the bounded loader's refusals, are ValueErrors
        return None
    rule = document.get("rule") if isinstance(document, dict) else None
    match = rule.get("match") if isinstance(rule, dict) else None
    first = match[0] if isinstance(match, list) and match else None
    return "explanation" in first if isinstance(first, dict) else None


def _unique_members(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    members: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in members:
            raise ValueError("a repeated key")
        members[key] = value
    return members
