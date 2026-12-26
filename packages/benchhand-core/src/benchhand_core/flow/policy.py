# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The policy service: each gate's effective mode, the rigor, and policy changes (spec 001, FR-025 to FR-031,
FR-033, FR-063, FR-074; research R3, R11).

`PolicyService.load` writes nothing (see `_policy_snapshot`): it samples the record transaction state before and
after it reads, and reads once more when it changed (spec 005, FR-081). It takes no lock. It reads design/policy.yaml as it stands through the contained read, up to the fixed text-read cap. The
bytes pass `file_bound` before they are parsed, and a file over the cap or the fixed YAML depth gives its one
`flow.load.limit_exceeded` finding (FR-063); a file under the cap but past the record YAML bound,
`record.yaml_max_bytes`, gives `record.too_large` unparsed. A file that can't be read, for a
permission or an I/O failure, gives `flow.policy.unreadable` with a fixed message and is never read as absent.
The record service then checks the bytes against `record/policy` 2.0.0, which refuses a mode or a default other
than `ask` without its decision (FR-026) and `auto` on a commitment gate (FR-027). The service refuses a policy
that names a gate the flow doesn't declare. One load reports at most `flow.max_issues` findings, then one with the
count of the rest.

Each gate the flow declares gets its mode and the source of that mode:

- `no_policy`: there is no policy file, so the gate asks (FR-025);
- `gate`: the gate's own entry;
- `default`: the policy's default;
- `key_gate`: a commitment gate under `default: auto`, which reads `ask` (FR-027; critique C4);
- `override`: the test-only `mode_override` the caller passes (FR-028, R11). No policy field sets one, and the
  override obeys the key-gate rule: `auto` on a commitment gate is refused.

A mode applies only to a human step that asks (FR-074). A step the flow makes agent-owned (`asks_user: false`)
asks only when the gate has its own policy entry or an override, which needs no citation for `ask`, since it adds
assurance. The default never makes an agent-owned step ask. `GateMode.asks_user` says which it is; the transition
records an agent-owned step's decision with channel `auto`, citing the profile (FR-011).

Under `regulated` the rigor lists apply as well as each gate's own requirements: `check_rigor` is the union of
every list's messages, each once, in the order first given, and holds only when it is empty (FR-031). Under
`standard` no rigor list runs.

`PolicyService.set` makes one change, writes one decision record for it through the write boundary and its
`DecisionWriter`, with design/policy.yaml as the commit's effect (FR-030, FR-061). The decision's `policy` scope holds
the sha256 of the file before and after the change, which Validate checks (spec 012, FR-052). `benchhand policy set` is its only
caller outside tests (spec 009). The change refuses what the load would refuse, and writes nothing then. It makes
the change on the bytes its write session read, which the commit checks again (FR-061).

