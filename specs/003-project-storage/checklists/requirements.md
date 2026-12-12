<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Specification Quality Checklist: Project storage

_Dated record of an earlier review. [ADR-0026](../../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any lease, fence, pin, no-follow, private-mode (0600, 0700, umask), redaction or URL-userinfo-warning mechanism named below, and the spec, research and data model govern. The text stays as history._

**Purpose**: Validate specification completeness and quality before proceeding to planning

**Created**: 2026-11-28

**Re-marked**: 2026-11-28, at analyze, against the spec after the analyze fixes (cross-spec ledger process rule).
Each item is pass with the FRs it rests on, or fail with a reason and the phase that settles it.

**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs). Pass: FR-001 to FR-068 name only the product
  surface that ADR-0023 fixes, plus the state tables that FR-043 names and the RFC 8785 digest of FR-054. No
  package, module, library or system call is named; those stay in plan.md and research.md.
- [x] Focused on user value and business needs. Pass: each user story states its value, and FR-059 to FR-068
  each answer a failure the owner would see: a wrong credit (FR-062), a lost object (FR-034, FR-068), a half
  published version (FR-060) or a leaked path (FR-065).
- [x] Written for non-technical stakeholders. Pass: the stakeholder is the project owner, and the Key Entities
  section defines each domain term, including the four added at analyze (lease token, version digest, label
  claim and pin).
- [x] All mandatory sections completed. Pass: user scenarios, requirements and success criteria are present.

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain. Pass: none in the spec; the owner and lead answers after the plan
  are recorded under Clarifications (003-Q1 to 003-Q4).
- [x] Requirements are testable and unambiguous. Pass: each MUST names its observable outcome or finding code;
  FR-060 lists its publish boundaries, FR-061 its cutoff, FR-063 its allowed roots, and FR-064 leaves only the
  budget values to the plan.
- [x] Success criteria are measurable. Pass: SC-001 to SC-013 count files, bytes, objects, runs or outcomes;
  SC-013 counts recoveries over kills at each boundary of FR-060.
- [x] Success criteria are technology-agnostic (no implementation details). Pass: SC-001 to SC-013 name no
  library and no timing that depends on one machine.
- [x] All acceptance scenarios are defined. Pass: every user story has numbered scenarios; US2 scenario 9 covers
  recovery after a kill (FR-060).
- [x] Edge cases are identified. Pass: the list covers the check cutoff (FR-061), the trust row (FR-062), a
  replaced target (FR-008), a changed build (FR-062), a malformed `.git` (FR-023), a link race (FR-063), budgets
  and a full disk (FR-064), private paths (FR-065) and an unrecorded main line (FR-066).
- [x] Scope is clearly bounded. Pass: the Out of scope list names migrate's apply (FR-002, owner answer 003-Q4),
  and the Phases assumption places the MCP tools in Phase 3 (FR-050) and borrowed parts in Phase 4 (FR-038).
- [x] Dependencies and assumptions identified. Pass: the Assumptions section names specs 001, 004, 005, 007 and
  011, with spec 004's key scalar and staging rule and spec 011's threshold and containment rule.

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria. Pass: each FR maps to a task whose acceptance
  criteria name a test ([analyze.md, Coverage](../analyze.md#coverage)).
- [x] User scenarios cover primary flows. Pass: build, check, seal, verify, clone, collect and recovery (US1 to
  US8).
- [x] Feature meets measurable outcomes defined in Success Criteria. Pass: SC-001 to SC-013 each map to a task's
  acceptance criteria (analyze.md, Coverage).
- [x] No implementation details leak into specification. Pass: the "Current state" section cites code on `main`
  because the owner's brief asks for it; the requirements don't.

## Notes

- Counts: 16 of 16 passed before analyze, and 16 of 16 pass after it. The first validation ran twice on
  2026-11-28; the analyze re-mark checked each item against FR-001 to FR-068 and SC-001 to SC-013.
- The re-mark added four edge cases to the spec, for FR-060, FR-063, FR-065 and FR-066. Without them the
  "Edge cases are identified" item would have failed for those FRs.
- Clarification markers: none. The owner answered the five clarify questions and the seal question on
  2026-11-28. The seal answer (B, a separate `version.seal`) added FR-054 to FR-058. Analyze added FR-059 to
  FR-068, at the end, so that earlier references stay valid.
- Spec 011 conformance: FR-050 to FR-053 describe the tools as descriptors, report inputs and providers, give
  every refusal as an envelope and leave the chain's steps to spec 011. FR-043 and FR-044 keep the audit in
  log files under `.benchhand/logs/` and out of the state database, as spec 011 FR-045 says.
