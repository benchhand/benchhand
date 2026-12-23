# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CEL host adapter on cel-expr-python (spec 002, FR-022 to FR-026; ADR-0020, "Engine roles"; research R9).

``CelHost`` loads a scope's environment from its packaged, verified profile (``profile.read_scope_profile``),
checks a standalone expression against it, and turns a checked program of that scope and profile into an evaluable
program without checking it again. cel-expr-python is the only engine it runs. It builds the environment from the manifest alone: a
descriptor pool from the verified descriptor-set bytes, and an env config written in memory, never the
generated env YAML.

``check`` takes a slot of the flow and looks up the scope that types it in the mapping the caller gives. It
returns every issue the checker reports, each at its 1-based line and column in code points, and the checked
output type in CEL's notation. An expression whose output type isn't its slot's gives ``cel.check.output_type``.
A read of an optional or nullable field that no ``has()`` guards gives ``cel.presence.unguarded``, and a ``has()``
of a required scalar gives ``cel.presence.has_on_required``, and a field read on a value that is neither a message
of the scope nor a map gives ``cel.presence.dynamic_receiver``; each gives no program (FR-031).
``check`` writes nothing and builds no bundle (FR-026).

``load`` reads the scope's packaged declaration (``profile.read_scope_declaration``) with its manifest and
descriptor set, each once and through the caller's opener when it gives one, and binds it to the loaded scope; a
later load reads it again (FR-046, FR-050). ``prepare`` validates an activation against that declaration with
``activation.typed_activation`` (FR-027, FR-051), and ``eval`` runs a ``Program`` of ``program`` on it, so the
output and the explanation of a rule list share one typed activation (FR-029). A failed evaluation,
an exhausted iteration budget and an output of another type than the slot's each give ``cel.eval.unknown`` with a
fixed message and no output (FR-028). An explanation's program (FR-029) runs the same way and must give a ``string``.

``identity`` names what a loaded scope's environment is: the engine, the version its verified manifest pins the
engine at, and the profile digest (FR-022).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import InitVar, dataclass, field, replace
from enum import Enum
from importlib.resources import files
from importlib.resources.abc import Traversable
from io import BufferedIOBase
from pathlib import Path
from types import MappingProxyType
from typing import IO, cast

from benchhand_contracts.models.cel.bundle_schema import BundleChecker
from benchhand_contracts.models.cel.profile_schema import Checker, CheckerEngine, PrimitiveType
from benchhand_contracts.models.cel.scope_schema import ScopeDeclaration, ScopeSlot
from cel_expr_python import cel
from google.protobuf import any_pb2, descriptor_pb2, descriptor_pool
from google.protobuf.descriptor import Descriptor
from google.protobuf.message import DecodeError

from benchhand_core.cel.activation import EvalRefused, typed_activation
from benchhand_core.cel.declaration import declaration_refusals
from benchhand_core.cel.findings import (
    ACTIVATION_INVALID,
    CHECK_FAILED,
    CHECK_OUTPUT_TYPE,
    EVAL_UNKNOWN,
    LATER_ISSUE_MESSAGE,
    LIMIT_EXCEEDED,
    NESTING_MESSAGE,
    PRESENCE_DYNAMIC_RECEIVER,
    PRESENCE_HAS_ON_REQUIRED,
    PRESENCE_UNGUARDED,
    PROFILE_INVALID,
    UNKNOWN_TYPE,
    UNRECOGNISED_MESSAGE,
    eval_finding,
    issue_message,
    profile_finding,
)
from benchhand_core.cel.presence import UnreadableExpression, presence_refusals
from benchhand_core.cel.profile import (
    MAX_ARTIFACT_BYTES,
    PROFILE_SUFFIX,
    EnvironmentProfile,
    FileOpener,
    ScopeProfile,
    ScopeRefused,
    read_scope_declaration,
    read_scope_profile,
)
from benchhand_core.record.finding import Finding

PathOpener = Callable[[Path], BufferedIOBase]
"""Opens a file for reading, as spec 011's ``ToolReport.open_input`` does (FR-046)."""

PACKAGED_PROFILES: Traversable = files("benchhand_contracts").joinpath("cel")
"""The folder of the generated profiles and declarations in the installed ``benchhand-contracts`` distribution."""
_profiles_root: Traversable = PACKAGED_PROFILES
"""The folder a ``CelHost`` reads when it is built: ``PACKAGED_PROFILES``. No public argument selects another, so
a caller can't hand the host a declaration of its own; only tests rebind this name, to a copy they alter. Like the
``_MINT`` token, it is an in-process API guard, not a security boundary (spec 003, FR-063)."""

SLOT_OUTPUT_TYPES: Mapping[ScopeSlot, str] = MappingProxyType(
    {
        ScopeSlot.gate_requirement: "bool",
        ScopeSlot.edge_guard: "bool",
        ScopeSlot.void_scope: "bool",
        ScopeSlot.stage_check: "bool",
        ScopeSlot.approval_scope_selector: "bool",
        ScopeSlot.design_parameters: "bool",
        ScopeSlot.flow_condition: "bool",
        ScopeSlot.checks_by_iteration: "list(string)",
        ScopeSlot.rigor: "list(string)",
        ScopeSlot.dispatch: "string",
        ScopeSlot.fidelity: "string",
    }
)
"""Each slot's output type (``Cel.Scope.ScopeSlot``): ``bool`` for a standalone slot, and a rule-list kind's
``output_type`` of ``Cel.Bundle.CompiledRuleList``."""