A relaxation (a mode other than `ask`, of a gate's entry or of the default) gets credit only when its decision
approves (`cites_approval`): an id that names no readable decision, or one that approves nothing such as a recheck
record, gives none (spec 013, FR-043). `set` refuses such a change with `flow.policy.relaxation_not_approving`.
`load` reads the decisions in the same snapshot as the policy and ignores such a relaxation, with a warning of that
code: the gate takes the mode it would have without the entry, and a default whose relaxation doesn't approve reads
`ask`. Record validation resolves a gate's mode through the same rule (`effective_gate_mode`).

`EffectivePolicy` with its `Source` and `GateMode`, and the change types, are contract shapes that bead `bhn-p7y1`
defines (`contracts/flow/transition` and `contracts/policy/effective`). Until then they are internal types, each
marked `STUB(bhn-p7y1)`, and they swap to the generated models when that bead lands (ADR-0017).
No finding quotes a value of the policy file; a gate id appears only as a finding's subject.
"""

from __future__ import annotations

import dataclasses
import datetime
import errno
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.flow.activation_schema import GatePolicyFacts
from benchhand_contracts.models.record.decision_schema import DesignDecision, PolicyScope, Status1
from benchhand_contracts.models.record.policy_schema import Mode, Rigor

from benchhand_core.flow.boundary import (
    FileReader,
    JournalRefusedError,
    SnapshotReadError,
    WriteBoundary,
    WriteOutcome,
    WriteSession,
)
from benchhand_core.flow.definition import RuleListKind
from benchhand_core.flow.files import (
    FileOverBoundError,
    FlowFileError,
    ProjectAnchor,
    project_anchor,
    read_confined,
)
from benchhand_core.flow.findings import (
    KEY_GATE_AUTO,
    OVERRIDE_UNDECLARED_GATE,
    POLICY_UNDECLARED_GATE,
    POLICY_UNREADABLE,
    RELAXATION_NOT_APPROVING,
    RELAXATION_UNCITED,
)
from benchhand_core.flow.limits import FlowLimits, limits_in_force, over_byte_bound, too_many
from benchhand_core.flow.merge import Evaluate, merge_rule_lists
from benchhand_core.flow.records import error_findings
from benchhand_core.gateflow.bounds import file_bound
from benchhand_core.gateflow.definition import COMMITMENT_GATES, Flow
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTooLargeError
from benchhand_core.record.finding import error, pointer, warning
from benchhand_core.record.formats import MAX_TEXT_BYTES, render_yaml
from benchhand_core.record.model import Decision, Policy, as_json, cites_approval
from benchhand_core.record.store import (
    READ_PASSES,
    decoded_text,
    document_from_text,
    read_decisions,
    read_inconsistent,
    settled_transaction_state,
    transaction_state,
)

__all__ = [
    "KEY_GATES",
    "POLICY",
    "DefaultChange",
    "EffectivePolicy",
    "GateMode",
    "GateModeChange",
    "PolicyChange",
    "PolicyChangeOutcome",
    "PolicyLoad",
    "PolicyService",
    "RigorChange",
    "RigorResult",
    "Source",
    "asks_user_by_gate",
    "check_rigor",
    "effective_gate_mode",
]

POLICY = documents.POLICY.path

KEY_GATES = frozenset(COMMITMENT_GATES.values())
"""The commitment gates, which always need the user: no entry, default or override sets them to `auto` (FR-027)."""

_UNDECLARED = "the policy names a gate the flow doesn't declare"
_OVERRIDE_UNDECLARED = "the test-only mode override names a gate the flow doesn't declare"
_KEY_GATE_AUTO = "a commitment gate always needs the user, so its mode can't be auto"
_UNCITED = "a mode other than ask needs the decision that records the relaxation"
_NOT_APPROVING = (
    "a mode other than ask needs a decision that approves its relaxation: a gate approved or a design decision "
    "accepted, never a recheck record"
)
_IGNORED = (
    "the relaxation cites a decision that doesn't approve (a gate approved or a design decision accepted, never a "
    "recheck record), so it is ignored and the gate's mode is as without it"
)

_SLUG = "policy-change"
_BODY_QUOTE = "The user's words:\n\n"


# STUB(bhn-p7y1): the generated policy/effective model's source enum replaces this.
class Source(StrEnum):
    """Where a gate's effective mode comes from. `override` is test-only. It swaps to the generated model when
    bead `bhn-p7y1` lands."""

    gate = "gate"
    default = "default"
    key_gate = "key_gate"
    no_policy = "no_policy"
    override = "override"


# STUB(bhn-p7y1): the generated policy/effective gate entry replaces this.
@dataclass(frozen=True)
class GateMode:
    """A gate's effective mode, its source and the decision its relaxation cites (None for `ask`, `key_gate`,
    `no_policy` and `override`). `asks_user` is whether the gate's human step asks, so that the mode applies to
    it: the flow's `asks_user`, or true when the gate has its own policy entry or an override (FR-074). It swaps to
    the generated model when bead `bhn-p7y1` lands."""

    mode: Mode
    source: Source
    decision: str | None
    asks_user: bool

    @property
    def needs_approval(self) -> bool:
        """Whether the gate's human step needs a person's approval: it asks, and its mode isn't `auto` (FR-011,
        FR-074). An agent-owned step (`asks_user` false) and a step whose mode is `auto` take none, and the
        engine records their decision with channel `auto`. This is spec 012's resolved approval requirement,
        which the decision writer consumes (FR-009). Stand-in until spec 001's transition service (B11) gives
        it; it computes nothing the policy load did not already resolve.

        It fails closed: a gate with no policy file (`Source.no_policy`) or a mode that is not a `Mode` needs the
        approval, whatever `asks_user` says. Only a policy that loaded, with its mode `auto` or an agent-owned
        step, exempts a step."""
        if self.source is Source.no_policy or not isinstance(self.mode, Mode):
            return True
        return self.asks_user and self.mode is not Mode.auto


# STUB(bhn-p7y1): the generated policy/effective EffectivePolicy replaces this.
@dataclass(frozen=True)
class EffectivePolicy:
    """Every declared gate's `GateMode`, in the flow's gate order, with the default, its decision and the
    rigor. It swaps to the generated model when bead `bhn-p7y1` lands."""

    gates: Mapping[str, GateMode]
    default: Mode
    decision: str | None
    rigor: Rigor

    def __post_init__(self) -> None:
        object.__setattr__(self, "gates", MappingProxyType(dict(self.gates)))

    def mode(self, gate: str) -> GateMode:
        """`gate`'s effective mode; a KeyError for a gate the flow doesn't declare."""
        return self.gates[gate]

    def needs_approval(self, gate: str) -> bool:
        """Whether `gate`'s human step needs a person's approval. A gate the policy doesn't hold needs one: when the
        requirement is unknown, an approval is required."""
        found = self.gates.get(gate)
        return True if found is None else found.needs_approval

    def facts(self, gate: str) -> GatePolicyFacts:
        """What `gate`'s requirements read as `policy` (FR-029): its effective mode and the rigor."""
        return GatePolicyFacts(mode=self.gates[gate].mode, rigor=self.rigor)


