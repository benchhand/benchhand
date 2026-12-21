<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Assembly structure and steps

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)

Each entry states what was decided, why, and the alternatives. The code was read on `main` at `bb817137`, and the
other specs at the tips listed in [plan.md, Cross-spec interfaces](plan.md#cross-spec-interfaces-and-mismatches).

## R1. Where the code goes

- **Decision.** Everything is in `benchhand-core`, under `benchhand_core.record`. There's no new package.
  - `record/rules/roles.py` (new) resolves each occurrence's role, its context group, its sourcing group, its
    purchased-part class, its filter category and its stable identity. Every reader calls it (FR-002).
  - `record/rules/assembly.py` (changed) adds nesting, the cycle check, subassembly placement and the
    final-assembly marker to the inventory.
  - `record/rules/assembly_steps.py` (new) holds the pin's order checks (FR-014), then the kinds' checks.
  - `record/rules/interfaces.py` and `record/rules/bom.py` (changed) hold #333's interface guard and the BOM
    quantity rule of R10.
  - `record/evidence/` (changed) holds the obligation rows, the record-decided outcomes and the fingerprints.
  - `record/migrate/` (changed) holds the rows, the membership rule and the splices.
- **Why.** The reference map gives `assembly_operations.py` the home `record/rules/assembly.py`, in Phase 2.
  That file already has 267 lines of inventory and joint rules. #334's order module has 493 lines. One file
  for both would be too big to review. So the order checks get their own module beside it, and the map entry
  moves to `assembly_steps.py` when the port lands. The survey has no home for #337's `sourcing.py` and
  proposes `record/`. It goes to `roles.py`, which holds the plan's `role` that replaces `sourcing.delivered`.
- **Alternatives.** A new `record/assembly/` package was rejected, because the validator imports its rules
  from `record/rules/`. Putting everything in `assembly.py` was rejected for the reason above.

## R2. Contract versions and the order of changes

- **Decision.** `record/part` takes one minor bump (B1). `record/assembly` takes two: the structure and roles
  (B1), then the step kinds (B4). Each bump is "the next minor" when it lands, not a fixed number.
- **Why.**
  - FR-014 and ADR-0021 put the pin's order checks before the kinds. Splitting the assembly change keeps
    that order and gives the two diffs their own review, as ADR-0021 Consequences lists them.
  - Spec 005 also bumps `record/part` (`bought_geometry`, `parameters`, `x-dimension`) and `record/assembly`
    (`x-dimension`). Spec 007 bumps `record/assembly` too (the torque-path types, its FR-020). All three
    specs say the second change to land takes the next minor (spec 005 research R17, spec 007 Dependencies, this
    spec's Assumptions). So ADR-0021's numbers (1.1.0 for `role`, 1.2.0 for the kinds) are predictions. The
    real numbers depend on merge order.
  - Whichever of spec 005 B2 and this spec's B1 or B4 lands second adds `x-dimension` to the other's quantity
    fields. Here those are the existing-part range, the hold duration and the cure figures.
- **Breaking-check notes**, to argue in `docs/contract/versioning.md` as the 1.2.0 `anyOf` was:
  - the new `make_buy` and `kind` values are enum widenings;
  - each new `if`/`then` gates on a new enum value or a new property, so every old record still validates.
    The check reports them as `constraint-added` or `schema-constrained`;
  - a sub-build id as `part` adds a branch beside `part_ref`. A sub-build id is lower case and a PN or
    `@occurrence` isn't, so the branches are disjoint. As `anyOf` this is a widening. As `oneOf` the check
    reports `unproven-change`, and the disjointness is the argument.
- **Alternatives.** One assembly bump for everything was rejected, because it would land the kinds before the
  pin port. Fixed version numbers were rejected because of the shared files.

## R3. The new fields' names and shapes

- **Decision.** The fields from the prototype keep its form exactly, so no migrate row is needed for them
  (kinds design, "No row needed"):
  - #333: `make_buy: existing` and `existing.dimensions`;
  - #334: `hold`'s `duration`, `fixture`, `orientation` and `cure`, and `sub_build`.

  The implementer copies the keys from the merged schemas at `95999a32` (#334) and the #333 merge commit, read
  with `gh pr diff`. The fields this spec adds are named in [data-model.md](data-model.md):
  - `role`, `context_group`, `parent`, `placement` and `final_assembly` on a subassembly;
  - `role` and `context_group` on an occurrence;
  - `purchased_class` on a part;
  - `retained_by` and `instructions` on a step.
- **Why.** The test project and #334 records then read without a rewrite. The names this spec picks follow the
  contract's snake_case and the spec's terms.
- **Alternatives.** A `kind: install` alias was rejected, because ADR-0021 folds it into `place`.

## R4. Role and group resolution through nesting

- **Decision.** An occurrence's role is its own `role`. Without one, it's the role of the nearest subassembly
  that states one: its own subassembly first, then that subassembly's `parent`, and so on. Without one there,
  the part's default applies: `existing` gives `context`, and anything else gives `product`. The context group
  (FR-042) resolves the same way, with `[Existing]` for an existing part and `[Reference]` for any other
  context part as the defaults.
- **Why.** FR-002 names three sources. With FR-011's nesting, "its subassembly's" role has to say what a
  nested subassembly with no role takes. The nearest stated one is the reading that keeps the edge case "a
  subassembly with a role: its occurrences take it" true for a subassembly nested inside a `context` one.
- **Alternatives.** Reading only the direct subassembly was rejected. A nested unit inside a fixture
  subassembly would then default to `product` and ship.

## R5. The filter categories (FR-051)

- **Decision (settled, lead decision 006-Q2).** The categories an occurrence can map to are these:

  | Resolved role | Further rule | Category |
  |---|---|---|
  | `product` | `make` | made parts |
  | `product` | `buy` | bought components |
  | `kit` | | kit items |
  | `tooling` | | tooling |
  | `context` | group `existing` or `reference` | existing and external parts |
  | `context` | group `mounting` | `[Mounting]` |
  | `context` | group `neighbours` | `[Neighbours]` |

  `[Joints]`, `[Poses]`, `[Envelopes]`, `[Findings]` and `[Construction]` are the categories of scene items,
  which aren't occurrences.
- **Why.** FR-051 lists "existing and external parts" beside "each scene group of FR-041", and `[Existing]`
  and `[Reference]` are both scene groups. Read literally, an existing occurrence would be in two categories,
  which FR-051 forbids. FR-042 puts customer equipment in `[Existing]` or `[Reference]`, so those two make up
  "existing and external".
- **Alternatives.** Each context group as its own category, or one category for all context. The lead settled
  the table above (006-Q2), and FR-051 states it.

## R6. Porting the pin's order checks

- **Decision.** `assembly_steps.check_order(operations, inventory)` returns an order report. It holds the
  producer findings and the obligation outcomes of `record/common` (`finding`, `obligation_outcome`), as the
  prototype's `check_order` does. Validate turns each finding of that report into a validator finding
  (`record/finding.py`), with `assembly.yaml` and the step's pointer as its path. The order outcomes reach the
  assessment through a packet, as in the prototype, once the Phase 4 access producer writes one.
- **Why.** FR-014 asks for the pin's behaviour unchanged, against `test_assembly_operations.py`. Its
  `NeverInstalledPacketTests` drive the outcomes through a packet and `assess`, which both exist on `main`
  (`evidence/packets.py`, `evidence/assess.py`). FR-018, FR-021 and FR-023 say "validate gives" each order
  finding, so validate has to surface them too.
- **Ported cases**, from `reference/skills/cad-record/tests/test_assembly_operations.py`:
  - `NormalizeTests` (`:44` to `:129`);
  - `NeverInstalledTests` (`:278` to `:363`);
  - `NeverInstalledPacketTests` (`:365` to `:400`);
  - `SchemaParity` (`:402` to `:420`), rewritten against the published `record/assembly` schema.

  `JointTests` (`:130` to `:276`) cover the joint results that `evidence/joints.py` already ports. They are
  checked against it and not ported twice.
- **Alternatives.** Making `assembly.order` a record-decided family, like `assembly.joint`, was rejected. It
  changes the pin's behaviour, and FR-014 forbids that.

## R7. Record-decided `not_applicable` rows

- **Decision.** A new module `evidence/record_decided.py` computes the outcomes that the record decides as
  `not_applicable`, keyed by obligation id, each with its reason. `assess._record_sources` adds them as record
  candidates, and the staleness check skips them, as it skips `RECORD_FAMILIES` (`packets.py:118`). The rows
  are:
  - **An existing part (FR-005).** One obligation per group FR-005 names: `existing.purchase`,
    `existing.route`, `existing.process`, `existing.form` and `existing.manufacture`, each at `PN`. Each is
    `not_applicable`, with the reason "existing equipment (role `context`): the customer provides it". The part
    gets no `intent.*` obligation, because #333 drops the `intent` demand. Its interface, clearance, sweep and
    access obligations come from the interfaces and the steps as before.
  - **A `place` step (FR-020).** `assembly.joint@op:<id>` is `not_applicable`, with a reason that names the
    `retained_by` ids, or the open fact and its reason.
  - **A `bench` step (FR-021).** `assembly.access@op:<id>` is `not_applicable`, with the reason "a bench step
    moves nothing".
  - **A `hold` step that names no tool (FR-026).** `assembly.access@op:<id>` is `not_applicable`. A hold with
    tools gets no row here. The Phase 4 access check gives it the advisory `not_assessed` row or the measurement.
- **Why.**
  - RULE-05 and principle V: nothing is dropped, and every not-applicable row carries its reason.
  - `record/common` already has `not_applicable` in `outcome`, and the obligation id pattern accepts
    `existing.purchase@PN-0001`. So no contract changes.
  - Rows that the record decides never go stale, so a change to the dimension range leaves the purchase rows
    fresh (FR-006).
  - The `existing.` prefix can't collide with a producer family.
- **Alternatives.**
  - A `status` field on `obligation` was rejected. It changes `record/common` and every ledger reader for
    something the assessment can already say.
  - Skipping the obligations, as #333 does, was rejected. Plan §12a and FR-005 say to record them.

## R8. Fingerprints

- **Decision.** Four changes in `evidence/fingerprints.py`:
  - **Existing parts (FR-006).** `existing.dimensions` joins the part's `geometry` values, and its cited
    sources join `source`. A part without `existing` keeps its digest, because the key is absent.
  - **Instructions (FR-027).** `instructions` is removed from every step before the step enters any domain
    value. The step's operations are already in the part values (`fingerprints.py:295`, `:333`). A change to
    the instructions then changes no digest, and only the Phase 4 build guide and assembly sheets, which read
    the record, are stale.
  - **Retaining steps (FR-020).** The members of `op:<place>` include the `part` and `into` of each step its
    `retained_by` names. The `place` step's values include those steps. A change to a retaining joint then makes
    the held part's order and access evidence stale.
  - **Product exports (FR-049).** `("cad.product_exports", {"geometry", "occurrences"})` goes into
    `FAMILY_DOMAINS`, as `cad.glb_step_agreement` has it. A moved product occurrence then makes the row stale.
- **Why.** These are the survey's homes. Each change is local to the existing value builders.
- **Alternatives.** A separate `instructions` domain was rejected. No check reads one, and the build guide is
  rebuilt from the record anyway.

## R9. Units for `hold`

- **Decision.** `assembly.hold_short` compares times through spec 005's `record/units.py` (`to_canonical`,
  `compare`, spec 005 B2). #334's `quantities.py` isn't ported. The schema already refuses an interval with one
  bound (`record/common` `quantity`), which covers #334's refusal.
- **Why.** Spec 005 owns the units behaviour (spec 005 B1 and B2, owner 2026-11-28). A second units table would
  be a copy of a shape and its conversions. The reference-map entry for `quantities.py` points to
  `record/units.py` when the pin moves.
- **Alternatives.** Porting `quantities.py` was rejected: it would be a second units table.

## R10. The BOM quantity rule counts what ships

- **Decision.** `rules/bom.py` `_quantities` compares a PN's BOM quantity with its occurrences that resolve to
  `product` or `kit`. Context and tooling occurrences aren't counted.
- **Why.** FR-048 says the BOM reads the product. On `main`, an existing part placed with an explicit occurrence
  and no BOM row gives `bom.quantity`. SC-006 then can't hold for the test project. #337's `cad-bom` writes no
  row for existing equipment either.
- **Alternatives.** Leaving the rule for the Phase 4 BOM work was rejected, because the record check runs in
  Phase 2. Spec 007's completeness rule (its FR-017) needs the same change. See M1.

## R11. What the exports read in Phase 2

- **Decision.** Phase 2 delivers the resolver only:
  - each occurrence's resolved role, context group, sourcing group and purchased-part class;
  - its group path in the product tree and in the scene tree, as a tuple of nodes, such as
    `(<subassembly id, its title>, "[Purchased]", "[Fasteners]")`. Each node has a stable key, a subassembly's
    id or a reserved group name, and a display label, so a repeated title or a title like `[Made]` stays
    distinct (FR-036). A subassembly marked `final_assembly` keeps its place and gets the label
    `[Final assembly]` (FR-013);
  - its filter category and its stable identity (`PN`, `PN@occurrence`).

  It builds no tree object and no file. The message that carries the trees to a kernel provider belongs to the
  later "Build kernel" spec, which defines it in `contracts/` and refers to this spec's `role`, `context_group`
  and `purchased_class` unions.
- **Why.** FR-034 to FR-048 are acceptance for the Phase 4 build (spec Assumptions). A Phase 2 tree type with
  no reader would be scaffolding. It would also be a copy of a shape that the kernel spec will define across
  the provider boundary (principle II, ADR-0017). The group path keeps the tree rules in one place, so FR-051's
  "same rules as the trees" holds by construction.
- **Alternatives.** A provisional `record/export-structure` contract in Phase 2 was rejected, because it has
  no consumer until Phase 4.

## R12. Migrate rows and the YAML editor

- **Decision.** Nothing is built. Migrate is deprecated (owner decision 003-Q4). The three rows
  (`assembly-bench-sub-build`, `assembly-place-retained-by`, `assembly-install-place`), the kinds design's
  membership rule and the two YAML splices are recorded in the record-migration epic's notes (`bhn-m2vc`), for a
  future apply that copies `hw/` into `design/` and leaves `hw/` untouched (FR-031, FR-032).
- **Outcome (amended 2026-12-21).** Main later registered `assembly-bench-unit` (the conversion),
  `assembly-bench-sub-build` and `assembly-place-retained-by` (refusals) in `record/migrate/rules.py`, with
  `insert_after` and `replace_text` splices, and no `assembly-install-place`. `apply` stays deprecated. FR-031 and
  FR-032 state what shipped. This replaces the decision above that built nothing. Outstanding: a prototype
  `install` step has no row and fails schema validation, so the user writes `place` by hand.
- **Why.** Spec 003 FR-002 forbids writes under `hw/`, and running apply on a copy doesn't change that
  (critique C1). Sealed snapshots still go through the in-memory upgrade (`migrate/sealed.py`), which checks the
  schema, not the validator. So a snapshot with an unretained `place` still reads (FR-019, FR-033). The upgrade
  takes text and opens no path. Out-of-root and symlink refusal is spec 003's path control (`bhn-kumu`).
- **Alternatives.** Building the rows behind the `record-migration` flag was rejected: it is code with no
  supported caller. The phase review applies the conversions by hand on a temporary copy, `install` to `place` included.

## R13. Oracle cases and the pin

- **Decision.**
  - FR-014: the pin's cases from `reference/`, per R6.
  - #333, #334 and #337: their test cases, ported from the merge commits #333 `2ef059f8`, #334 `95999a32` and
    #337 `2e840b64` (FR-057), read from a local clone of the prototype at those revisions. No test fetches or
    runs prototype code. Only reviewed case data is copied, after a licence and privacy check. They are
    rewritten to the plan's rules where the plan diverges:
    - an existing part gets `not_applicable` rows, not no rows (R7);
    - `install` is `place` (ADR-0021);
    - `sourcing.delivered` is the resolved role (R4);
    - the scene file is `scene.step`, not `assembly.step`.
  - The phase document holds the case-to-test inventory: every oracle case, keyed by the pin or the merge
    revision, with the test that holds it. `JointTests` map to their `evidence/joints.py` equivalents.
  - The pin move to `5dcd2c92` isn't a block of this spec. A lead bead moves it after #335 and #341 are ported,
    and this spec supplies the `sourcing.py` and `quantities.py` map entries (lead decision 006-Q1).
- **Why.** ADR-0015 and the survey: each prototype change is its own reviewed step, and the pin moves when the
  last step of the batch is approved.

## R14. The direction-frame warning (FR-028, bead `bhn-ghx`): removed

**Amended 2026-12-14 (owner decision, bead `bhn-65sel`, superseding `bhn-esgte`).** The check is gone: no
`assembly.direction_frame` code, rule or test. A correct model-frame direction and an assembly-frame literal look the
same to the record, so a heuristic on the axes can only guess. IR-220, the Phase 4 access check, replaces it. What
follows is the decision as first made, kept for the record.

- **Decision.** It's a warning with code `assembly.direction_frame`. It fires when all three of these hold:
  - the receiver's resolved placement (its own, composed with its subassemblies') has a rotation;
  - the step's `direction` is parallel to an assembly axis, within 1e-6 of a unit axis;
  - that direction isn't parallel to any of the receiver's axes once the rotation is applied.

  The finding names the step, the receiver and the frame. It uses `warning()` in `record/finding.py`, which spec
  005 B4 also adds. Whichever lands first adds it (M3).
- **Why.** It is the bead's lesson, as FR-028 states it. A warning never blocks (`validate.py` docstring).
- **Alternatives.** An error was rejected. A direction along a rotated receiver's axis can be correct.

## R15. Interference declarations (FR-030)

- **Decision.** `assembly_steps.declared_interference(assembly, inventory)` returns the occurrence pairs whose
  interference a step declares. That's each `heat_set` step's `part` and `into`, resolved to occurrences. A
  `place`, `bench` or `hold` step declares none. The Phase 4 interference check reads the pairs beside the
  interface fits (RULE-39).
- **Why.** FR-030 gives the check its declarations from the record. The rule itself is Phase 4's.

## R16. Flags

- **Decision.** No new flag. This spec builds no migrate row (R12), so it doesn't use `record-migration`.
- **Why.** The new validator findings only fire on records that use the new fields. The only exception is the
  pin's order checks of FR-014. Those are the prototype's behaviour, so they aren't new behaviour that's not
  ready. SC-007 of spec 007 and the lamp-arm check in [quickstart.md](quickstart.md) guard that the public
  record gains no finding.

## R17. The lamp-arm obligations fixture

- **Decision.** `packages/benchhand-core/tests/record/evidence/lamp_arm_obligations.412b5d9.json` gains exactly
  one row, `cad.product_exports@product`. `lamp_arm_acceptance.412b5d9.json` gains its status, which stays open
  because no producer decides it in Phase 2. The tests that compare with them state that one difference and the
  reason (#337, FR-049). Everything else stays byte for byte.
- **Why.** The lamp-arm record has no existing part and no new step kind. So FR-049 is the only change that
  reaches it.

## R18. The stowed kit item (FR-010)

- **Decision.** A `kit` occurrence is stowed when no joint names it as its `parent` or `child` end. The
  resolver's `ResolvedOccurrence` carries the flag, and the Phase 4 joint-bore and connection checks skip a stowed
  item. The collision check, the sweeps and the access plan keep it.
- **Why.** The ledger's FR-010 amendment (tool issue #67, IR-025). Without it a kit tool is stowed where the
  checks pass, not where it is kept. A joint is the record's statement that a part is mounted, so the flag needs
  no new field.
- **Alternatives.** A `stowed` field on the occurrence (bead `bhn-z5p2`'s "placement kind") was rejected: it
  could contradict a joint that mounts the item.

## R19. Tool envelopes (FR-053, FR-054)

- **Decision.** A `tool_access` entry gains `envelope_part`, the part number of a project part, beside the
  existing `envelope` file fact. Validate refuses an unknown part and an entry with both. The cited part joins
  the step's access fingerprint members. The contract descriptions state the frames: an envelope in the operated
  part's model frame at the engaged pose, and `approach` in the receiving part's frame. The prototype's
  `access.py` at `412b5d9` already places envelopes that way, so this states the existing behaviour. The
  resolver gives each envelope's assembly-frame placement, exactly the operated occurrence's composed placement
  at its installed pose, and the Phase 4 access check applies it and reports the placed bounding box. The
  engaged pose and the composed placement are not two transforms. The engaged pose is where the envelope
  geometry is authored relative to the part: the prototype's access fixture models "the tool envelope in the
  screw's frame at the engaged pose". Only the composed placement moves it into the assembly frame, and a
  step's `path` offsets and `approach` don't move it (analyze check N1).
- **Why.** Tool issue #64 (IR-237): a printed tool's envelope needed a byte-exact copy of the tool's STEP and a
  hand-entered digest, which went stale when the tool changed. Tool issue #73 (IR-242): an envelope modelled
  in assembly coordinates landed offset and reported a false collision, because the frame was undocumented.
- **Alternatives.** Reading the tool's placement from a `tooling` occurrence was rejected: a part has zero, one
  or more occurrences, and the engaged pose is the step's, not the occurrence's.

## R20. The size budget (FR-055)

- **Decision.** One setting, a nesting depth of 32, and four fixed count bounds: 5,000 occurrences, 1,000
  subassemblies, 2,000 steps and 10,000 `retained_by` ids (security cut S22; ADR-0026). They are counted from the
  parsed record first. Past any of them, validate gives `assembly.too_large` alone, and the resolver gives no
  result. The counts are fixed constants, because the 4 MiB read cap alone doesn't bound the order walk's or the
  inventory's cost on a shallow record. The nesting walk is iterative, so a deep chain
  can't exhaust the stack. The `kernel.build` helper runs the same check before it calls `dispatch`. The public
  `model.build` and `model.export` tools are still stubs; the Build kernel spec (29) wires them and tests that half in Phase 4.
- **Amended 2026-12-21.** The order walk's `MAX_STEP_STATE` (1,000,000 references) is a second, separate bound.
  It is checked lazily while the order is walked, after the inventory is built, and its message names the
  bound, not the count. Validate reports its error, and evidence fingerprinting runs the same bounded walk. The
  resolver and the `kernel.build` helper (`kernel/build.py`) check only the structural bounds above. Outstanding:
  the tool wiring and enforcing `MAX_STEP_STATE` before dispatch.
- **Why.** Security S2: a valid record with thousands of nested groups makes the path and build-state work grow
  faster than the record, and truncating a tool result later doesn't bound it. The depth limit is more than
  the nesting of any synthetic fixture. The count settings were retired, and the numbers kept as fixed bounds, because the file's
  read bound alone doesn't limit the work they bound.
- **Alternatives.** A time budget was rejected, because the result would depend on the machine.

## R21. Tunable limits (ADR-0024)

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): the nesting depth is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `assembly` table in `benchhand.toml`. Its
  default is unchanged. Its ceiling follows ADR-0024's starting rule, 256 for a nesting depth.
- **Precedence.** `assembly.max_depth` follows the general settings precedence in spec 009 (FR-071, FR-072,
  FR-074): a project's file and `--limit` may raise or lower it within its ceiling. The counts of occurrences,
  subassemblies, steps and `retained_by` ids are not settings. They are fixed bounds in `record/rules/assembly.py`
  (security cut S22; ADR-0026): 5,000 occurrences, 1,000 subassemblies, 2,000 steps and 10,000 `retained_by` ids.

  | Name | Default | Ceiling | Source |
  | --- | --- | --- | --- |
  | `assembly.max_depth` | 32 | 256 | FR-055, R20 |

- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
