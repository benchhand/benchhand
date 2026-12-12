<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Decisions and approvals

Each item states the plan's decision, why, and the options it sets aside. Items that need the owner point to the plan's
"Decisions for the owner".

## R1. Where the writer sits

**Decision**: The writer implements spec 001's `DecisionWriter` protocol (`flow/decisions.py`). It renders the
decision file, and spec 001's write boundary (`flow/boundary.py`) assigns the id, holds the project lock (`.benchhand/lock`, 003 FR-069), checks the hashes
and writes the decision and its effects in one record transaction (001 FR-061; the earlier flock and commit publish are superseded by ADR-0026). The writer ends stub `STUB(bhn-6en6)`, which spec 001's task T012 swaps.

**Why**: The boundary is on `main` and already does the crash-safe publish and recovery that FR-007 needs (superseded by ADR-0026: the record transaction does it now). A second
publisher would race it. The writer reuses the store's checks and rendering (`render_new_decision`) but never calls
`save_decision`, which takes the project lock through its own open and would block inside the boundary, because the held `ProjectLock` is passed down instead of taken again (review
round 1).

**Set aside**: a writer that saves through `store.save_decision` directly. It bypasses the boundary, which spec 001's
FR-018 and FR-061 forbid.

**Ruled (D1)**: spec 001 extends its boundary to own the index, the update, the rename and the link rewrites,
inside FR-061's project-lock span (task `bhn-mol-g7o.7`). This spec renders the files; the boundary commits them.

## R2. Numbering

**Decision**: A new decision takes the number after the highest number of any decision file name, readable or not,
as FR-006 says. The record store's one allocator, `next_decision_id` (`record/store.py`), applies it under the
project lock, for the boundary and for spec 005's `RecordTransaction` alike. The writer's documentation and its
result state the rule (IR-240).

Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, checklist data CHK014): ADR-0026 removed the commit publish, so the file-name rule
is the only one. History: "Under the boundary that is the parent's number plus one, or before the first commit one
more than the highest id in any file name, readable or not."

**Why**: The rule never reuses a number, so nothing that cites a deleted number points at a different decision.

**Set aside**: the "next free number" the prototype documented (IR-240), which reuses gaps.

## R3. The per-item fingerprint

**Decision** (ruled as plan D6): one function for every kind and for spec 001's commitment bases. A concept,
envelope, interface, joint or part's fingerprint is `digest()` of its per-domain fingerprints `{domain: sha256}`
from `subject_fingerprints` (`record/evidence/fingerprints.py:513`). A requirement, verification plan, chosen
variant or candidate's scores is `digest()` of the item's value as spec 001's basis gives it (FR-058). `digest()` is the shared helper in
`benchhand_core.record.evidence.fingerprints` (`fingerprints.py:134`), already on `main`; this spec calls it and
keeps no copy. It is the evidence service's canonical form, not RFC 8785, as spec 007 assumes.

**Note for spec 007** (superseded by bhn-aebo: `canonical_sha` is gone, and `digest()` is the one helper):
`canonical_sha` in `record/evidence/digest.py:34` is a near-duplicate of `digest()`. Merging
the two is spec 007's, not this spec's.

**Why**: It takes the evidence fingerprints unchanged (REQ-9), and a change in any one domain changes the item.
Concept, envelope and joint become subjects in spec 007 (FR-048) and are fingerprinted the same way. Spec 001
moves its basis from RFC 8785 to this function in task `bhn-o0p6`; each spec keeps its own staleness rule.

**Set aside**: one fingerprint over the whole record (it reopens everything), and a new fingerprint scheme (which
REQ-9 forbids without a compatibility review).

## R4. Which items an approval covers

**Decision**: Every item of the nine `ApprovedItemKind` kinds of FR-058 present in the record at the approved
version (Q3 as widened by plan D6, FR-024). The engine reads them from the version's record, not from the request.

Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, checklist approvals CHK001; plan D6). History: "Every item of the five
`ApprovedItemKind` kinds present in the record at the approved version (Q3, FR-024)."

**Why**: The user approves the gate as a whole, as the owner decided. A request with an item list would let the agent
narrow an approval.

## R5. The diff at the next gate

**Decision**: The diff compares the item's values in the sealed version of its baseline decision (FR-066; spec 003's
version snapshots) with its values now, per domain (A-5). The baseline is the latest effective decision with a
person's approval whose scope lists the item, so after a re-approval a second change diffs against the re-approval,
and one gate card can show items from different baselines. An item whose baseline version isn't sealed shows its
fingerprints only, and the listing says why.

**Why**: The approval binds to its version (FR-033), so its values are the version's.

## R6. `reapproval_scope`

**Decision**: The flow loader compiles it through spec 002's pipeline at start (FR-030), with the scope that
spec 002's swap `bhn-efb0` declares over the activation model B1 adds (`item` and `change`, FR-067). Until that
scope exists, the loader refuses a flow that sets it (`flow.load.reapproval_scope_unsupported`, spec 001 FR-004).
The engine evaluates it once per approval and once per gate view, over every approved item in scope whose own
fingerprint matches, also when `change.items` is empty. It can only add items to the changed set, never clear one,
and an evaluation error marks the item changed (FR-067). An expression that doesn't compile fails the load with a
finding that names it. Superseded by FR-067 (bead `bhn-px53.speckit.analyze`, review r1 of PR #330): the selector
runs even when the change is empty. History: "The engine evaluates it per approved item whose own fingerprint
matches, when the change isn't empty."

**Why**: Every flow condition is CEL (D14, ADR-0014), and spec 002's FR-002 already lists the slot.

## R7. Link rewriting

**Decision**: A retitle rewrites Markdown links whose target is the old decision file name, in the record documents
the record store reads and in the index (A-6). Decision ids (`DR-012`) don't change, so a citation by id needs no
rewrite. Text in code spans and fenced blocks is left alone.

**Why**: The file name is the only part a retitle changes. The id-based citations of the contracts stay valid.

## R8. Contract bump sequencing

**Decision**: One bump per file per delta. One `record/decision` minor bump carries every field of this spec (plan,
Contract deltas), from the 2.0.0 on `main`. `flow/flow` removes `GateDecisionRequest` (D2), a breaking change that the
breaking check reports (`PYTHONPATH=tools/gen uv run python -m contracts_gen breaking --base origin/main`) and
`docs/contract/versioning.md` announces under the pre-release rule; it is provisional, so it takes the next minor of
`0.x`. No contract PR opens until B1 is ready, and the lead is asked first. Superseded by analyze 2026-12-10 (bead
`bhn-px53.speckit.analyze`, review r1 of PR #330): spec 001's and spec 005's changes are on `main`, so nothing is
sequenced against an open PR. History: "Whichever of specs 001, 005 and 012 merges second takes the next minor and
rebases, with a `STUB` marker until the parallel PR lands."

**Why**: Specs 001 and 005 also change `record/decision`. One bump gives spec 001's swap tasks one version to wait
on.

## R9. An approval on a `void`

**Decision**: The contract drops the rule that a `void` gate decision carries no approval (`decision.tsp:57-58`), and
validate refuses a `void` whose approval is channel `auto`. The writer fills the approval only on a VOID the user
named (Q2, FR-047).

**Why**: It is a widening, so it is a minor bump. The breaking-change check may report the conditional as
`unproven-change`, as it did for 1.1.0 (`docs/contract/versioning.md:344`). The change is argued in review, as that
precedent was.