@dataclass(frozen=True)
class PolicyLoad:
    """The effective policy, or None with the findings that refused the policy file or the override."""

    policy: EffectivePolicy | None
    findings: tuple[Finding, ...] = ()


# STUB(bhn-p7y1): the generated policy-change request replaces the three change types.
@dataclass(frozen=True)
class GateModeChange:
    """Set `gate`'s own entry to `mode`, citing `decision`, which a mode other than `ask` needs. It swaps to the
    generated model when bead `bhn-p7y1` lands."""

    gate: str
    mode: Mode
    quote: str
    decision: str | None = None


# STUB(bhn-p7y1): the generated policy-change request replaces the three change types.
@dataclass(frozen=True)
class DefaultChange:
    """Set the default to `mode`, citing `decision`, which a mode other than `ask` needs. It swaps to the
    generated model when bead `bhn-p7y1` lands."""

    mode: Mode
    quote: str
    decision: str | None = None


# STUB(bhn-p7y1): the generated policy-change request replaces the three change types.
@dataclass(frozen=True)
class RigorChange:
    """Set the rigor. It swaps to the generated model when bead `bhn-p7y1` lands."""

    rigor: Rigor
    quote: str


PolicyChange = GateModeChange | DefaultChange | RigorChange
"""Exactly one change: one gate's mode, the default or the rigor. `quote` holds the user's words, which the
decision record quotes."""


@dataclass(frozen=True)
class PolicyChangeOutcome:
    """The effective policy after the change and the decision id written; None for both, with the findings, when
    the change was refused. `write` is the boundary's outcome (FR-061)."""

    policy: EffectivePolicy | None
    decision_id: str | None
    findings: tuple[Finding, ...] = ()
    write: WriteOutcome | None = None
    records: tuple[Finding, ...] = ()
    """What the write session's settles did before it (spec 005, FR-081), apart from the call's own outcome on
    every path its session ran: `record.transaction_recovered` when it restored a journal, or the refusal,
    `storage.busy` or the journal settle's own, that is then the call's one result."""


