<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Decisions and approvals

Shapes live in `contracts/` (ADR-0017). This page names the fields and their meaning. It is not a copy of the
contracts.

## Wire entities, which have contracts

### `TransitionRequest` (`flow/flow`, B1; replaces `GateDecisionRequest`, plan D2)

| Field | Meaning | Rule |
| --- | --- | --- |
| `to` | the stage the step moves to | `release` for the edgeless release gate, its one exception; for a recorded step of a staged gate, the recorded transition's `to`, or absent unless the provisional request is ambiguous (`flow.transition.target_ambiguous`); otherwise optional only when one declared edge leaves the current stage (FR-062) |
| `version` | the built version the step decides on | required for a provisional step (FR-020) |
| `decision` | `void`, a VOID the user names, or spec 001's release marker `{gate: release, status: approved}` | a VOID needs `approval` and a provisional to withdraw (FR-010); the release marker goes with `to: release`, and its approval still needs `listing_sha256` (FR-062) |
| `approval` | `{channel, by, quote}` | channel `chat` or `app`; `by` and `quote` non-blank; never `form` or `auto` (FR-002) |
| `listing_sha256` | the digest of the gate view the user saw | required on a request that approves a human gate; the human-gate next action carries it in `arguments`; rechecked inside the write boundary (FR-065, FR-073) |

The request has no item list (R4) and no interval citation (FR-004).

### Gate decision (`record/decision`, `gate_decision`, B1)

