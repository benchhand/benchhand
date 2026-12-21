<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Assembly structure and steps

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Research**: [research.md](research.md)

The record shapes live in TypeSpec under `contracts/record/` (ADR-0017). This file gives their fields in prose,
and [plan.md, Contracts](plan.md#contracts-typespec-under-contracts) gives the files and the bumps. Nothing here
is a second source of a shape.

## Record entities, which have contracts

### Part (`Records.Part`, `contracts/record/part.tsp`), changed in B1

- **`make_buy`** gains `existing` (FR-004). A part with `make_buy: existing`:
  - MUST carry `existing.dimensions`, in #333's form (research R3). It is a known range for each dimension the
    customer's equipment presents. Each range has a `basis` (`measured`, `standard`, `user-declared` or
    `assumed`) and at least one source (`Records.Common.source`). A range is a `Records.Common.quantity` with
    `lower` and `upper`. A one-bound interval is already refused by that shape;
  - MUST NOT carry `supplier`, `procurement`, `manufacture` or `intent`;
  - keeps `PN`, `rev`, `title` and the other required fields, as #333's schema has them for an existing part.
- **`existing`** (new, optional) is allowed only with `make_buy: existing`.
- **`purchased_class`** (new, optional) is one of `fasteners`, `inserts`, `bearings_and_shafts`, `retaining`,
  `springs`, `electrical` or `other` (FR-037). It's allowed only with `make_buy: buy`. If it's absent, the
  resolver reads `other`.

### Assembly occurrence (`Records.Assembly`, `occurrences[]`), changed in B1

- **`role`** (new, optional): `product`, `context`, `tooling` or `kit` (FR-001).
- **`context_group`** (new, optional): `mounting`, `existing`, `neighbours` or `reference` (FR-042). Validate
  refuses it on an occurrence whose role doesn't resolve to `context`.

### Subassembly (`Records.Assembly`, `subassemblies[]`), changed in B1

- **`role`** and **`context_group`** (new, optional), as on an occurrence (FR-001, FR-042).
- **`parent`** (new, optional): the id of the subassembly it nests in (FR-011). An unknown id or a cycle is
  refused by validate with `assembly.subassembly_parent_unknown` or `assembly.subassembly_cycle`.
- **`placement`** (new, optional): a `placement`, applied to every member before the member's own placement
  (FR-012). With nesting, the parents' placements compose from the outermost one in.
- **`final_assembly`** (new, optional, `true` only): this subassembly's occurrences form `[Final assembly]`
  (FR-013). A second one gives `assembly.final_assembly_repeated`. The node keeps its place in the nesting, its
  children stay under it, and no member's composed placement changes.
- Unchanged: `id`, `title`, and `parts` or `occurrences`. Each occurrence stays in exactly one subassembly,
  and a subassembly's own members don't include its children's.

### Assembly step (`Records.Assembly`, `assembly_operation`), changed in B4

- **`kind`** gains `place`, `bench` and `hold`, for 13 kinds (FR-015). The joining kinds stay `press_fit`,
  `heat_set`, `retaining_ring`, `insert`, `fasten` and `join`.
- **`part`** accepts a sub-build id beside `part_ref`, on `place` and the joining kinds only (FR-024). A
  sub-build id matches `^[a-z][a-z0-9_-]*$`.
- **`sub_build`** (new, optional): the unit's key, `^[a-z][a-z0-9_-]*$` (FR-023). It's required on `bench`.
- **`retained_by`** (new, optional, `place` only): either a list of at least one unique step id, or
  `Records.Common.fact_open` (`unknown` with a reason, or `not_applicable` with a reason and an optional
  decision) (FR-017). The schema never requires it (FR-019).
- **`instructions`** (new, optional, every kind): a list of at least one non-blank string (FR-027).
- **`hold` fields** (new), in #334's form:
  - `duration`, a time as `Records.Common.quantity_fact`;
  - `fixture` and `orientation`;
  - an optional `cure` with `time` and `temperature`, each a `quantity_fact`.

  A cure figure counts only as a known fact with a datasheet source (FR-025). `fixture` and `orientation` are
  also allowed on `bench`.
- **Per-kind rules** (schema conditionals):

  | Kind | Requires | Allows besides `id`, `kind`, `part` | Forbids |
  |---|---|---|---|
  | `place` | `into`, `direction`, `acceptance` | `interface`, `path`, `retained_by`, `sub_build`, `tools`, `tool_access`, `consumables`, `verify_joint`, `inspection`, `predecessors`, `instructions` | `edge_distance`, `engagement`, `torque`, `retention`, `closes`, the hold fields |
  | `bench` | `sub_build` | `fixture`, `orientation`, `instructions` | everything else |
  | `hold` | `duration`, `fixture`, `orientation` | `cure`, `sub_build`, `tools`, `tool_access`, `consumables`, `verify_joint`, `inspection`, `predecessors`, `instructions` | `into`, `direction`, `path`, `edge_distance`, `retained_by` |
  | the pin's 10 | as today | as today, plus `sub_build` and `instructions` | `retained_by`, the hold fields |