@dataclass(frozen=True)
class RigorResult:
    """The rigor check: whether it applies (`regulated`), the union of the rigor lists' messages, and the finding
    of a list whose evaluation failed. It holds only when it doesn't apply, or no message and no failure is left."""

    applies: bool
    messages: tuple[str, ...] = ()
    unknown: Finding | None = None

    @property
    def held(self) -> bool:
        return not self.applies or (not self.messages and self.unknown is None)


def check_rigor(
    policy: EffectivePolicy,
    flow_list: Evaluate,
    contributed: Mapping[str, Evaluate] | None = None,
    *,
    files: Mapping[str, str] | None = None,
) -> RigorResult:
    """The rigor check under `policy` (FR-031). Under `standard` no list runs and it holds. Under `regulated` every
    list runs, each provider's in ascending name and then the flow's own, and the result is the union of their
    messages, each once, in the order first given. No list waives a message. It applies as well as each gate's own
    requirements."""
    if policy.rigor is not Rigor.regulated:
        return RigorResult(applies=False)
    merged = merge_rule_lists(RuleListKind.rigor, dict(contributed or {}), flow_list, files=files)
    messages = merged.value if isinstance(merged.value, tuple) else ()
    return RigorResult(applies=True, messages=messages, unknown=merged.unknown)


def asks_user_by_gate(flow: Flow) -> dict[str, bool]:
    """Each gate id the flow declares, in order, with whether its human step asks the user (absent is true)."""
    return {gate.id: gate.asks_user is not False for gate in flow.gates}


def undeclared_gates(policy: Policy, declared: Mapping[str, bool]) -> tuple[str, ...]:
    """The gates of `policy`'s own entries that the loaded flow doesn't declare (`declared`, from
    `asks_user_by_gate`), in the file's order. A policy with one is no policy: `PolicyService.load` refuses it, and
    record validation grants no exemption from it, so the writer and Validate agree on which policy exempts."""
    return tuple(gate for gate in (policy.gates or {}) if gate not in declared)


def _undeclared(policy: Policy, declared: Mapping[str, bool]) -> tuple[Finding, ...]:
    return tuple(
        error(POLICY_UNDECLARED_GATE, POLICY, _UNDECLARED, pointer="/gates", subject=gate)
        for gate in undeclared_gates(policy, declared)
    )


def _override_refusals(override: Mapping[str, Mode], declared: Mapping[str, bool]) -> tuple[Finding, ...]:
    findings: list[Finding] = []
    for gate, mode in override.items():
        if gate not in declared:
            findings.append(
                error(OVERRIDE_UNDECLARED_GATE, documents.DESIGN, _OVERRIDE_UNDECLARED, subject=gate)
            )
        elif mode is Mode.auto and gate in KEY_GATES:
            findings.append(error(KEY_GATE_AUTO, documents.DESIGN, _KEY_GATE_AUTO, subject=gate))
    return tuple(findings)


def effective_gate_mode(
    gate: str, asks_user: bool, policy: Policy | None, decisions: Mapping[str, Decision]
) -> GateMode:
    """`gate`'s effective mode under `policy`, the parsed design/policy.yaml or None when there is none, for a step
    whose flow `asks_user` says whether it asks, with the record's `decisions`, which a relaxation's citation must
    approve. Record validation resolves a recorded approval with it, as the decision writer does."""
    return _gate_mode(gate, asks_user, policy, {}, decisions)


def _relaxes(mode: Mode, decision: str | None, decisions: Mapping[str, Decision]) -> bool:
    """Whether `mode`, cited by `decision`, takes effect: `ask` always does, and a relaxation only when its decision
    approves (`cites_approval`; spec 013, FR-043)."""
    return mode is Mode.ask or cites_approval(decision, decisions)


