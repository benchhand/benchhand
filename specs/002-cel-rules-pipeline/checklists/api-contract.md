<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# API and contract checklist: CEL rules pipeline

- **Purpose**: Check contract ownership, compile boundaries and reporting requirements.
- **Created**: 2026-11-28
- **Feature**: [Specification](../spec.md)

These marks record the reviewer's assessment of the requirements, not implementation. Checked means pass; unchecked means fail.

## Contract and ownership

- [x] CHK001 Is there one generated contract source for each new shape? [Completeness, FR-006, FR-011, FR-043]
- [x] CHK002 Do the requirements assign compile behavior to 002, the CLI surface to 009 and middleware to 011? [Ownership, FR-022, FR-026, FR-041]
- [x] CHK003 Is each rule-list kind assigned an exact output type, with an independent type rule for explanations? [Clarity, FR-018, FR-019]
- [x] CHK004 Does each origin have a bundle location consistent with the storage decision and read-tool access? [Consistency, FR-013, FR-020, FR-039 to FR-041; C1] Pass at analyze: FR-013, FR-020, FR-039 and FR-040 (lead decision 002-Q1): beside the list for benchhand and providers, `.benchhand/rules/` for a project; a load leaves `design/` unchanged.
- [x] CHK005 Does the spec define the activation validation target for every scope without duplicating record validation? [Completeness, FR-001, FR-027; C3] Pass at analyze: FR-027: each variable against its scope-file node, before projection; records are spec 001's FR-007 through the record store.

## Reporting and failure

- [x] CHK006 Are expression checking and bundle evaluation separate, with an output type and locations returned by the check? [Clarity, FR-025, FR-026]
- [x] CHK007 Does a failed project compile stop the load without using an older bundle? [Recovery, FR-040]
- [x] CHK008 Do the requirements say what to report when existing bundle metadata or its compiled expression cannot be decoded? [Gap, FR-024, FR-025, FR-039, FR-040; S1] Pass at analyze: FR-045: `cel.bundle.malformed` before any payload is deserialized; FR-024. Re-marked pass after the analyze check: FR-045 lists the five checks made before deserializing, and a payload that then fails to deserialize as a `CheckedExpr` is `malformed` too; FR-024 gives `untrusted`, `malformed` and `wrong_list` their own reasons.
- [x] CHK009 Does the load report specify how to hand off package files and providers for 011 provenance? [Gap, FR-024, FR-039, FR-040; C7] Pass at analyze: FR-050: the report names inputs by spec 011 root, bundles written and providers applied, on refusal too. Re-marked pass after the analyze check, provenance included: FR-046 and FR-050 read each input once through 011's step-interface handle and evaluate only those bytes, so the stamp covers the bytes read, on refusal too.
- [x] CHK010 Do the bundle identity and its acceptance scenarios agree on whether a source-only edit changes that identity? [Consistency, FR-012, FR-024; C9] Pass: US2 scenario 4 now says any source-byte change makes the old bundle stale through `source_sha256` and a changed profile digest does so separately, as FR-024 says (`bhn-4lww`).

## Notes

The compile report reuses `RuleListCompile`; this checklist is separate from `requirements.md`.

Re-marked at analyze, 2026-11-28 (`analyze.md`): each item passes with the FR that covers it, or fails with
its deferral.