CHECKED_EXPR_TYPE_URL = "type.googleapis.com/cel.expr.CheckedExpr"


@dataclass(frozen=True)
class CheckIssue:
    """One issue in a checked expression, at a 1-based line and column of its text, counted in code points.
    ``message`` names identifiers and types only (FR-049)."""

    code: str
    line: int
    column: int
    message: str


_MINT = object()
"""The token only this module holds, so that a ``CheckedProgram`` comes only from ``CelHost.check`` or
``_verified_bundle_program``, and a ``Program`` only from ``CelHost.program``."""


class ProgramRole(Enum):
    """What a checked expression computes: a slot's output, or the explanation of a rule list's matching choice
    (FR-029). ``CelHost.check`` makes only outputs; the bundle verifier names the role of each payload."""

    output = "output"
    explanation = "explanation"


@dataclass(frozen=True)
class Program:
    """A checked expression of one scope and profile, ready to evaluate without checking it again (FR-025).
    Only ``CelHost.program`` makes one, binding the slot its host types the scope by and the role of its checked
    program, and ``CelHost.eval`` runs it only in that scope at that profile digest, for that slot.
    ``dataclasses.replace`` can't make one either, so its expression stays the one deserialized for its scope.

    The guard is an in-process API guard, not a security boundary: pickle or ``object.__new__`` can make one
    without the constructor, which is outside the single-user threat model (spec 003, FR-063)."""

    scope: str
    profile_digest: str
    slot: ScopeSlot
    output_type: str
    """The checked output type in CEL's notation, such as ``bool`` or ``list(string)``."""
    expression: cel.Expression = field(repr=False, compare=False)
    _role: ProgramRole = field(repr=False)
    _mint: InitVar[object] = None

    def __post_init__(self, _mint: object) -> None:
        if _mint is not _MINT:
            raise TypeError("a Program comes only from CelHost.program")


@dataclass(frozen=True, eq=False)
class CheckedProgram:
    """A checked expression's ``cel.expr.CheckedExpr`` bytes, bound to the scope and the profile digest it was
    checked against, and to its role. ``CelHost.check`` makes one, always an output; so does the bundle
    verifier, through ``_verified_bundle_program``. ``CelHost.program`` runs it only in that scope at that
    profile digest.

    The guard is an in-process API guard, not a security boundary: pickle or ``object.__new__`` can make one
    without the constructor, which is outside the single-user threat model (spec 003, FR-063)."""

    scope: str
    profile_digest: str
    _payload: bytes = field(repr=False)
    _role: ProgramRole = field(repr=False)
    _mint: InitVar[object] = None

    def __post_init__(self, _mint: object) -> None:
        if _mint is not _MINT:
            raise TypeError("a CheckedProgram comes only from CelHost.check or a verified bundle")


# ``cel.bundle`` calls this once it has judged a bundle valid, its recorded profile digest included (FR-024,
# FR-045), with the role of the payload: the bundle's output or its explanation.
def _verified_bundle_program(
    scope: str, profile_digest: str, payload: bytes, *, role: ProgramRole
) -> CheckedProgram:
    """The ``CheckedProgram`` of a bundle payload of ``scope`` whose bundle records ``profile_digest``."""
    return CheckedProgram(scope, profile_digest, bytes(payload), role, _MINT)


def checked_payload(checked: CheckedProgram) -> bytes:
    """The serialized ``google.protobuf.Any`` of ``checked``'s ``cel.expr.CheckedExpr``, for a lint over its tree,
    such as the dimension check of a design-parameter rule (FR-044). Reading it makes no program."""
    return bytes(checked._payload)


@dataclass(frozen=True)
class CheckResult:
    """What checking one standalone expression gives: every issue, the checked output type (None when the
    expression doesn't type), and the checked program when there is no issue."""

    issues: tuple[CheckIssue, ...]
    output_type: str | None
    program: CheckedProgram | None


@dataclass(frozen=True, eq=False)
class LoadedScope:
    """A scope's environment, built from its verified profile: the descriptor pool, the cel-expr-python
    environment and the profile digest, with the packaged declaration that load read, or the refusal of it, which
    ``eval`` raises. The manifest is copied out on each read."""

    name: str
    profile_digest: str
    pool: descriptor_pool.DescriptorPool = field(repr=False)
    env: cel.Env = field(repr=False)
    _manifest: EnvironmentProfile = field(repr=False)
    _profile: ScopeProfile = field(repr=False)
    _declaration: ScopeDeclaration | ScopeRefused = field(repr=False)
    _files: tuple[str, ...] = field(repr=False)

    @property
    def manifest(self) -> EnvironmentProfile:
        return self._manifest.model_copy(deep=True)

    @property
    def profile(self) -> ScopeProfile:
        """The verified profile this environment was built from, with the bytes of its files as they were read."""
        return replace(self._profile, manifest=self._profile.manifest.model_copy(deep=True))

    @property
    def files(self) -> tuple[str, ...]:
        """The packaged files this load read, by name: the manifest, its descriptor set and the declaration."""
        return self._files