def _default(policy: Policy, decisions: Mapping[str, Decision]) -> tuple[Mode, str | None]:
    """The policy's default and its decision, or `ask` with none when its relaxation doesn't approve."""
    if policy.default is Mode.ask or not _relaxes(policy.default, policy.decision, decisions):
        return Mode.ask, None
    return policy.default, policy.decision


def _gate_mode(
    gate: str,
    asks_user: bool,
    policy: Policy | None,
    override: Mapping[str, Mode],
    decisions: Mapping[str, Decision],
) -> GateMode:
    if gate in override:
        return GateMode(override[gate], Source.override, None, asks_user=True)
    if policy is None:
        return GateMode(Mode.ask, Source.no_policy, None, asks_user)
    entry = (policy.gates or {}).get(gate)
    if entry is not None and not _relaxes(entry.mode, entry.decision, decisions):
        # A rejected entry never inherits the default's mode.
        return GateMode(Mode.ask, Source.default, None, asks_user)
    if entry is not None:
        return GateMode(entry.mode, Source.gate, entry.decision, asks_user=True)
    default, decision = _default(policy, decisions)
    if default is Mode.auto and gate in KEY_GATES:
        return GateMode(Mode.ask, Source.key_gate, None, asks_user)
    return GateMode(default, Source.default, decision, asks_user)


def _effective(
    declared: Mapping[str, bool],
    policy: Policy | None,
    override: Mapping[str, Mode],
    decisions: Mapping[str, Decision],
) -> EffectivePolicy:
    gates = {gate: _gate_mode(gate, asks, policy, override, decisions) for gate, asks in declared.items()}
    if policy is None:
        return EffectivePolicy(gates, Mode.ask, None, Rigor.standard)
    default, decision = _default(policy, decisions)
    return EffectivePolicy(gates, default, decision, policy.rigor)


def _ignored(policy: Policy | None, decisions: Mapping[str, Decision]) -> tuple[Finding, ...]:
    """A `flow.policy.relaxation_not_approving` warning for each relaxation of `policy` that `load` ignores because
    its decision doesn't approve: the default's, then each gate entry's in the file's order."""
    if policy is None:
        return ()
    found: list[Finding] = []
    if not _relaxes(policy.default, policy.decision, decisions):
        found.append(warning(RELAXATION_NOT_APPROVING, POLICY, _IGNORED, pointer="/decision"))
    for gate, entry in (policy.gates or {}).items():
        if not _relaxes(entry.mode, entry.decision, decisions):
            at = pointer("gates", gate, "decision")
            found.append(warning(RELAXATION_NOT_APPROVING, POLICY, _IGNORED, pointer=at, subject=gate))
    return tuple(found)


def _parsed(raw: bytes) -> tuple[Policy | None, tuple[Finding, ...]]:
    """The policy in `raw`, the bytes of design/policy.yaml, once they are inside the file bounds and meet the
    contract; else None with the findings."""
    issue = file_bound(POLICY, raw)
    if issue is not None:
        return None, (issue.finding(),)
    try:
        policy: Policy = document_from_text(documents.POLICY, decoded_text(POLICY, raw))
    except RecordError as refusal:
        return None, tuple(error_findings(refusal))
    return policy, ()


def _change_refusals(
    change: PolicyChange, declared: Mapping[str, bool], decisions: Mapping[str, Decision]
) -> tuple[Finding, ...]:
    if isinstance(change, RigorChange):
        return ()
    subject = change.gate if isinstance(change, GateModeChange) else None
    if subject is not None and subject not in declared:
        return (error(POLICY_UNDECLARED_GATE, POLICY, _UNDECLARED, pointer="/gates", subject=subject),)
    if subject in KEY_GATES and change.mode is Mode.auto:
        return (error(KEY_GATE_AUTO, POLICY, _KEY_GATE_AUTO, subject=subject),)
    if change.mode is not Mode.ask and change.decision is None:
        return (error(RELAXATION_UNCITED, POLICY, _UNCITED, subject=subject),)
    if not _relaxes(change.mode, change.decision, decisions):
        return (error(RELAXATION_NOT_APPROVING, POLICY, _NOT_APPROVING, subject=subject),)
    return ()


