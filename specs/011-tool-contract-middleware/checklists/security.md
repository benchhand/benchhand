<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Security checklist: Tool contract and middleware

**Purpose**: Review trust boundaries, input restrictions and data exposure requirements.

**Created**: 2026-11-28

**Re-marked**: 2026-11-28, after the verify fix pass (process rule in the cross-spec ledger).

**Feature**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the item passes and cites the FR that covers it. An unchecked item fails, with its reason and the phase
that defers it. Neither mark says whether the feature works.

## Boundaries and caller rules

- [x] CHK001 - Does the spec distinguish stage guidance from caller authentication? [Clarity: FR-008, FR-039 to FR-041] **Pass (FR-008, FR-039 to FR-041):** The flow engine owns stage rules, and the policy step explicitly does not check caller identity or tokens.
- [x] CHK002 - Do the admin requirements cover direct calls as well as discovery, and state who can assert the CLI surface? [Coverage: FR-006, FR-007, FR-018, FR-022, FR-042] **Pass (FR-007, FR-064):** Dispatch refuses an admin descriptor on surfaces `mcp` and `debug`, and a forwarded provider request never has surface `cli`. Only edge code sets the surface. The spec states that this guides the agent and proves no human presence.
- [x] CHK003 - Is the launch route for a stage-checked job explicit? [Clarity: FR-017, FR-023, FR-032] **Pass (FR-017, FR-023, FR-032):** The owning tool starts the job after its stage check. Generic `jobs.start` cannot start those job kinds, and an unknown stage never allows them.
- [x] CHK004 - Do the input requirements cover ambiguity in parsing and bound the raw input admitted to validation? [Coverage: FR-024, FR-035, FR-036] **Pass (FR-049, FR-067, FR-069):** One strict parser that every edge uses, the I-JSON domain, one plain value through validation and policy that no step changes, a body model built in strict JSON mode from the RFC 8785 bytes of the whole validated object (idempotency key included), a digest over that object less the idempotency key, a 1 MiB and 64-level budget.
- [x] CHK005 - Does the plan define where client or provider paths may resolve before a file is opened or hashed? [Completeness: FR-009, FR-035, FR-049, FR-051] **Pass, for the bounded POSIX check (FR-051, FR-065; SC-010):** The allowed roots are named. The open walks each part from the root's folder, follows no link, doesn't block on a FIFO and fails when a parent changes (research R18). The body reads through the chain's handle, and provider reports use the same check. The pass covers only that check. It gives no hard-link guarantee: a hard link inside a root to an outside file isn't caught. It gives no immutability guarantee: a file changed in place after the open isn't caught. *Superseded by ADR-0026; see FR-065: the path resolves inside a root and is a regular file by `stat` before the open. The descriptor walk and the parent-change check are not built.*

## Data handling and availability

- [x] CHK006 - Are the audit and provenance secrecy requirements defined for free text, paths, provider metadata and digests? [Completeness: FR-043, FR-044, FR-049, FR-054] **Pass (FR-043, FR-044, FR-066; SC-009):** Each output has an allowlist, and no free text is written. An unknown tool name is digested. Provider fields come from the registered manifest, paths are the contained relative paths, and a field that fails its pattern is left out. The metadata the allowlists emit (relative paths, root names, a provider's name and version) is copied as it is by design, so it's no place for a secret. The seeded-secret test seeds the sources around it: the folders above the roots and the manifest fields off the allowlist. Limits: the digest is a plain sha256, which doesn't hide a value someone can guess, so the protection rests on input contracts carrying no credential. The test covers only the sources it names. *Superseded in part by ADR-0026; see FR-066: an unknown tool name is recorded as `unknown_tool: true`, with no name and no hash, and there is no seeded-secret test.*
- [ ] CHK007 - Do the bounded-result requirements state where a handle is valid and how much retained state a session may consume? [Dependency: FR-037, FR-048, FR-058] **Fail, deferred to Phase 3 (spec 008's B6, bounded results):** FR-069 records what 011 relies on: the chain passes the call's project and session to `result.retrieve`, and spec 008 owns the handle's scope and limits. Spec 008's FR-040 sets the session lifetime, but binds no handle to its project and sets no byte or count limit or capacity refusal. That change is listed for spec 008's analyze (plan, A7), and its tasks `bhn-bsas` and `bhn-z864` carry it.
- [x] CHK008 - Does the generated-registry boundary define what the runtime trusts and how mismatches fail? [Completeness: FR-003, FR-010, FR-036, FR-037] **Pass (FR-070):** Loading refuses an invalid registry, a missing or out-of-package schema, a non-local reference, an identity or version mismatch, and an unpaired body or entry. A smoke test loads the installed wheels.

## Notes

The [security review](../security-review.md) distinguishes missing requirements from controls intentionally outside 011.