HOST_ENGINE = CheckerEngine.cel_expr_python
"""The engine ``CelHost`` runs every expression on, and the only one (FR-022)."""
COMPILE_TOOL = CheckerEngine.benchhand_celcheck
"""The compile tool, the only checker a bundle records (FR-012)."""


@dataclass(frozen=True)
class ScopeIdentity:
    """What identifies a loaded scope's environment (FR-022), from its verified manifest only: the scope, the
    engine that runs it, the version the manifest's checkers of record pin that engine at, the profile digest, and
    the compile tool's checker of record. A bundle's identity (FR-012) is the profile digest, its ``checker`` and
    each payload's sha256; the first two are what a bundle is compared against here, so ``checker`` has the
    ``Cel.Bundle.BundleChecker`` type. It is copied out on each read."""

    scope: str
    engine: CheckerEngine
    version: str
    profile_digest: str
    _checker: BundleChecker = field(repr=False)

    @property
    def checker(self) -> BundleChecker:
        return self._checker.model_copy(deep=True)


def _no_pin(engine: CheckerEngine) -> str:
    return f"the manifest pins no single {engine.value} checker among its checkers of record"


def _pinned_checker(loaded: LoadedScope, engine: CheckerEngine) -> Checker:
    """The one checker of record of ``engine`` in ``loaded``'s verified manifest. Raises ``ScopeRefused`` when the
    manifest holds none or more than one; the message names the file and quotes no version."""
    pinned = [checker for checker in loaded._manifest.checkers_of_record if checker.engine is engine]
    if len(pinned) != 1:
        file = loaded.name + PROFILE_SUFFIX
        raise ScopeRefused([profile_finding(PROFILE_INVALID, loaded.name, file, _no_pin(engine))])
    return pinned[0].model_copy(deep=True)


class ProgramRefused(ValueError):
    """A checked program that can't run here: it was checked against another scope or profile, or its bytes
    aren't a ``google.protobuf.Any`` holding a ``cel.expr.CheckedExpr`` this scope's environment
    deserializes."""


class PayloadRefused(ProgramRefused):
    """A checked program whose bytes aren't a ``google.protobuf.Any`` holding a ``cel.expr.CheckedExpr`` that this
    scope's environment deserializes: a bundle holding one is malformed (FR-045)."""


PROGRAM_ELSEWHERE = "the program was checked against another scope or profile, so it can't run in this one"
NO_SLOT = "the host types no single slot by this scope, so no program of it can run here"
SLOT_MISMATCH = "the scope's declaration gives another slot than the host types the scope by"
ACTIVATION_ELSEWHERE = "the activation was prepared for another program's scope, profile, slot or load"
EXPLANATION_TYPE = "string"
"""The type of an explanation's program, whatever its list's slot (FR-029)."""


@dataclass(frozen=True, eq=False)
class PreparedActivation:
    """An activation that ``CelHost.prepare`` validated and typed once for the scope, profile, slot and load of a
    program (FR-027). ``CelHost.eval`` runs any program of that scope, slot and load on it, so a rule list's output
    and explanation read the same typed values (FR-029). Like ``Program``, it is an in-process API guard."""

    scope: str
    profile_digest: str
    slot: ScopeSlot
    _loaded: LoadedScope = field(repr=False)
    _data: Mapping[str, object] = field(repr=False)
    _mint: InitVar[object] = None

    def __post_init__(self, _mint: object) -> None:
        if _mint is not _MINT:
            raise TypeError("a PreparedActivation comes only from CelHost.prepare")


@dataclass(frozen=True)
class Evaluation:
    """What evaluating one program gives: its output, or, when the evaluation failed, ``cel.eval.unknown`` and
    no output. A failed evaluation's coverage is UNKNOWN: it is never a pass and never a no-match (FR-028,
    FR-030). A ``list(string)`` output is a tuple."""

    value: bool | str | tuple[str, ...] | None
    unknown: Finding | None


ITERATION_BUDGET_MESSAGE = "the evaluation ran past the engine's iteration budget"
OUTPUT_TYPE_MESSAGE = "the output isn't the slot's type"
EXPLANATION_TYPE_MESSAGE = "the explanation isn't a string"
EVAL_FAILED_MESSAGE = "the evaluation failed"
_ITERATION_BUDGET_PREFIX = "INTERNAL: Iteration budget exceeded"
_ERROR_MESSAGES: tuple[tuple[str, str], ...] = (
    ("INVALID_ARGUMENT: divide by zero", "the evaluation divided by zero"),
    ("INVALID_ARGUMENT: modulus by zero", "the evaluation divided by zero"),
    ("NOT_FOUND: Key not found in map", "the evaluation read a map key that the map doesn't hold"),
    ("UNKNOWN: Index error", "the evaluation read a list index past the list's end"),
    ("UNKNOWN: No matching overloads found", "no overload of an operator takes the values it got"),
    ("OUT_OF_RANGE: ", "the evaluation went past a number's range"),
)
"""The fixed message of each kind of engine error, by the start of its text. The rest of the engine's text may
quote a value, so it never reaches a finding (FR-049)."""


