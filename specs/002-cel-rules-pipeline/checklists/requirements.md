<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Specification Quality Checklist: CEL rules pipeline

**Purpose**: Validate specification completeness and quality before proceeding to planning

**Created**: 2026-11-28

**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs)
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic (no implementation details)
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- Validation ran twice on 2026-11-28. The first pass found no failing checklist item. The slopvac pass then
  rewrote some wording, and the second pass confirmed every item.
- Implementation details: the spec names the engines (cel-go, `cel-expr-python`), RFC 8785, the cel-policy
  format and the typing table, because the project's recorded decisions fix them as requirements. It names no
  package, module, file layout or code.
- Audience: the stakeholder is the project owner, who reads the domain terms (scope, manifest, bundle,
  checker of record). The spec defines each one in its Key Entities.
- Clarification markers: none. The owner answered the five clarify questions on 2026-11-28. The answers are in
  the spec's Clarifications section and amend ADR-0020. After they were applied the checklist was validated
  again, and every item still passes.
- Success criteria: SC-009 is the qualitative one. It is checked on the refusal fixtures, because each
  refusal must name the file and the command.
- Scope: the Assumptions section lists the specs this one depends on and what is out of scope.
- slopvac, profile `normal` (genre `internal`): exit 0, no errors, score 87.0. Its warnings are the spec's
  citations of their sources, which a spec carries by design, and the template's `Draft` status.
- Re-marked at analyze, 2026-11-28: FR-045 to FR-051 and the reworded FRs were checked against every item, and
  every item still passes. FR-045 names HMAC-SHA256 and FR-046 the folder roots because the reviews fixed them
  as requirements, as the notes above say of the engines. Superseded by ADR-0026: FR-045 now names the stale-bundle digest checks, with no HMAC.
