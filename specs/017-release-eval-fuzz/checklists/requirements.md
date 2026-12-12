<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Specification Quality Checklist: Release eval and fuzzing

**Purpose**: Validate specification completeness and quality before proceeding to planning

**Created**: 2026-12-11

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

- The spec names the release tags, the MCP stdio surface, the published JSON Schemas and the limit registry,
  because they are the boundaries the round runs against. It names no harness library; the plan picks them.
- No [NEEDS CLARIFICATION] marker: each open choice has a default, recorded under Assumptions and listed for the
  lead with a recommended answer (Q1 to Q16).
- Critique round 1 (2026-12-11) reopened "Requirements are testable and unambiguous", "Scope is clearly bounded"
  and "All functional requirements have clear acceptance criteria". The recheck ticked them again. The
  [release scope](../spec.md#release-scope) is a frozen list. Every case has an independent expectation and an
  `incomplete` result (FR-034). The loop has one order (FR-044). The exit rules keep agent variation, product
  checks and safety failures apart (edge cases, FR-040). The budgets and memory caps become fixed numbers when
  the dry run freezes them before rc.10 (FR-028).
- Critique delta 1 (2026-12-11) found these items still open, and the lead closed them:
  - A capability behind a flag that is off by default runs with the flag on (plan R11).
  - The loop splits the findings at triage (FR-038, FR-044).
  - MCP resources and prompts bind to installed cases (FR-011).
  - F5 aims at the sentinel, and a sample over the memory cap fails O2 (R15).
  - F9 keys on the committed terminal row (R11).
  - Retained evidence confirms a finding without a replay (Filing findings).
  - Only fully observed examples count toward a budget (FR-028, FR-043).
  - F1 covers the selected tools (FR-027).
  - Linux CI is supplemental evidence (Target Platform).
  - F7 runs per tool family.
  The three items stay ticked.
- Critique delta 2 (2026-12-11) found three more, and the lead closed them:
  - the filing guide's step 3 splits clean-round findings;
  - R1 counts only examples checked against every oracle that applies;
  - R3's guard covers installed-wheel runs only, and the nightly job is early warning, not candidate evidence.
  The release-doc amendment is build step B9.