class CelHost:
    """The host's CEL adapter: ``load``, ``check``, ``program``, ``eval`` and ``identity``.

    ``scopes`` names the scope that types each slot ``check`` serves. ``eval`` validates each activation by the
    scope's packaged ``Cel.Scope.ScopeDeclaration``, read beside its profile. The host reads both from the
    installed distribution's ``benchhand_contracts/cel/``, and no argument selects another folder."""

    def __init__(
        self,
        scopes: Mapping[ScopeSlot, str],
        *,
        max_artifact_bytes: int = MAX_ARTIFACT_BYTES,
    ) -> None:
        self._scopes = dict(scopes)
        self._profiles = _profiles_root
        self._max_artifact_bytes = max_artifact_bytes
        self._loaded: dict[str, LoadedScope] = {}
        self._verified: dict[str, tuple[LoadedScope, ScopeDeclaration]] = {}

    def load(
        self,
        scope: str,
        *,
        opener: PathOpener | None = None,
        reads: list[str] | None = None,
    ) -> LoadedScope:
        """The environment of ``scope``, built once. Raises ``ScopeRefused`` before any environment is built
        when the profile fails a check of ``read_scope_profile``, and when a variable's type isn't in the
        descriptor set. The scope's packaged declaration is read after the profile and bound to the environment;
        a declaration that ``read_scope_declaration`` refuses is refused by ``eval``, not here.

        With an ``opener`` (spec 011's ``ToolReport.open_input``, FR-046) the manifest, descriptor set and
        declaration are read again through it, each once, and the environment built from those bytes replaces the
        one held, so the bytes a tool call stamps are the bytes it evaluates. Whatever the ``opener`` raises passes
        through. ``reads`` gets the name of each packaged file read, a refused load's included, or the files of
        the environment already held."""
        held = self._loaded.get(scope) if opener is None else None
        if held is not None:
            if reads is not None:
                reads.extend(held.files)
            return held
        names: list[str] = []
        open_file = self._file_opener(opener, names)
        try:
            profile = read_scope_profile(
                self._profiles, scope, max_artifact_bytes=self._max_artifact_bytes, open_file=open_file
            )
            declaration = self._declaration(scope, open_file)
        finally:
            if reads is not None:
                reads.extend(names)
        loaded = _environment(scope, profile, declaration, tuple(names))
        self._loaded[scope] = loaded
        return loaded

    def _declaration(self, scope: str, open_file: FileOpener) -> ScopeDeclaration | ScopeRefused:
        try:
            return read_scope_declaration(
                self._profiles, scope, max_artifact_bytes=self._max_artifact_bytes, open_file=open_file
            )
        except ScopeRefused as refused:
            return refused

    def _file_opener(self, opener: PathOpener | None, reads: list[str]) -> FileOpener:
        def open_file(name: str) -> IO[bytes]:
            stream = (
                self._profiles.joinpath(name).open("rb")
                if opener is None
                else cast("IO[bytes]", opener(Path(str(self._profiles)) / name))
            )
            reads.append(name)
            return stream

        return open_file

    def identity(self, scope: str) -> ScopeIdentity:
        """The identity of ``scope``'s environment, read from its verified manifest only: the host's engine and
        the version the manifest's checkers of record pin it at, the profile digest, and the compile tool's checker
        of record, its version and cel-go version included. No installed engine or tool is asked its version.
        Raises ``ScopeRefused`` as ``load`` does, and when the manifest's checkers of record hold the host's engine
        or the compile tool other than exactly once."""
        loaded = self.load(scope)
        host_engine = _pinned_checker(loaded, HOST_ENGINE)
        tool = _pinned_checker(loaded, COMPILE_TOOL)
        checker = BundleChecker.model_validate(tool.model_dump(mode="json", exclude_none=True))
        return ScopeIdentity(scope, HOST_ENGINE, host_engine.version, loaded.profile_digest, checker)

    def check(self, scope: ScopeSlot, expression: str) -> CheckResult:
        """Check ``expression`` once against the scope that types the slot ``scope``. Raises ``LookupError``
        for a slot the host has no scope for, and ``ScopeRefused`` as ``load`` does."""
        name = self._scopes.get(scope)
        if name is None:
            raise LookupError(f"no scope types the {scope.value} slot")
        loaded = self.load(name)
        try:
            expression_checked = loaded.env.compile(expression)
        except RuntimeError as refused:
            return CheckResult(engine_issues(str(refused), expression), None, None)
        output_type = cel_type_name(expression_checked.return_type().name())
        expected = SLOT_OUTPUT_TYPES[scope]
        if output_type != expected:
            message = f"this {scope.value} expression gives {output_type}, not {expected}"
            return CheckResult((CheckIssue(CHECK_OUTPUT_TYPE, 1, 1, message),), output_type, None)
        payload = expression_checked.serialize()
        unguarded = presence_issues(payload, expression, loaded.pool)
        if unguarded:
            return CheckResult(unguarded, output_type, None)
        checked = CheckedProgram(name, loaded.profile_digest, payload, ProgramRole.output, _MINT)
        return CheckResult((), output_type, checked)

    def program(self, scope: str, checked: CheckedProgram) -> Program:
        """The program of ``checked`` in ``scope``, deserialized without checking it again (FR-025), bound to
        the one slot this host types ``scope`` by and to ``checked``'s role. Raises ``ProgramRefused`` when
        ``checked`` was checked against another scope, or against a profile digest other than the loaded
        scope's, when no slot or more than one maps to ``scope``, and when its bytes aren't a checked
        expression; ``ScopeRefused`` as ``load`` does."""
        loaded = self.load(scope)
        if checked.scope != scope or checked.profile_digest != loaded.profile_digest:
            raise ProgramRefused(PROGRAM_ELSEWHERE)
        slots = [slot for slot, name in self._scopes.items() if name == scope]
        if len(slots) != 1:
            raise ProgramRefused(NO_SLOT)
        expression = _deserialize(loaded, checked._payload)
        output_type = cel_type_name(expression.return_type().name())
        return Program(scope, loaded.profile_digest, slots[0], output_type, expression, checked._role, _MINT)

    def prepare(self, program: Program, activation: Mapping[str, object]) -> PreparedActivation:
        """``activation`` validated and typed once for ``program``'s scope, slot and the loaded scope's
        declaration, for ``eval`` to run any program of that scope and slot on (FR-027, FR-029). The mapping is
        read here only, so a later change to it changes no evaluation of the result. Raises as ``eval`` does
        before the program runs."""
        loaded = self._program_scope(program)
        messages = _variable_messages(loaded)
        declaration = self._verified_declaration(loaded, messages, program.slot)
        data = typed_activation(loaded.name, loaded._manifest, messages, declaration, activation)
        return PreparedActivation(
            program.scope, program.profile_digest, program.slot, loaded, MappingProxyType(data), _MINT
        )

    def eval(self, program: Program, activation: Mapping[str, object] | PreparedActivation) -> Evaluation:
        """Evaluate ``program``, a ``program`` result, on ``activation`` without checking it again (FR-025):
        a mapping, which ``prepare`` validates first, or a ``prepare`` result for the same scope, profile digest,
        slot and load.

        Raises ``EvalRefused`` before the program runs when the scope's packaged declaration fails
        ``declaration_refusals`` or gives another slot, and when the activation fails ``typed_activation`` (FR-027,
        FR-051); ``ProgramRefused`` when ``program`` was made against another profile digest than the loaded
        scope's, for a slot this host doesn't type its scope by, and for a prepared activation of another program;
        and ``ScopeRefused`` as ``load`` does, and when the load's packaged declaration failed
        ``read_scope_declaration``. The slot is the program's, and the declaration must give the same one. An
        explanation's program runs as the output's does and gives its text: its checked type and its result must
        be ``string`` whatever the slot (FR-029). A program whose checked output type isn't its slot's (an
        explanation's: ``string``), an evaluation that fails or raises, an exhausted iteration budget included,
        and an output that isn't that type each give ``cel.eval.unknown`` and no output."""
        if not isinstance(activation, PreparedActivation):
            return _evaluated(program, dict(self.prepare(program, activation)._data))
        loaded = self._program_scope(program)
        if activation._loaded is not loaded or (
            activation.scope,
            activation.profile_digest,
            activation.slot,
        ) != (
            program.scope,
            program.profile_digest,
            program.slot,
        ):
            raise ProgramRefused(ACTIVATION_ELSEWHERE)
        return _evaluated(program, dict(activation._data))

    def _program_scope(self, program: Program) -> LoadedScope:
        """The loaded scope ``program`` runs in, once its profile digest and slot are this host's."""
        if not isinstance(program, Program):
            raise TypeError("eval takes a Program from CelHost.program")
        loaded = self.load(program.scope)
        if program.profile_digest != loaded.profile_digest or self._scopes.get(program.slot) != program.scope:
            raise ProgramRefused(PROGRAM_ELSEWHERE)
        return loaded

    def constant(self, scope: ScopeSlot, checked: CheckedProgram) -> Evaluation:
        """The value of ``checked``, a ``check`` result for the slot ``scope``, when it is a constant: an
        expression that reads no variable of its scope. It needs no activation, so a scope with required inputs
        is no obstacle. It is evaluated with no variable bound, so an expression that reads one fails, and the
        failure is ``cel.eval.unknown`` and no value, never a value. The caller treats that as no constant (fail
        closed). Raises ``LookupError`` for a slot the host has no scope for, and ``ProgramRefused`` and
        ``ScopeRefused`` as ``program`` does."""
        name = self._scopes.get(scope)
        if name is None:
            raise LookupError(f"no scope types the {scope.value} slot")
        program = self.program(name, checked)
        if program.slot is not scope:
            raise ProgramRefused(PROGRAM_ELSEWHERE)
        return _evaluated(program, {})

    def _verified_declaration(
        self, loaded: LoadedScope, messages: dict[str, Descriptor], slot: ScopeSlot
    ) -> ScopeDeclaration:
        """The packaged declaration that ``loaded``'s load read, once it has passed ``declaration_refusals`` and
        gives ``slot``, the one slot this host types the scope by. Raises ``EvalRefused`` otherwise, and
        ``ScopeRefused`` when ``read_scope_declaration`` refused the file. The check is kept for that load only."""
        verified = self._verified.get(loaded.name)
        if verified is not None and verified[0] is loaded and verified[1].slot == slot:
            return verified[1]
        declaration = loaded._declaration
        if isinstance(declaration, ScopeRefused):
            raise ScopeRefused(declaration.findings)
        if declaration.slot != slot:
            raise EvalRefused([eval_finding(ACTIVATION_INVALID, loaded.name, SLOT_MISMATCH)])
        refusals = declaration_refusals(loaded._manifest, messages, declaration)
        if refusals:
            raise EvalRefused(refusals)
        self._verified[loaded.name] = (loaded, declaration)
        return declaration