def _changed(policy: Policy | None, change: PolicyChange) -> dict[str, Any]:
    """The data of the policy after `change`, keeping every other field as it was."""
    data: dict[str, Any] = {"policy_version": 1} if policy is None else as_json(policy)
    if isinstance(change, GateModeChange):
        entry: dict[str, Any] = {"mode": change.mode.value}
        if change.decision is not None:
            entry["decision"] = change.decision
        data["gates"] = {**data.get("gates", {}), change.gate: entry}
    elif isinstance(change, DefaultChange):
        data["default"] = change.mode.value
        data.pop("decision", None)
        if change.decision is not None:
            data["decision"] = change.decision
    else:
        data["rigor"] = change.rigor.value
    return data


def _title(change: PolicyChange) -> str:
    if isinstance(change, GateModeChange):
        return f"The gate policy sets {change.gate} to {change.mode.value}"
    if isinstance(change, DefaultChange):
        return f"The gate policy sets the default mode to {change.mode.value}"
    return f"The gate policy sets the rigor to {change.rigor.value}"


def _body(change: PolicyChange) -> str:
    cited = getattr(change, "decision", None)
    lines = [f"{_title(change)} (spec 001, FR-030)."]
    if cited is not None:
        lines.append(f"The relaxation cites {cited}.")
    quoted = "\n".join(f"> {line}" if line else ">" for line in change.quote.splitlines()) or ">"
    return "\n\n".join(lines) + "\n\n" + _BODY_QUOTE + quoted + "\n"


def _sha256(raw: bytes | None) -> str:
    """The sha256 of `raw`, the bytes of design/policy.yaml; an absent file hashes as empty bytes (FR-052)."""
    return hashlib.sha256(raw or b"").hexdigest()


def _decision(change: PolicyChange, today: datetime.date, scope: PolicyScope) -> Decision:
    """The design decision that holds `change`, with the sha256 pair of the policy file before and after it as its
    `policy` scope (FR-052). The write boundary gives it its id."""
    front = DesignDecision(
        id="DR-001",
        kind="design",
        title=_title(change),
        date=today.isoformat(),
        status=Status1.accepted,
        policy=scope,
    )
    return Decision(slug=_SLUG, front=front, body=_body(change))


def _read(raw: bytes | None, declared: Mapping[str, bool]) -> tuple[Policy | None, tuple[Finding, ...]]:
    """The policy in `raw`, None with no finding when there is no file, or None with the findings that refuse
    it: a bound, the contract, or a gate the flow doesn't declare."""
    if raw is None:
        return None, ()
    policy, findings = _parsed(raw)
    if policy is not None:
        findings = _undeclared(policy, declared)
    return (None, findings) if findings else (policy, ())


def _capped(findings: tuple[Finding, ...], limits: FlowLimits) -> tuple[Finding, ...]:
    """The first `flow.max_issues` of `findings`, then one `flow.load.too_many_issues` finding with the count of
    the rest (FR-063)."""
    rest = len(findings) - limits.max_issues
    if rest <= 0:
        return findings
    return (*findings[: limits.max_issues], too_many(rest, POLICY, limits).finding())


_READ_FAILURES = (FlowFileError, RecordTooLargeError, FileOverBoundError, OSError)


_ERRNO_NAMES = {
    errno.EACCES: "EACCES",
    errno.EPERM: "EPERM",
    errno.EIO: "EIO",
    errno.EISDIR: "EISDIR",
    errno.ENOTDIR: "ENOTDIR",
    errno.ENAMETOOLONG: "ENAMETOOLONG",
    errno.ENXIO: "ENXIO",
    errno.EBUSY: "EBUSY",
    errno.EAGAIN: "EAGAIN",
    errno.EINTR: "EINTR",
    errno.ENOMEM: "ENOMEM",
    errno.EMFILE: "EMFILE",
    errno.ENFILE: "ENFILE",
    errno.ESTALE: "ESTALE",
}
"""The symbolic names of the errnos a read of the policy file reports by name, a closed set; any other is
`unknown`."""


