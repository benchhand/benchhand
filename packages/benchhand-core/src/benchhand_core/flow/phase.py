# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The phase projection (spec 001, FR-066) and the record documents each phase's view reads (FR-067).

The phase is derived from the stage, the commitments and the profile on every read, and never written to the
record. A flow without phases is the legacy profile, which has no phase. The projection reads the generated
`Flow` and the generated `CommitmentFacts` only. The commitment states come from the activation builder (bead
`bhn-bmzl`), so this module doesn't derive them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from benchhand_contracts.models.flow.activation_schema import CommitmentFacts
from benchhand_contracts.models.flow.flow_schema import FlowPhase, FlowPhaseView
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import CommitmentKind

from benchhand_core.flow.definition import Flow
from benchhand_core.flow.loader import COMMITMENT_BINDINGS
from benchhand_core.record import documents

__all__ = ["VIEW_DOCUMENTS", "phase_of"]

# STUB(bhn-8vwk): design/trials.yaml, which the trial contract adds; record/documents.py names it once that lands.
_TRIALS = f"{documents.DESIGN}/trials.yaml"

# The record documents each view reads (FR-067), by project-relative path. Only views that a record on main
# grounds name their documents.
# STUB(bhn-udfv): the assembled view data, a PhaseView built from one evidence assessment of the version, and
# the documents of iterations_and_coverage and packets, which FR-067 doesn't ground in a record yet.
VIEW_DOCUMENTS: Mapping[FlowPhaseView, tuple[str, ...]] = MappingProxyType(
    {
        # The obligations, with their verification method.
        FlowPhaseView.obligations: (documents.REQUIREMENTS.path, documents.VERIFICATION.path),
        # The risks (each requirement's risk) and the options (the selection's candidates).
        FlowPhaseView.risks_and_options: (
            documents.REQUIREMENTS.path,
            documents.manufacturing("selection").path,
        ),
        FlowPhaseView.iterations_and_coverage: (),
        FlowPhaseView.packets: (),
        FlowPhaseView.trials: (_TRIALS,),
    }
)


def _latest(commitments: Sequence[CommitmentFacts], kind: CommitmentKind) -> CommitmentFacts | None:
    """The last commitment of `kind`, which supersedes every earlier one (record/product, flow.commitments)."""
    of_kind = [commitment for commitment in commitments if commitment.kind is kind]
    return of_kind[-1] if of_kind else None


def _phase_with_stage(phases: Sequence[FlowPhase], stage: Stage) -> FlowPhase:
    """The phase that covers `stage`, never an optional one: only the project's opt-in shows Make and test."""
    for phase in phases:
        if not phase.optional and stage in phase.stages:
            return phase
    # The flow loader refuses a profile that leaves a stage out of every phase or puts one in an optional phase, so a
    # loaded flow never gets here.
    raise ValueError(f"no phase of the flow that isn't optional covers stage {stage.value}")


def _make_and_test(phases: Sequence[FlowPhase]) -> FlowPhase | None:
    """The optional phase whose view is the trials (FR-067), or None when the profile has none."""
    for phase in phases:
        if phase.optional and phase.view is FlowPhaseView.trials:
            return phase
    return None


def _shown_stage(stage: Stage, version: str | None, commitments: Sequence[CommitmentFacts]) -> Stage:
    """The stage whose phase the record shows. At the freeze commitment's stage, a current freeze commitment on
    `version` shows the phase of the stage after it (FR-066)."""
    freeze = COMMITMENT_BINDINGS[CommitmentKind.freeze.value]
    if stage != freeze.stage or freeze.after is None:
        return stage
    latest = _latest(commitments, CommitmentKind.freeze)
    if latest is not None and latest.current and latest.version == version:
        return freeze.after
    return stage


def phase_of(
    flow: Flow,
    stage: Stage,
    version: str | None,
    commitments: Sequence[CommitmentFacts],
    *,
    make_and_test: bool,
) -> FlowPhase | None:
    """The phase a record shows, or None under the legacy profile (FR-066).

    `stage` is the record's `flow.stage` and `version` the version the commitment states were derived on.
    `commitments` are those states, in the record's order. `make_and_test` is the record's `flow.make_and_test`.
    Make and test shows only when the project switches it on and its latest issue commitment is current. Otherwise
    the phase is the one covering the stage, except at `design_freeze`, which shows Issue a revision while the
    latest freeze commitment is current and on `version`. The result is a copy, and nothing is written."""
    phases = flow.phases
    if not phases:
        return None
    if make_and_test:
        issue = _latest(commitments, CommitmentKind.issue)
        optional = _make_and_test(phases)
        if issue is not None and issue.current and optional is not None:
            return optional.model_copy(deep=True)
    return _phase_with_stage(phases, _shown_stage(stage, version, commitments)).model_copy(deep=True)