PRESENCE_MESSAGE = "a read of an optional field that no has() guard protects"
HAS_ON_REQUIRED_MESSAGE = "a has() of a required field, which says nothing about presence"
DYNAMIC_RECEIVER_MESSAGE = (
    "a field read on a value that isn't a message of the scope or a map, so its presence is unknown"
)
UNREADABLE_CHECKED_MESSAGE = "the presence lint can't read the checked expression"
_PRESENCE_MESSAGES = {
    PRESENCE_UNGUARDED: PRESENCE_MESSAGE,
    PRESENCE_HAS_ON_REQUIRED: HAS_ON_REQUIRED_MESSAGE,
    PRESENCE_DYNAMIC_RECEIVER: DYNAMIC_RECEIVER_MESSAGE,
}


def presence_issues(
    payload: bytes, expression: str, pool: descriptor_pool.DescriptorPool
) -> tuple[CheckIssue, ...]:
    """The presence lint's refusals of ``expression``, checked into ``payload`` against the scope's descriptor
    ``pool`` (FR-031): one ``cel.presence.unguarded`` or ``cel.presence.has_on_required`` at the start of each
    refused read, at its 1-based line and column in code points. Bytes the lint can't read give one
    ``cel.check.failed`` (fail closed)."""
    try:
        refusals = presence_refusals(payload, pool)
    except UnreadableExpression:
        return (CheckIssue(CHECK_FAILED, 1, 1, UNREADABLE_CHECKED_MESSAGE),)
    issues = []
    for refusal in refusals:
        line_start = expression.rfind("\n", 0, refusal.offset) + 1
        line = expression.count("\n", 0, refusal.offset) + 1
        issues.append(
            CheckIssue(refusal.code, line, refusal.offset - line_start + 1, _PRESENCE_MESSAGES[refusal.code])
        )
    return tuple(issues)


