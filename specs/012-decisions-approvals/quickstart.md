<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating decisions and approvals

Each section names the block, the stories and the FRs it validates. The test names are the plan's; the tasks step
fixes the files.

## Prerequisites

- `uv sync --all-packages`, and `task contracts` after B1.
- Synthetic records only, built in each test's temporary folder.

## 1. The contracts (B1; US1, US7; FR-001 to FR-004, FR-015, FR-018, FR-046, FR-047)

Run `task contracts-check`. It records one `record/decision` minor bump and the `flow/flow` provisional bump. The
contract tests accept a provisional step with only `to` and `version`, a human-gate approval, and a `void` with its
approval. They accept spec 001's exact release action, `to: release` with the frozen version and `decision: {gate:
release, status: approved}` (FR-062). They refuse `form`, `auto` and a blank `by` or `quote` in a request, the
shape spec 011's validation applies. The same refusals through the real `flow.transition` tool are spec 001's test,
in bead `bhn-mol-g7o.16` (FR-072). A `GateView` `added` item validates only without a baseline (FR-065).

## 2. New decisions (B2; US1; FR-005 to FR-012)

The ported `test_decision_records.py` cases pass. In an empty decisions folder the first decision is `DR-001`.
Numbering continues after the highest. A taken number and a number above 999 are refused with `hw/decisions/`
byte-identical. A hand edit of the index is overwritten.

## 3. Updates (B3; US6; FR-013, FR-014)

The IR-214 test retitles a decision that a part note and the index cite. The file is renamed, every link points at
the new name, and the index is regenerated. The IR-240 test rewrites DR-002 of four decisions: it keeps DR-002, and
the next new one is DR-005.

## 4. Undeclared transitions and the provisional step (B4, B5; US1, US2; FR-016, FR-017, FR-020 to FR-023)

The IR-081 test: a decision for a backward gate is refused when written, and is a finding in the record. In the
provisional tests, passing current fast checks give one `channel: auto` decision, and a repeat writes nothing. A
stale check is refused, with the check named in `next_actions`. On the hybrid fixture after `layout → parts`, a
provisional request with `to: parts` returns the existing decision, one with `to: detail` starts the `parts`
gate's step, and one without `to` is refused with `flow.transition.target_ambiguous` (FR-062).

## 5. Scopes and states (B6, B7; US3; FR-024 to FR-033)

An approval of a record with two interfaces and one part records three items. Change one interface, reload the
record from disk: that interface is `changed_since_approval` and so is every item whose fingerprint depends on it
(spec 007's impact rules: a part follows every interface that names it, and the joints that rest on the interface
follow it too), and `flow.stage` is unchanged. In the test the two interfaces join things outside the record's
parts, so the edit moves only that interface. The IR-060 test: change
an evidence file, reload, and the approval no longer authorises the advance. An approval of a record with none of
the nine kinds of FR-058 records an empty scope, distinct from a migrated decision with none (FR-057). A deleted part is
`removed`, and the next gate's confirmation of the removal clears the freeze (FR-056). One reread that changes the
evidence digest and makes the selector pick an unchanged item lists the evidence blocker and marks only that item
(FR-067, FR-068).

## 6. Confirmation and migrated decisions (B8 to B10; US4, US5; FR-034 to FR-042, FR-049)

The unconfirmed-items service lists the changed item before the next gate and nothing after it. A freeze is refused
naming the item, then goes through. On a migrated synthetic record, the gate card's migrated decisions section lists only the
former gate approval (the gate-key trace, FR-040, FR-053). The approval writes `confirms`, and the freeze goes through. When the freeze is the next
human gate, the freeze decision confirms what it listed, and an item changed after the listing refuses it with
`approval.view_stale` (FR-061, FR-065). In the service test the refusal carries the fresh view, and its replay
with the fresh `listing_sha256` passes (FR-073). The release action without a digest is refused with the fresh
view, and its replay passes (FR-062). An `added` item hashes with no baseline, and a change to the migrated
decisions alone changes the digest (FR-065).

## 7. End to end (B11; REQ-16; SC-001 to SC-010)

The REQ-16 flow test runs through the services with no hand edit of `hw/decisions/`. Then run against a copy of a
real record outside the suite, and report the outcome in the phase document.

## Checks before merge

`task check`: ruff, pyright, the contract check, typos, REUSE and the suite.