Fields on `main` (2.0.0): `id`, `kind: gate`, `title`, `date`, `status`, `gate`, `stage`, `version?`, `evidence?`,
`supersedes?`, `approval?` (with spec 005's `manifest_sha256?`), `commits?`.

Added by this spec, each optional and always filled by the writer:

| Field | Meaning | FR |
| --- | --- | --- |
| `transition` | `{from, to}`, the declared edge the decision approves; absent only on the edgeless release gate, and on a gate decision written in the 2.0.0 shape, which authorises no transition (FR-063) | FR-015, FR-054 |
| `scope` | an `ApprovalScope`: the items, each `{kind, id, fingerprint}` | FR-024 |
| `evidence_sha256` | the evidence assessment's canonical digest at the decision | FR-032 |
| `confirms` | the migrated decisions this approval confirms | FR-046 |
| `approval` on `void` | now allowed; filled on a user-named VOID | FR-047 |
| `relaxation` | the decision that set a gate's mode other than `ask` (plan D3) | FR-051 |
| `accepts_intervals` | the decision on the same version that accepts the unproved intervals (plan D3) | FR-051 |
| `removes` | the `{kind, id}` of each removal the approval confirms (plan D7) | FR-059 |

Spec 005 adds `approval.manifest_sha256` beside `scope` (its FR-027).

### Design decision (`record/decision`, `design_decision`, B1)

Added, each optional:

- `chosen_options`, the options the decision chose, non-blank names, at least one and each once, and
  `carry_forward {version, evidence}`, the version it carries evidence onto and the evidence ids it carries (FR-018);
- `policy`, the policy file's sha256 before and after, for a policy change (FR-052, plan D4);
- `migrated_gate {from, to}`, the prototype gate-key trace, already on `main` (bead `bhn-snsr`). Only `record
  migrate` writes it, the engine only reads it, and any other write that adds, changes or removes it is refused
  (FR-053, plan D5).

### Approval scope and item state (`flow/flow`, read)

`ApprovalScope.items[]` is `{kind, id, fingerprint, reapproves?}`, and may be empty (FR-057): an empty scope covers no items, and a missing `scope` marks an unscoped decision. `reapproves` names the item's baseline decision when the item is re-approved (FR-066). `ApprovedItemState` is `{kind, id, decision, status,
fingerprint}`, with `status` `approved`, `changed_since_approval`, `removed` or `unreadable`; a removed or unreadable item has no current fingerprint (FR-056, FR-059, FR-069, plan D7). `decision` is the item's baseline and stays required, so an item that was never approved is never an `ApprovedItemState`: when it can't be fingerprinted it goes in the gate view's `incomplete_scope` (FR-069). `ApprovedItemKind` holds nine kinds: `concept`, `envelope`, `interface`, `joint`, `part`, `requirement`, `verification`, `variant` and `scores` (FR-058, plan D6). A confirming gate decision lists confirmed removals in `removes` (FR-059). Both stay `x-status: provisional` until the
owner decides after B7.

### The selector's activation model (`flow/activation`, B1)

`reapproval_scope` reads `item`, one approved item `{kind, id, fingerprint}`, and `change`, a message whose `items`
holds the `{kind, id}` of each item whose fingerprint differs from its baseline. It gives a `bool` (FR-067, lead
ruling 002-M11, bead `bhn-8pg19`). It runs once per approval and once per gate view, over every approved item in
scope, also when `change.items` is empty.

### Gate view (`flow/flow`, B1) and its carrier (spec 001's `flow/transition`)

`GateView` is `{gate, transition?, version, items, migrated_decisions, evidence_blockers, incomplete_scope,
evidence_sha256?, listing_sha256}` (FR-065, FR-073). Its four sections match the card:

| Field | Meaning |
| --- | --- |
| `gate`, `transition`, `version` | the gate, its resolved edge `{from, to}` (none on the edgeless release gate) and the version |
| `items` | `{kind, id, status, baseline?, fingerprint?, diff, truncated}`, with status `changed`, `added`, `removed` or `unreadable`. `baseline` is `{decision, version, fingerprint}` (FR-066), absent on an `added` item and never filled in for one. `fingerprint` is the current one, absent on a `removed` or `unreadable` item. `diff` is the rendered diff as text, cut at a constant per-item cap, and `truncated` is true when it was cut |
| `migrated_decisions` | each unconfirmed migrated decision, by its id and its gate-key trace (FR-040, FR-042) |
| `evidence_blockers` | each evidence blocker, by the decision it names and that decision's stored `evidence_sha256` (FR-068) |
| `incomplete_scope` | `{kind, id, path?}` for each never-approved item that can't be fingerprinted; an approval is refused while it isn't empty (FR-069) |
| `evidence_sha256` | the current evidence digest; absent when spec 007 gives none, and an approval is then refused with `approval.evidence_unavailable` (FR-068) |
| `listing_sha256` | the sha256 of the canonical JSON of the whole view, every section above included (FR-025's `digest()`) |

Spec 001's `TransitionPayload` gains an optional `gate_view`: the view the human-gate next action offers, and the
fresh view of an `approval.view_stale` refusal, whose replay next action carries the fresh `listing_sha256` in
`arguments`. That field is spec 001's, in bead `bhn-mol-g7o.16`. `common/finding` doesn't change.

## In-process entities, which are not wire shapes

- **Decision writer**: implements spec 001's `DecisionWriter`; renders a new decision, an update, the index and the
  link rewrites. Spec 001's boundary commits them (plan D1, task `bhn-mol-g7o.7`).
- **Decision index**: `hw/decisions/index.md`, rendered from the decisions in number order.
- **Addition**: an item at the next gate that no approval scope lists.
- **Unconfirmed items**: the derived list of B8: every `changed_since_approval` and `unreadable` item, every
  unconfirmed removal, every evidence blocker (FR-068), and every migrated gate approval that no effective decision's
  `confirms` lists (FR-066). Spec 001's commitment staleness reads it (FR-049).
- **Gate listing**: what each human gate shows, built in process and published as the `GateView` above, with its
  `listing_sha256` (FR-065). It holds the changed items with their diffs against their baselines, the additions, the
  removals, the unreadable items, the incomplete scope, the evidence blockers and, in its "migrated decisions"
  section, the unconfirmed migrated decisions (FR-040, FR-064). The view's `items`, `migrated_decisions`,
  `evidence_blockers` and `incomplete_scope` sections carry them, each item with its diff inline. The `gate-packet`
  capability renders it.

## State of one approved item

```text
            approve (fingerprint F0 recorded)
  (absent) ───────────────────────────────▶ approved ◀────────────────────────────┐
                                             │  ▲                                  │
  fingerprint now ≠ F0, or the selector      │  │ fingerprint back to F0           │ file reads again
  gives true for it                          ▼  │                                  │ and matches F0
                                   changed_since_approval          unreadable ──────┘
                                             │                        ▲
              next human gate approves       │                        │ a relied-on file doesn't read
                                             ▼                        │ (from any state but removed)
                    approved (under the new decision, which records F1 and reapproves the old one)

  approved or changed_since_approval ── item gone ──▶ removed ── a later decision lists it in removes ──▶ (confirmed)
```

A freeze is refused while any item is `changed_since_approval` or `unreadable`, any removal or migrated decision is
unconfirmed, or an evidence blocker is listed, after the entries the freeze decision confirms (FR-036, FR-042,
FR-061). The stage and `flow.stage` never move on a change (FR-029).

Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C6, checklist approvals CHK010): a deleted item goes to `removed`, not to
`changed_since_approval`, and the freeze line counts removals, unreadable items and evidence blockers. History: the
diagram's middle arrow read "fingerprint now ≠ F0, or item gone", and the freeze line read "A freeze is refused
while any item is `changed_since_approval` or any migrated decision is unconfirmed (FR-036, FR-042)."