def _deserialize(loaded: LoadedScope, payload: bytes) -> cel.Expression:
    try:
        wrapped = any_pb2.Any.FromString(payload)
    except DecodeError:
        raise PayloadRefused("the payload isn't a google.protobuf.Any") from None
    if wrapped.type_url != CHECKED_EXPR_TYPE_URL:
        raise PayloadRefused("the payload doesn't hold a cel.expr.CheckedExpr")
    try:
        return loaded.env.deserialize(payload)
    except RuntimeError:
        raise PayloadRefused("the payload doesn't deserialize in this scope's environment") from None


# --- evaluation ---------------------------------------------------------------------------------------------


def _variable_messages(loaded: LoadedScope) -> dict[str, Descriptor]:
    return {
        variable.name: loaded.pool.FindMessageTypeByName(variable.type)
        for variable in loaded._manifest.variables
        if not isinstance(variable.type, PrimitiveType)
    }


def _evaluated(program: Program, data: dict[str, object]) -> Evaluation:
    explanation = program._role is ProgramRole.explanation
    output_type = EXPLANATION_TYPE if explanation else SLOT_OUTPUT_TYPES[program.slot]
    type_message = EXPLANATION_TYPE_MESSAGE if explanation else OUTPUT_TYPE_MESSAGE
    if program.output_type != output_type:
        return _unknown(program.scope, type_message)
    try:
        result = program.expression.eval(data=data)
        failed = result.type().name() == "ERROR"
        value = result.plain_value()
        error_text = str(value) if failed else ""
    except Exception as raised:  # the engine's call and its result only; the activation was validated before
        return _unknown(program.scope, _raised_message(raised))
    if failed:
        return _unknown(program.scope, _error_message(error_text))
    output = _slot_value(value, output_type)
    if output is None:
        return _unknown(program.scope, type_message)
    return Evaluation(output, None)


def _unknown(scope: str, message: str) -> Evaluation:
    return Evaluation(None, eval_finding(EVAL_UNKNOWN, scope, message))


def _raised_message(failed: Exception) -> str:
    """The fixed message of an exception the engine raised while evaluating. Only an exhausted iteration budget
    has its own; every other one is ``EVAL_FAILED_MESSAGE``."""
    if isinstance(failed, RuntimeError) and str(failed).startswith(_ITERATION_BUDGET_PREFIX):
        return ITERATION_BUDGET_MESSAGE
    return EVAL_FAILED_MESSAGE


