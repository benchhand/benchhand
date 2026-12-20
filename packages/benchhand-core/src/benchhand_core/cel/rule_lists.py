# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loading and evaluating rule lists (spec 002, FR-025, FR-028 to FR-030, FR-039, FR-040, FR-046, FR-049, FR-050;
research R14; data-model.md, "Host values").

``load_rule_lists`` loads each list of its sources through ``bundle.load_bundle`` and returns one ``RuleLoadReport``,
which a refused load returns as well: the lists loaded, each compile run, the findings of the refusal, every file
read and every bundle written, each by its spec 011 root (``package``, ``provider`` or None for the project) and
its path relative to it, and the policy providers whose lists were applied. It stops at the first refusal, so the
inputs read before it are the ones reported. The adapter neither stamps nor audits: the calling tool does, from
this report (FR-050).

The manifest, descriptor set and declaration of each scope are inputs of the load too. With the caller's
``Opener`` (spec 011's ``ToolReport.open_input``, FR-046) every input, those three included, is read once through
it, and only those bytes are evaluated: the host builds the scope's environment from them and binds the
declaration to it, replacing any it held. Without an opener the reads are the confined default of ``bundle`` and
the packaged folder. The per-user key is not an input, and nothing here names it. A list that isn't there is
refused, as ``load_bundle`` refuses it, and the report names what was read before it.

``evaluate_rule_list`` types the activation once (``CelHost.prepare``) and evaluates a loaded list's output and,
when the list has explanations, its explanation on that one typed activation, each as ``CelHost.eval`` does,
without checking either again (FR-025, FR-029). The result holds the value, the explanation's text and the list's
own unknown finding, at the list's path: a failed evaluation gives ``cel.eval.unknown`` and no value, and a
dispatch that gave ``"unknown"`` gives ``cel.dispatch.unknown``, whose message is the explanation's text when there
is one, and keeps the value, which spec 001's merge reads for its fall-through (FR-030). A failed evaluation is
never a no-match, and an explanation that fails fails the list's evaluation, so no value stands on text that
couldn't be evaluated.

An explanation's result is authored text (FR-049): bounded to ``MAX_AUTHORED_TEXT_BYTES`` and with its control
characters escaped. It is the one place an activation value may show, and no other finding quotes one."""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from benchhand_contracts.models.cel.bundle_schema import RuleListCompile, RuleListKind

from benchhand_core.cel.bundle import (
    PATH_OUTSIDE_ROOT,
    BundleFile,
    BundleRefused,
    Compiler,
    LoadedBundle,
    Opener,
    Origin,
    RuleListSource,
    load_bundle,
)
from benchhand_core.cel.findings import DISPATCH_UNKNOWN, eval_finding, packaged_file
from benchhand_core.cel.host import CelHost
from benchhand_core.cel.limits import MAX_AUTHORED_TEXT_BYTES
from benchhand_core.cel.profile import ScopeRefused
from benchhand_core.middleware.containment import InputOutsideRoots
from benchhand_core.record.finding import Finding, Severity

__all__ = [
    "RuleListResult",
    "RuleLoadReport",
    "authored_text",
    "evaluate_rule_list",
    "load_rule_list",
    "load_rule_lists",
]

DISPATCH_UNKNOWN_MESSAGE = 'the dispatch list gave "unknown"'
PROFILE_OUTSIDE_MESSAGE = "the packaged profile of this scope resolves outside every root of the call"
UNKNOWN_VALUE = "unknown"
"""The value of a dispatch list that has no handler for its input."""


@dataclass(frozen=True)
class RuleLoadReport:
    """What a load did, for the calling tool's stamp (FR-050). ``lists`` are the lists loaded, ``compiles`` each
    compile run and ``findings`` the refusal that stopped the load, none for a load that succeeded. ``read`` holds
    each file read once, and ``written`` each bundle written, each by its spec 011 root and relative path.
    ``providers`` names each policy provider whose list was applied."""

    lists: tuple[LoadedBundle, ...]
    compiles: tuple[RuleListCompile, ...]
    findings: tuple[Finding, ...]
    read: tuple[BundleFile, ...]
    written: tuple[BundleFile, ...]
    providers: tuple[str, ...]

    @property
    def refused(self) -> bool:
        return bool(self.findings)


@dataclass(frozen=True)
class RuleListResult:
    """What evaluating one list gives (FR-028 to FR-030): its value, the text of the explanation of the choice that
    matched when the list has explanations, and the list's own unknown finding. A list that failed has no value and
    ``cel.eval.unknown``; a dispatch ``"unknown"`` keeps its value and carries ``cel.dispatch.unknown``. A
    ``list(string)`` value is a tuple."""

    value: bool | str | tuple[str, ...] | None
    explanation: str | None
    unknown: Finding | None


def load_rule_list(
    host: CelHost,
    source: RuleListSource,
    *,
    opener: Opener | None = None,
    compiler: Compiler | None = None,
) -> RuleLoadReport:
    """``load_rule_lists`` of the one ``source``."""
    return load_rule_lists(host, [source], opener=opener, compiler=compiler)


def load_rule_lists(
    host: CelHost,
    sources: Sequence[RuleListSource],
    *,
    opener: Opener | None = None,
    compiler: Compiler | None = None,
) -> RuleLoadReport:
    """Load each of ``sources`` in order, and report. Raises ``ValueError`` for a provider's list that names no
    provider."""
    run = _Run(host, opener, compiler)
    for source in sources:
        if not run.load(source):
            break
    return run.report()


class _Run:
    """One load: what each list read, compiled and gave so far."""

    def __init__(self, host: CelHost, opener: Opener | None, compiler: Compiler | None) -> None:
        self._host = host
        self._opener = opener
        self._compiler = compiler
        self._scopes: set[str] = set()
        self._lists: list[LoadedBundle] = []
        self._compiles: list[RuleListCompile] = []
        self._findings: list[Finding] = []
        self._read: list[BundleFile] = []
        self._written: list[BundleFile] = []
        self._providers: list[str] = []

    def report(self) -> RuleLoadReport:
        return RuleLoadReport(
            tuple(self._lists),
            tuple(compile_.model_copy(deep=True) for compile_ in self._compiles),
            tuple(finding.model_copy(deep=True) for finding in self._findings),
            tuple(self._read),
            tuple(self._written),
            tuple(self._providers),
        )

    def load(self, source: RuleListSource) -> bool:
        """Load ``source``; False when it was refused, which ends the load."""
        if source.origin is Origin.provider and not source.provider:
            raise ValueError("a provider's list names its provider")
        refusal = self._scope(source)
        if refusal is not None:
            self._findings.append(refusal)
            return False
        try:
            loaded = load_bundle(self._host, source, opener=self._opener, compiler=self._compiler)
        except BundleRefused as refused:
            self._read.extend(refused.read)
            self._compiled(source, refused.compiled)
            self._findings.extend(refused.findings)
            return False
        self._read.extend(loaded.read)
        self._compiled(source, loaded.compiled)
        self._lists.append(loaded)
        if source.provider and source.provider not in self._providers:
            self._providers.append(source.provider)
        return True

    def _compiled(self, source: RuleListSource, compiled: RuleListCompile | None) -> None:
        if compiled is not None:
            self._compiles.append(compiled)
            self._written.append(source.bundle_place)

    def _scope(self, source: RuleListSource) -> Finding | None:
        """Read the scope's manifest and descriptor set, once per load, through the opener. The files read are
        reported even when the read refuses."""
        if source.scope in self._scopes:
            return None
        names: list[str] = []
        try:
            self._host.load(source.scope, opener=self._opener, reads=names)
        except ScopeRefused as refused:
            return refused.findings[0]
        except InputOutsideRoots:
            return _outside(source.scope)
        finally:
            self._read.extend(BundleFile("package", packaged_file(name)) for name in names)
        self._scopes.add(source.scope)
        return None


def _outside(scope: str) -> Finding:
    return Finding.model_validate(
        {
            "code": PATH_OUTSIDE_ROOT,
            "severity": Severity.error,
            "subject": scope,
            "message": PROFILE_OUTSIDE_MESSAGE,
        }
    )


def evaluate_rule_list(
    host: CelHost, loaded: LoadedBundle, activation: Mapping[str, object]
) -> RuleListResult:
    """Evaluate ``loaded`` on ``activation``, typed once, and its explanation on the same typed activation,
    without checking either again (FR-025, FR-029). Raises ``EvalRefused`` for an activation that fails its scope's
    schema, as ``CelHost.prepare`` does (FR-027)."""
    prepared = host.prepare(loaded.output, activation)
    output = host.eval(loaded.output, prepared)
    if output.unknown is not None:
        return RuleListResult(None, None, _at_list(loaded.source, output.unknown))
    text = None
    if loaded.explanation is not None:
        explained = host.eval(loaded.explanation, prepared)
        if explained.unknown is not None:
            return RuleListResult(None, None, _at_list(loaded.source, explained.unknown))
        text = authored_text(str(explained.value))
    return RuleListResult(output.value, text, _dispatch_unknown(loaded, output.value, text))


def _dispatch_unknown(loaded: LoadedBundle, value: object, text: str | None) -> Finding | None:
    """``cel.dispatch.unknown`` for a dispatch that gave ``"unknown"``: its text is the explanation's result when
    there is one (FR-029), else a fixed message."""
    if loaded.source.kind is not RuleListKind.dispatch or value != UNKNOWN_VALUE:
        return None
    message = text or DISPATCH_UNKNOWN_MESSAGE
    return _at_list(loaded.source, eval_finding(DISPATCH_UNKNOWN, loaded.source.scope, message))


def _at_list(source: RuleListSource, finding: Finding) -> Finding:
    """``finding`` at the list's path (FR-049): a project's list by its ``path``, any other by its root and relative
    path as ``host_path``."""
    place = source.list_place
    where = "path" if place.root is None else "host_path"
    return Finding.model_validate(finding.model_dump(mode="json", exclude_none=True) | {where: place.name})


_NAMED = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}
_ESCAPED_CATEGORIES = frozenset({"Cc", "Zl", "Zp"})


def authored_text(text: str) -> str:
    """``text``, an explanation's result, with each control character escaped (``\\n``, ``\\x1b``, ``\\u2028``) and
    cut so the result is at most ``MAX_AUTHORED_TEXT_BYTES`` bytes of UTF-8, whole characters and escapes only
    (FR-049)."""
    kept: list[str] = []
    size = 0
    for character in text:
        piece = _escaped(character)
        size += len(piece.encode("utf-8"))
        if size > MAX_AUTHORED_TEXT_BYTES:
            break
        kept.append(piece)
    return "".join(kept)


def _escaped(character: str) -> str:
    if unicodedata.category(character) not in _ESCAPED_CATEGORIES:
        return character
    named = _NAMED.get(character)
    if named is not None:
        return named
    code = ord(character)
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"