def _errno_name(failure: OSError) -> str:
    """The symbolic name of `failure`'s errno from `_ERRNO_NAMES`, or the fixed word `unknown`: never the
    system's own text, which can name a host path (FR-064)."""
    return _ERRNO_NAMES.get(failure.errno or 0, "unknown")


def _read_refusal(failure: Exception) -> tuple[Finding, ...]:
    """The fixed-message finding of a policy file the confined read refused or couldn't read. An I/O or
    permission failure never reads as an absent file, and its finding names the errno at most (FR-064)."""
    if isinstance(failure, FlowFileError):
        return (failure.finding(),)
    if isinstance(failure, RecordTooLargeError):
        return tuple(failure.findings())
    if isinstance(failure, FileOverBoundError):
        return (over_byte_bound(POLICY).finding(),)
    if isinstance(failure, OSError):
        message = (
            f"the policy file can't be read ({_errno_name(failure)}), so no policy is taken in its place"
        )
        return (error(POLICY_UNREADABLE, POLICY, message),)
    raise failure


def _policy_bytes(at: ProjectAnchor, path: str) -> bytes | None:
    """The confined read of design/policy.yaml up to the fixed text-read cap, `MAX_TEXT_BYTES` (FR-063): a file
    over it gives `FileOverBoundError`, and one under it but past the record YAML bound, `record.yaml_max_bytes`,
    `RecordTooLargeError` (`read_confined`), each by its size before a byte of it is read. A refused or failed read
    raises one of `_READ_FAILURES`."""
    return read_confined(at, path, max_bytes=MAX_TEXT_BYTES)


def _policy_snapshot(at: ProjectAnchor) -> tuple[bytes | None, dict[str, Decision]]:
    """design/policy.yaml's bytes as they stand and the record's readable decisions (`read_decisions`), which a
    relaxation must cite, read without a lock and creating nothing. Each pass samples the record transaction state,
    a journal check and then the generation (spec 005, FR-081), before and after it reads; a pass that saw it
    change is read once more. A journal open at a pass's start raises its `RecordTransactionError`, and a change
    during the last pass `record.read_inconsistent`."""
    read: FileReader = _policy_bytes
    for _ in range(READ_PASSES):
        records = settled_transaction_state(at.path)
        raw = read(at, POLICY)
        decisions = read_decisions(at.path)
        if transaction_state(at.path) == records:
            return raw, decisions
    raise read_inconsistent()