- **Frame**: `direction` and `path` are in the receiving part's model frame (FR-028). The contract's
  description already says so for `path`. B4 adds it to `direction`.
- **`tool_access[]`** gains `envelope_part` (new, optional): the part number of a project part whose built
  geometry is the tool's envelope, in place of `envelope` (FR-053). An entry carries at most one of the two, which
  validate checks. B4 adds to the descriptions of `envelope`, `envelope_part` and `approach` the frame each is in.
  An envelope is authored in the operated part's model frame at the engaged pose, and only that part's composed
  placement moves it into the assembly. `approach` is in the receiving part's model frame (FR-054).

## Rules that the validator states (not schema)

Codes are free strings under the `common/finding` pattern, so none needs a contract bump.

| Code | Severity | When | FR |
|---|---|---|---|
| `assembly.role_conflict` | error | an `existing` part's occurrence resolves to `product` or `kit` | FR-003 |
| `assembly.context_group_without_context` | error | a `context_group` on an occurrence that doesn't resolve to `context` | FR-042 |
| `assembly.category_ambiguous` | error | an occurrence maps to no filter category or to two | FR-051 |
| (no category finding) | n/a | an occurrence whose part number has no part record yet isn't categorised: an explicit one gives `assembly.unknown_part`, and the template's implicit placeholder is covered by `record.no_parts` from the parts stage on. A part record that doesn't read isn't categorised either; the reader's finding on it blocks | FR-051 |
| `assembly.subassembly_parent_unknown`, `assembly.subassembly_cycle` | error | nesting | FR-011 |
| `assembly.subassembly_duplicate` | error | a subassembly id defined again after its first definition; one finding on each repeat, and the inventory is refused | FR-011 |
| `assembly.final_assembly_repeated` | error | a second subassembly marked `final_assembly` | FR-013 |
| `existing.base`, `existing.sub_build_member` | error | an existing occurrence as a build's base, or as a member of a sub-build | FR-007 |
| `existing.installed` | error | an existing occurrence as the `part` of a joining kind, `close` or `bench` | FR-008 |
| `existing.equipment_operated` | error | an existing occurrence as the `part` of an `adjust`, an `inspect` or a `hold` step, which the build can't act on | FR-008, bhn-jv5p and bhn-b120 (lead ruling 2026-12-04) |
| `existing.interface_missing` | error | #333's guard, resolving `@occurrence` through the inventory | FR-009 |
| `assembly.place_unretained` | error | a `place` of a `product` part or of a unit, with no `retained_by` | FR-019 |
| `assembly.retained_by_unknown` | error | a `retained_by` id names no step | FR-018 |
| `assembly.retained_by_not_joining` | error | it names a non-joining step, a step of another build, or an earlier step, or a sub-build step retained after its unit's install | FR-018 |
| `assembly.place_interface_end` | error | a `place` cites an interface whose ends all resolve (an `@` occurrence, a PN of a placed occurrence, or a `pair` entry) and don't include the placed part, a unit's base for a unit. An interface with an end that names no occurrence, such as a descriptive word, and no resolved end that is the placed part gives no finding and leaves the step `unknown`. Bead bhn-02o2, lead ruling | FR-016 |
| `assembly.place_interface_unknown` | error | a `place` cites an interface id that the read `interfaces.yaml` doesn't list. When the interface facts can't be read, the row stays `unknown` and no finding is raised | FR-016, bhn-0r4i4 (post-QA review) |
| `assembly.bench_misplaced` | error | two `bench` steps for one sub-build, a `bench` that isn't first, a `bench` whose part names no single occurrence, a `bench` whose part the build installs, or whose part isn't `product` | FR-021 |
| `assembly.bench_subassembly_unknown` | error | a `bench`'s `sub_build` names no record subassembly | FR-021 |
| `assembly.sub_build_unfinished`, `_shared`, `_unknown`, `_not_installed`, `assembly.installed_twice`, `assembly.closed_before_install`, `assembly.never_installed` | as #334 | #334's order rules, per build | FR-023, FR-008 |
| `assembly.sub_build_nested` | error | a unit installed into another open sub-build | FR-023 |
| `assembly.sub_build_part_kind` | error | a sub-build id as the `part` of a kind other than `place` or a joining kind | FR-024 |
| `assembly.sub_build_joint_end` | error | a joining step whose `part` is a sub-build id, and whose joint's part end isn't the unit's base occurrence | FR-024 |
| `assembly.sub_build_base_absent` | error | the first install of a unit whose base occurrence isn't among the occurrences that install moves (an earlier step of the sub-build disassembled it, or the unit has no base). A repeat install is `assembly.installed_twice`, and an existing base is `existing.base` | FR-024, bhn-gh8m (lead ruling 2026-12-04) |
| `assembly.sub_build_base_removed` | error | a `disassemble` step whose part is the base of a unit an earlier step installed, while another occurrence that install moved is still in place | FR-024, bhn-gh8m (lead ruling 2026-12-04) |
| `assembly.customer_group` | error | an existing part whose context group resolves to `mounting` or `neighbours`, stated or inherited | FR-042 |
| `assembly.envelope_part_unknown` | error | a `tool_access` `envelope_part` that names no part of the record | FR-053 |
| `assembly.envelope_conflict` | error | a `tool_access` entry with both `envelope` and `envelope_part` | FR-053 |
| `assembly.too_large` | error | a count or nesting past FR-055's structural budget; given alone, before the inventory is built. Also one error, naming the bound and not the count, when the order walk's per-step states would pass `MAX_STEP_STATE`; that one is given while the order is walked, after the inventory is built. Validate reports it, and evidence fingerprinting runs the same bounded walk and gives no order finding | FR-055 |
| `assembly.joint_tree` | error | a part that is the child of more than one joint (at the second joint's `child`), or joints that form a parent/child cycle (at the first joint of the cycle); only when every joint end resolves, and the inventory is not refused. A self joint stays `assembly.joint_reference`. Bead bhn-z5nd | FR-058 |
| `assembly.step_reference` | error | a non-bench step's occurrence reference (its `part`, unless that is read as a unit key, its `into` or a `closes` entry) names no single occurrence of an inventory that isn't refused, so its order is unknown (fail closed); a bench step's unresolved base is `assembly.bench_misplaced` | FR-023 |
| `assembly.cure_unsourced`, `assembly.hold_short` | as #334 | #334's hold rules | FR-025 |

`existing.base`, `existing.sub_build_member`, `existing.equipment_operated`, `assembly.context_group_without_context`,
`assembly.category_ambiguous`, `assembly.place_interface_end`, `assembly.sub_build_nested`,
`assembly.sub_build_part_kind`, `assembly.sub_build_joint_end`, `assembly.sub_build_base_absent`,
`assembly.sub_build_base_removed`, `assembly.customer_group`,
`assembly.envelope_part_unknown`, `assembly.envelope_conflict` and `assembly.too_large` are new names for rules the
spec states without a prototype code. `assembly.step_reference` is new too, by the lead's ruling of 2026-12-04,
after the owner asked for a fix (bhn-yauh, fix round 1): a step that validate can't order must still block the
record. The implementer keeps a prototype code wherever #333 or #334 has one for the same rule.

## Evidence rows (the obligation contract is unchanged)

| Obligation | Subject | Level, stage | Outcome decided by the record | FR |
|---|---|---|---|---|
| `existing.purchase`, `.route`, `.process`, `.form`, `.manufacture` | `PN` of an existing part | `process_planned`, `parts` | `not_applicable`, the role as reason | FR-005 |
| `existing.purchase`, `.route`, `.process`, `.form`, `.manufacture` | a ledger entry's `obligation` naming one | `evidence.record_decided` (warning), at `/evidence/<i>/obligation`, subject the entry id | the entry's result is `unknown`; it credits no row | FR-059, bhn-iabc |
| any family | a ledger entry's `obligation` naming an id the record doesn't expect (and isn't record-decided) | `evidence.unexpected_obligation` (warning), at `/evidence/<i>/obligation`, subject the entry id | the entry's result is `unknown`; it credits no row | FR-060, bhn-mol-592.2 |
| `assembly.order`, `assembly.access` | each step | as today; the order row hashes the `from`, `to` and `pair` of the first entry of each interface id a `place` step cites, and the access row of a unit install hashes the unit's base as resolved | none, apart from the next two rows | FR-016, FR-029, FR-054 |
| `assembly.access` | a `bench` step | as today | `not_applicable`, "a bench step moves nothing" | FR-021 |
| `assembly.access` | a `hold` step with no `tools` | as today | `not_applicable` | FR-026 |
| `assembly.access` | a `hold` step with `tools` | as today | none: it stays open for the access check | FR-026 |
| `assembly.joint` | each joining step | as today | the joint result (`evidence/joints.py`), whose coverage names the parts its `place` steps hold | FR-020, FR-029 |
| `assembly.joint` | each `place` step | `process_planned`, `detail` | `not_applicable`, with one of FR-020's three reasons: the retaining step ids, the open fact with its authored reason, or an exempt placement with no retainer | FR-020 |
| `cad.product_exports` | `product` | `cad_valid`, `release` | none: a Phase 4 producer decides it | FR-049 |

Fingerprint changes are in [research R8](research.md#r8-fingerprints).

## Migrate rows, registered for a future apply

Migrate is deprecated (owner decision 003-Q4): `apply` and `resume` refuse with `migrate.deprecated`. Main registers
these rows in `record/migrate/rules.py` for a future apply that copies `hw/` into `design/` and leaves `hw/`
untouched (FR-031, FR-032). `docs/contract/record-migration.md` lists them.

| Id | Document | Changes | Refuses |
|---|---|---|---|
| `assembly-bench-unit` | `hw/assembly.yaml` | adds `sub_build` to each `bench` step and to every step of its unit, by the kinds design's membership rule; keys the unit to a subassembly and sets the installing step's `part` to the key | `migrate.sub_build_nested`, `migrate.sub_build_id_taken` and its other `migrate.sub_build_*` findings |
| `assembly-bench-sub-build` | `hw/assembly.yaml` | nothing: the file stays unchanged | a `bench` step with no `sub_build` that `assembly-bench-unit` leaves, `migrate.bench_sub_build`; skipped when `assembly-bench-unit` refused the file, whose refusal speaks for it |
| `assembly-place-retained-by` | `hw/assembly.yaml` | nothing: the file stays unchanged | a `place` step whose `retained_by` is one step id, `migrate.retained_by_scalar`; a step of another kind isn't read |

The hand edits are the remedies for the refusals: the user names the `sub_build` of a bench step and writes a scalar
`retained_by` as a list. No row `assembly-install-place` exists. A literal `install` fails schema validation, so the
user writes `kind: place` by hand; validate can report `assembly.place_unretained` for an unretained unit only after
that edit. The splices are `insert_after` (a key
added to a mapping) and `replace_text` (a scalar's text replaced) in `record/migrate/yaml_edit.py`. The splice for a
flow sequence where a scalar was isn't built.

The `fit-limits-mm` row is out of scope (spec, Out of scope).

## In-process entities, which are not wire shapes

- **`ResolvedOccurrence`** (`record/rules/roles.py`): an occurrence's id, PN, resolved role, context group or
  none, sourcing, purchased-part class or none, filter category, whether it is a stowed kit item (FR-010),
  product-tree path or none, scene-tree path, and identity (`PN@occurrence`, or the PN for an implicit
  occurrence). Sourcing is the part's `make_buy`: `make`, `buy` or `existing`. It's none when the PN has no part
  record yet. `[Made]` and `[Purchased]` stay the product tree's labels for `make` and `buy`. Each path is a
  tuple of nodes. A node has a stable
  key (a subassembly's id, or a reserved group name) and a display label (a title, or the bracketed name), so
  the key never depends on a title (FR-036). It's a frozen dataclass that validate, the evidence
  generator and the BOM rule all read. Its values are the contract's unions, never a second spelling of them.
- **Size budget** (`record/rules/assembly.py`): FR-055's depth setting and fixed count bounds, counted from the parsed record before any of
  the entities below is built. A refusal gives `assembly.too_large` and nothing else. The order walk's
  `MAX_STEP_STATE` (`record/rules/assembly_steps.py`) is a separate bound, checked lazily while the order is walked;
  validate reports its error, and neither the resolver nor the `kernel.build` helper checks it (outstanding,
  2026-12-21).
- **Envelope placement** (`record/rules/assembly_steps.py`): for each `tool_access` entry, the operated
  occurrence's composed placement in the assembly frame (FR-054), which the Phase 4 access check applies.
- **`Build`** (`record/rules/assembly_steps.py`): the main build or one sub-build. It holds its key, its base
  occurrence, its steps in record order, the occurrences installed so far, the closed set and whether its unit
  is installed. It's the per-build state of #334's order module.
- **`OrderReport`**: the producer findings and obligation outcomes of `check_order` (research R6).

## State over a step list

A build opens when its `bench` step is read, or at the first step for the main build. It stays open while its
steps are read in record order. It closes when a `place` or joining step installs its sub-build id into an
occurrence outside it. A step's `retained_by` ids are checked against the steps of the same build that come later
and before the unit closes. At the end of the list, #334's end-of-list findings apply to each build
(`assembly.sub_build_not_installed`, `assembly.sub_build_unfinished` and `assembly.never_installed`), with the
meanings that #334's tests fix. The base of a build is never `never_installed`.
