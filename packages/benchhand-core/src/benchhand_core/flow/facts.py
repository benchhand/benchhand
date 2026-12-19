# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The late facts' read interface (spec 001, FR-060; research R2, "Facts with no producer yet").

A late fact is one whose producer lands after Phase 2: the concept handoff check, the light reviews of a version,
the critique, spec 013's selection-currency fact, and the recheck window and the payload of its latest comparison. Each
method gives the generated `Flow.Activation` part, or spec 013's `RecheckWindow` or `ChangeImpact`, or None when no
producer has given it. The
activation builder binds an absent light review and critique as `{}` and leaves `record.concept.handoff` and
`record.selection.current` out, so a requirement that reads one through `has()` fails and its gate doesn't pass. A typed read of the absent `record.selection.current` gives false, so the CEL host's
presence lint refuses at load a read of it that no `has()` guards (spec 002, FR-031).
"""

from __future__ import annotations

from typing import Protocol

from benchhand_contracts.models.flow.activation_schema import (
    ConceptHandoffFacts,
    CritiqueFacts,
    LightReviewFacts,
)
from benchhand_contracts.models.record.change_impact_schema import ChangeImpact, RecheckWindow

__all__ = ["FactReader", "NoLateFacts"]


class FactReader(Protocol):
    def concept_handoff(self) -> ConceptHandoffFacts | None:
        """Whether the concept handoff was checked; None when no check has said."""
        ...

    def light_reviews(self, version: str) -> LightReviewFacts | None:
        """The light reviews returned on built `version`; None when none has returned."""
        ...

    def critique(self) -> CritiqueFacts | None:
        """The critique's reviews and findings; None when no critique has run."""
        ...

    def selection_current(self) -> bool | None:
        """Whether the confirmed selection is current, spec 013's currency fact (FR-044); None when it is
        unavailable."""
        ...

    def recheck_window(self) -> RecheckWindow | None:
        """The recheck window of spec 013's latest comparison of the record (FR-070, FR-076): with status
        `incomplete`, a gate over one of its stages doesn't pass, whatever the currency fact says. None when no
        comparison has said."""
        ...

    def change_impact(self) -> ChangeImpact | None:
        """The `flow.impact` payload of spec 013's latest comparison of the record, whose `proposed_recheck_from`
        the transition applies when it lowers `flow.recheck_from` (FR-043). None when no comparison has said."""
        ...


class NoLateFacts:
    """The Phase 2 default: no producer gives any late fact yet.

    STUB(bhn-e3aj): the Phase 4 swap connects the concept handoff, light-review and critique producers.
    STUB(bhn-rlo1d): spec 013's B1 gives the selection-currency fact.
    STUB(bhn-mol-g7o.15): no producer hands the engine a comparison's recheck window or its payload yet;
    `flow.impact` payloads are never stored."""

    def concept_handoff(self) -> ConceptHandoffFacts | None:
        return None

    def light_reviews(self, version: str) -> LightReviewFacts | None:
        return None

    def critique(self) -> CritiqueFacts | None:
        return None

    def selection_current(self) -> bool | None:
        return None

    def recheck_window(self) -> RecheckWindow | None:
        return None

    def change_impact(self) -> ChangeImpact | None:
        return None