def _error_message(engine_text: str) -> str:
    for prefix, message in _ERROR_MESSAGES:
        if engine_text.startswith(prefix):
            return message
    return EVAL_FAILED_MESSAGE


def _slot_value(value: object, output_type: str) -> bool | str | tuple[str, ...] | None:
    """``value`` as an output of ``output_type``, or None when it isn't one. Nothing is coerced."""
    if output_type == "bool":
        return value if isinstance(value, bool) else None
    if output_type == "string":
        return value if isinstance(value, str) else None
    if (
        output_type == "list(string)"
        and isinstance(value, list)
        and all(isinstance(item, str) for item in value)
    ):
        return tuple(value)
    return None


# --- the environment ----------------------------------------------------------------------------------------


def _environment(
    scope: str, profile: ScopeProfile, declaration: ScopeDeclaration | ScopeRefused, files: tuple[str, ...]
) -> LoadedScope:
    manifest = profile.manifest
    pool = descriptor_pool.DescriptorPool()
    try:
        for file in descriptor_pb2.FileDescriptorSet.FromString(profile.descriptor_set).file:
            pool.Add(file)
    except (DecodeError, TypeError, ValueError, KeyError):
        file, message = manifest.descriptor_set.file, "the descriptor set doesn't load"
        raise ScopeRefused([profile_finding(PROFILE_INVALID, scope, file, message)]) from None
    unknown = _unknown_types(scope, manifest, pool)
    if unknown:
        raise ScopeRefused(unknown)
    try:
        env = cel.NewEnv(descriptor_pool=pool, config=cel.NewEnvConfigFromYaml(env_config(manifest)))
    except RuntimeError:
        message = "cel-expr-python can't build the environment"
        raise ScopeRefused(
            [profile_finding(PROFILE_INVALID, scope, scope + PROFILE_SUFFIX, message)]
        ) from None
    return LoadedScope(
        scope, profile.profile_digest, pool, env, manifest.model_copy(deep=True), profile, declaration, files
    )


def _unknown_types(
    scope: str, manifest: EnvironmentProfile, pool: descriptor_pool.DescriptorPool
) -> list[Finding]:
    found = []
    for variable in manifest.variables:
        if isinstance(variable.type, PrimitiveType):
            continue
        try:
            pool.FindMessageTypeByName(variable.type)
        except KeyError:
            message = (
                f"the descriptor set has no message {variable.type}, the type of variable {variable.name}"
            )
            found.append(profile_finding(UNKNOWN_TYPE, scope, manifest.descriptor_set.file, message))
    return found


def env_config(manifest: EnvironmentProfile) -> str:
    """The cel-expr-python env config of ``manifest``: its name, container, extensions at their versions and
    variables. Every value is a JSON string, which YAML reads as a double-quoted string. The options have no
    entry: ``profile.OPTION_INVENTORY`` admits only the values the engine has without one."""
    lines = [f"name: {_quoted(manifest.name)}"]
    if manifest.container:
        lines.append(f"container: {_quoted(manifest.container)}")
    if manifest.extensions:
        lines.append("extensions:")
        for extension in manifest.extensions:
            lines += [
                f"  - name: {_quoted(extension.name.value)}",
                f"    version: {_quoted(str(extension.version))}",
            ]
    if manifest.variables:
        lines.append("variables:")
        for variable in manifest.variables:
            type_name = variable.type.value if isinstance(variable.type, PrimitiveType) else variable.type
            lines += [f"  - name: {_quoted(variable.name)}", f"    type_name: {_quoted(type_name)}"]
    return "\n".join(lines) + "\n"


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


# --- the checker's issues -----------------------------------------------------------------------------------

_STATUS_PREFIX = re.compile(r"[A-Z_]+: ")
_STATUS_SUFFIX = re.compile(r" \[[A-Z_]+\]\Z")
_HEADER = re.compile(r"ERROR: <input>:(\d+):(\d+): (.*)")
_NESTING = "Expression recursion limit exceeded."
_EXCERPT = " | "