@dataclass(frozen=True)
class PolicyService:
    """The one policy service of the project behind `boundary`, for `flow`. `mode_override` is the test-only
    override (FR-028, R11): the server and the CLI never pass it."""

    boundary: WriteBoundary
    flow: Flow
    limits: FlowLimits | None = None
    """The flow bounds; None takes the ones in force for the call (`limits_in_force`)."""
    mode_override: Mapping[str, Mode] = field(default_factory=dict)

    def _bounds(self) -> FlowLimits:
        return self.limits or limits_in_force()

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode_override", MappingProxyType(dict(self.mode_override)))

    def load(self) -> PolicyLoad:
        """The effective policy, from design/policy.yaml as a reader takes it (FR-061), or the findings that refuse
        the file or the override, at most `flow.max_issues` of them and then one with the count of the rest. It
        reads the bytes as one snapshot (`_policy_snapshot`), writing nothing. A record transaction
        during both passes `record.read_inconsistent`, and a record transaction open when a pass starts
        `record.transaction_open`."""
        declared = asks_user_by_gate(self.flow)
        refused = _override_refusals(self.mode_override, declared)
        with project_anchor(self.boundary.root) as at:
            try:
                raw, decisions = _policy_snapshot(at)
            except _READ_FAILURES as failure:
                findings = _read_refusal(failure)
                return PolicyLoad(None, _capped((*findings, *refused), self._bounds()))
            except RecordError as failure:  # an open, changing or unreadable record transaction state
                return PolicyLoad(None, _capped((*error_findings(failure), *refused), self._bounds()))
        policy, findings = _read(raw, declared)
        if findings or refused:
            return PolicyLoad(None, _capped((*findings, *refused), self._bounds()))
        effective = _effective(declared, policy, self.mode_override, decisions)
        return PolicyLoad(effective, _capped(_ignored(policy, decisions), self._bounds()))

    def set(self, change: PolicyChange, *, today: datetime.date) -> PolicyChangeOutcome:
        """Make `change` and write one decision record that holds it, dated `today`, with design/policy.yaml's new
        text as the commit's effect, through the write boundary (FR-030, FR-061). It refuses, writing nothing, a
        change the load would refuse, and any change while the policy file itself is refused.

        One write session settles a record journal, then reads the policy up to the fixed
        text-read cap, before the call judges the request. A lock wait that runs out, `storage.busy`, or a
        settle that refuses is the call's one result, before the policy is read or the change judged. A read
        failure gives `flow.policy.unreadable`, and a failure of the commit's own write still raises. The change
        is made on the bytes the write session read, the bytes its commit checks again, so a save after that
        read refuses the call with `flow.write.conflict`."""
        declared = asks_user_by_gate(self.flow)
        with project_anchor(self.boundary.root) as at:
            bound = dataclasses.replace(self.boundary, root=at)
            try:
                with bound.write([POLICY], read=_policy_bytes) as session:
                    decisions = read_decisions(at.path)  # under the session's lock, after its settle
                    outcome = self._judged(session, change, today, (declared, decisions))
                    return dataclasses.replace(outcome, records=session.state.records)
            except JournalRefusedError as refusal:  # before any read or check: the call's one result
                refused = tuple(refusal.findings())
                return PolicyChangeOutcome(None, None, refused, records=refused)
            except SnapshotReadError as refusal:  # the session's read of the policy only, never its commit
                findings = _capped(_read_refusal(refusal.failure), self._bounds())
                return PolicyChangeOutcome(None, None, findings, records=refusal.records)

    def _judged(
        self,
        session: WriteSession,
        change: PolicyChange,
        today: datetime.date,
        record: tuple[Mapping[str, bool], Mapping[str, Decision]],
    ) -> PolicyChangeOutcome:
        """The outcome of `change` in `session`, with the flow's declared gates and the record's decisions: the
        change's refusals, then its one commit."""
        declared, decisions = record
        refused = (
            *_override_refusals(self.mode_override, declared),
            *_change_refusals(change, declared, decisions),
        )
        if refused:
            return PolicyChangeOutcome(None, None, refused)
        return self._commit(session, change, today, decisions)

    def _commit(
        self,
        session: WriteSession,
        change: PolicyChange,
        today: datetime.date,
        decisions: Mapping[str, Decision],
    ) -> PolicyChangeOutcome:
        """The change's one commit in `session`, made on the policy bytes the session read (FR-061), so the
        commit's text and its conflict check judge the same snapshot."""
        declared = asks_user_by_gate(self.flow)
        policy, findings = _read(session.state.files[POLICY], declared)
        if findings:
            return PolicyChangeOutcome(None, None, _capped(findings, self._bounds()))
        text = render_yaml(_changed(policy, change))
        changed, findings = _read(text.encode("utf-8"), declared)
        if findings:  # the contract's own check of the new text, after the change's checks passed
            return PolicyChangeOutcome(None, None, _capped(findings, self._bounds()))
        scope = PolicyScope(before=_sha256(session.state.files[POLICY]), after=_sha256(text.encode("utf-8")))
        written = session.commit(_decision(change, today, scope), {POLICY: text})
        if not written.written:
            return PolicyChangeOutcome(None, None, written.findings, written)
        effective = _effective(declared, changed, self.mode_override, decisions)
        return PolicyChangeOutcome(effective, written.decision_id, (), written)