def engine_issues(error: str, expression: str) -> tuple[CheckIssue, ...]:
    """The issues of the checker's refusal ``error`` of ``expression``, each ``cel.check.failed``, except nesting
    past the parser's limit, which is the expression-depth bound's ``cel.limit.exceeded`` (FR-048).

    The checker writes each issue as a header, ``ERROR: <input>:<line>:<column>: <message>``, then the
    excerpt ``" | "`` and the source line (a tab shown as a space), then a caret line: one ``.`` per ASCII
    code point and one ``．`` per other code point before the column, and ``^``. It writes no excerpt for an
    empty source line. The first header opens the text, so it is always the checker's, and its message is
    rebuilt by ``issue_message``. A later header is kept only when its line and column fall inside
    ``expression`` and its excerpt and caret are those of that spot, and one that can't be verified is skipped.
    A message that spans lines could carry a header-shaped line of the expression's own text, and the source
    proves only the location, so a kept later issue has its location and the fixed ``LATER_ISSUE_MESSAGE``,
    never text of the checker's. The excerpts are compared, never quoted."""
    body = _STATUS_SUFFIX.sub("", _STATUS_PREFIX.sub("", error, count=1))
    if body.startswith(_NESTING):
        return (CheckIssue(LIMIT_EXCEEDED, 1, 1, NESTING_MESSAGE),)
    lines = body.split("\n")
    first = _HEADER.fullmatch(lines[0])
    if first is None:
        return (CheckIssue(CHECK_FAILED, 1, 1, UNRECOGNISED_MESSAGE),)
    source = expression.split("\n")
    issues = [_header_issue(first)]
    index = max(1, _verified_block(lines, 0, first, source))
    while index < len(lines):
        header = _HEADER.fullmatch(lines[index])
        width = 0 if header is None else _verified_block(lines, index, header, source)
        if header is not None and width:
            issues.append(CheckIssue(CHECK_FAILED, int(header[1]), int(header[2]), LATER_ISSUE_MESSAGE))
        index += max(1, width)
    return tuple(issues)


def _header_issue(header: re.Match[str]) -> CheckIssue:
    return CheckIssue(CHECK_FAILED, max(1, int(header[1])), max(1, int(header[2])), issue_message(header[3]))


def _verified_block(lines: list[str], index: int, header: re.Match[str], source: list[str]) -> int:
    """The number of lines of the issue whose header is ``lines[index]``, when its location and excerpt are
    those of ``source``; otherwise 0."""
    line, column = int(header[1]), int(header[2])
    if not 1 <= line <= len(source):
        return 0
    text = source[line - 1]
    if not 1 <= column <= len(text) + 1:
        return 0
    if not text:
        return 1
    if index + 2 >= len(lines) or lines[index + 1] != _EXCERPT + text.replace("\t", " "):
        return 0
    caret = "".join("." if character.isascii() else "\uff0e" for character in text[: column - 1])
    return 3 if lines[index + 2] == f"{_EXCERPT}{caret}^" else 0


# --- CEL notation of a checked type -------------------------------------------------------------------------

_ENGINE_PRIMITIVES = MappingProxyType(
    {
        "BOOL": "bool",
        "INT": "int",
        "UINT": "uint",
        "DOUBLE": "double",
        "STRING": "string",
        "BYTES": "bytes",
        "DURATION": "duration",
        "TIMESTAMP": "timestamp",
        "NULL": "null_type",
        "DYN": "dyn",
        "ERROR": "error",
    }
)
_PRIMITIVE = re.compile(r"(?<![\w.])(" + "|".join(_ENGINE_PRIMITIVES) + r")(?![\w.<])")
_PARAMETERIZED = re.compile(r"(?<![\w.])(LIST|MAP|TYPE)<")


def cel_type_name(engine_name: str) -> str:
    """The CEL notation of cel-expr-python's type name ``engine_name``: ``LIST<STRING>`` is ``list(string)``,
    and a message keeps its full name."""
    text = _PRIMITIVE.sub(lambda match: _ENGINE_PRIMITIVES[match[1]], engine_name)
    text = _PARAMETERIZED.sub(lambda match: match[1].lower() + "(", text)
    return text.replace("<", "(").replace(">", ")")


# --- one string literal -------------------------------------------------------------------------------------

_BLANK = re.compile(r"(?:[ \t\n\r\f]+|//[^\n]*)*")
_STRING_LITERAL = re.compile(
    r"""[rR](?:\"\"\"(?:(?!\"\"\").)*\"\"\"|'''(?:(?!''').)*'''|"[^"\n\r]*"|'[^'\n\r]*')"""
    r"""|\"\"\"(?:\\.|(?!\"\"\")[^\\])*\"\"\"|'''(?:\\.|(?!''')[^\\])*'''"""
    r"""|"(?:\\.|[^"\\\n\r])*"|'(?:\\.|[^'\\\n\r])*'""",
    re.DOTALL,
)
_PARSER = cel.NewEnv()


def string_literal(expression: str) -> str | None:
    """The value of ``expression`` when it is one CEL string literal, in any of its spellings (quotes, triple
    quotes, a raw prefix, escapes), optionally in parentheses and among blanks and comments; otherwise None.
    The text must scan as that one token, and cel-expr-python parses it and gives the value."""
    if not _one_string_token(expression):
        return None
    try:
        value = _PARSER.compile(expression, disable_check=True).eval().value()
    except RuntimeError:
        return None
    return value if isinstance(value, str) else None


def _one_string_token(text: str) -> bool:
    position = _skip_blank(text, 0)
    opened = 0
    while text.startswith("(", position):
        opened += 1
        position = _skip_blank(text, position + 1)
    literal = _STRING_LITERAL.match(text, position)
    if literal is None:
        return False
    position = _skip_blank(text, literal.end())
    for _ in range(opened):
        if not text.startswith(")", position):
            return False
        position = _skip_blank(text, position + 1)
    return position == len(text)


def _skip_blank(text: str, position: int) -> int:
    blank = _BLANK.match(text, position)
    return position if blank is None else blank.end()
