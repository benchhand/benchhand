<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Assembly structure and steps

**Feature Branch**: `specs/006-assembly-structure`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Platform spec 21 of the owner's list, Assembly structure and steps. It covers the
capabilities `existing-equipment`, `assembly-steps-and-coupons` (steps only) and `product-scene-structure`:
the record's assembly structure, occurrence roles, subassemblies, the assembly steps of ADR-0021, and the
structure of the exported `product.step` and `scene.step`."

The record's assembly says what is placed, who provides it and in which order it goes together. At `bb817137`
it can't say what ships. In the prototype the only assembly a build wrote was the check scene, which held customer
equipment, fitting tools and loose items beside the product (IR-227). Customer equipment needed a supplier
and an order code (IR-003), and a loose kit item had to be installed (IR-025). A washer had to be a joint
(IR-007), and a subassembly built on the bench couldn't be recorded (IR-005).

This spec gives each occurrence a role, adds the step kinds of ADR-0021, and states the owner's product and
scene trees of 2026-11-28 as observable results of an export. How a kernel writes the STEP file belongs to the
later "Build kernel" spec. How the viewer shows it belongs to the later viewer spec.

Actors:

- **The user** records which equipment is theirs, what ships loose, and how the product goes together.
- **The agent** writes the record and reads the findings and the exported files.
- **The checks** (interference, access, motion and sweeps) read the scene.
- **The release, the BOM and the build guide** read what ships.

## Clarifications

### Session 2026-11-28

- Q: Is a kit item a made or bought part, or an existing one, and is it in the BOM? → A: A kit item is a
  made or bought part, listed in the BOM in a kit section. An existing part can't be in the kit. (FR-003,
  FR-039.)
- Q: How does the record state the product tree's subassemblies and `[Final assembly]`? → A: The product
  tree's subassemblies are the record's subassemblies. A bench build names the subassembly it builds, and at
  most one subassembly is marked as the final assembly. (FR-013, FR-021.)
- Q: Where do the purchased-part class and the context group come from? → A: Two optional fields, set in
  this spec: the purchased-part class and the context group. A bought part with no class goes under
  `[Other]`. An existing part defaults to `[Existing]`, and any other context part to `[Reference]`. (FR-037,
  FR-042.)
- Q: Which parts of the covered capabilities does this spec leave to others? → A: Test coupons move to the
  validation and evidence work, and the cylindrical joint (IR-136) moves to the joints and motion work.
  `make_buy: existing` stays here. (Out of scope.)
- Q: Which CAD tools do the hidden-flag import tests cover, and how? → A: FreeCAD, Fusion and Onshape.
  FreeCAD is an automated end-to-end test. Fusion and Onshape are checked by hand at each phase review and
  recorded in the phase document. Onshape could later be automated through its API. (FR-046.)

### Session 2026-11-28 (plan alignment)

- The lead's decision 005-Q1 (each owning spec declares its tools' descriptors) and the plan's reading of
  spec 007 change two dependency lines under Assumptions: spec 011 owns the descriptor shape, not every
  descriptor, and the obligation `not_applicable` outcome is `record/common`'s, not spec 007's verification-row
  result. No FR changes.

### Session 2026-11-28 (analyze)

The analyze step applied the critique (C1 to C9), the security review (S1 to S5), the task review (T1 to T11)
and the cross-spec ledger. The lead and owner decisions it applies are settled:

- Migrate is deprecated (owner 003-Q4). FR-031 and FR-032 become a recorded follow-up, User Story 7 and SC-006
  become read-only, and nothing writes under `hw/`. (Superseded in part on 2026-12-21, below.)
- FR-010 gains the stowed-kit exemption (ledger, IR-025, tool issue #67).
- FR-053 and FR-054 are new, from tool issues #64 and #73 (IR-237, IR-242): a tool envelope that cites a project
  part, and the frame an envelope is placed in.
- FR-055 to FR-057 are new: the size budget (S2), inert authored text (S3) and the provenance of ported cases
  (S5). FR-013 and FR-036 now place the `[Final assembly]` node and key subassembly nodes by id (C3).
- FR-051 states the settled category table (006-Q2).

### Session 2026-12-21 (alignment with main)

This session describes what `main` does. Each item below separates the shipped behaviour from the work still
outstanding, and the FRs it changes say the same.

- **Step fields (FR-008, FR-016, FR-025).** Shipped: the contract allows `consumables`, `verify_joint` and
  `inspection` on both `place` and `hold`, and an existing occurrence as the `part` of a `hold` gives
  `existing.equipment_operated`. These relax the field lists first written for FR-016 and FR-025.
- **Migration (FR-031, FR-032, User Story 7, SC-006).** Shipped: the rows `assembly-bench-unit`,
  `assembly-bench-sub-build` and `assembly-place-retained-by`, and the splices `insert_after` and `replace_text`.
  They replace the commitment of 2026-11-28 to record three rows and two splices without building them.
  Outstanding: `apply` and `resume` stay refused (`migrate.deprecated`), no row `assembly-install-place` exists,
  and no splice puts a flow sequence where a scalar was. A prototype `install` step is written as `place` by hand.
- **Joint tree (FR-058).** Shipped: the suppression order of `assembly.joint_tree` (a refused inventory, a joint
  end that resolves to no occurrence, a joint that is its own parent, a second parent) is stated as the validator
  gives it.
- **Limits (FR-055).** Shipped: validate and the resolver refuse the structural bounds (counts and nesting) before
  any inventory is built, and the `kernel.build` helper (`prepare` in `kernel/build.py`) runs the same structural
  check and refuses before it calls `dispatch`. Shipped in the order walk: `MAX_STEP_STATE`, which stops the walk
  while the order is validated, after the inventory is built. Validate reports that refusal as the one
  `assembly.too_large` error (`validator_findings`), and evidence fingerprinting runs the same bounded walk and
  treats its refusal as no order state, without an order finding. Outstanding: the tool wiring (`model.build` and
  `model.export` are still stubs) and the enforcement of `MAX_STEP_STATE` before dispatch, since the helper
  doesn't run the order walk.
- **Build kernel ownership (Assumptions).** The kernel's share narrows to what spec 016 FR-021 gives it (PR #794),
  and the other file content moves to the owners the Assumptions name. Outstanding: those owners' producers, and
  `[Construction]`, which has no owner.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Customer equipment and loose items get a role instead of a purchase (Priority: P1)

The user records the customer's equipment as `existing`, with the dimension range they know. The agent places
it in the assembly. It needs no supplier and no order code, and nobody is asked to buy it. A fitting tool is
placed as `tooling`, and a loose item that ships beside the product is placed as `kit`. Every one of them takes
part in the checks.

**Why this priority**: Without roles the record can't tell what ships. The product export, the BOM and the
release all depend on it (IR-003, IR-025, RULE-01).

**Independent Test**: Validate a synthetic record that has one existing part, one tooling occurrence and one
kit occurrence beside its product parts. Check each resolved role, the findings and the obligations the
evidence generator writes.

**Acceptance Scenarios**:

1. **Given** a part with `make_buy: existing`, a dimension range with its basis and its sources, **When**
   validate runs, **Then** it passes with no supplier, procurement, manufacture or intent.
2. **Given** that existing part with a `supplier`, **When** validate runs, **Then** it is refused.
3. **Given** an occurrence of the existing part with no role, **When** the role is resolved, **Then** it is
   `context`. An occurrence of a made part with no role resolves to `product`.
4. **Given** an occurrence of the existing part with `role: product`, **When** validate runs, **Then** it
   gives `assembly.role_conflict`.
5. **Given** the existing part, **When** obligations are generated, **Then** its purchase, route, process,
   form and manufacture obligations are `not_applicable` with the role as the reason, and its interface,
   clearance, sweep and access obligations stay.
6. **Given** a change to the existing part's dimension range, **When** staleness is computed, **Then** its
   geometry, interface and clearance evidence is stale and its purchase evidence is not.

---

### User Story 2 - A part placed without a joint names what holds it (Priority: P1)

A washer, a sleeve or a located ring goes in place and is held by a later joint. The agent records it as a
`place` step that names its retaining steps. It gets no joint obligation of its own, and the retaining joint's
evidence covers it.

**Why this priority**: Under the prototype's rules every installing step was a joint, so 22 joint obligations
in the test project could never pass (plan §12b, IR-007).

**Independent Test**: Validate synthetic records with `place` steps: delivered with and without
`retained_by`, retained by a later joint, by an earlier one and by a non-joining step, and a placed context
part with no `retained_by`. Then change the retaining joint and compute staleness.

**Acceptance Scenarios**:

1. **Given** a `place` of a product part with no `retained_by`, **When** validate runs, **Then** it gives
   `assembly.place_unretained`.
2. **Given** a `place` whose `retained_by` names a later `fasten` step in the same build, **When** validate
   runs, **Then** there is no finding, and its joint obligation is `not_applicable` with a reason that names
   the retaining step.
3. **Given** a `retained_by` that names an earlier step, a step of another build or an `inspect` step,
   **When** validate runs, **Then** it gives `assembly.retained_by_not_joining`. A name that matches no step
   gives `assembly.retained_by_unknown`.
4. **Given** a `place` of a context part with no `retained_by`, **When** validate runs, **Then** there is no
   finding.
5. **Given** a retaining joint that changes, **When** staleness is computed, **Then** the evidence of the parts
   it holds is stale too.

---

### User Story 3 - The release ships only the product, in the owner's tree (Priority: P1)

A build writes two files. `product.step` holds what ships: the built subassemblies, `[Made]` then `[Purchased]`
in each, `[Final assembly]` and the kit. `scene.step` holds everything, for the checks, and is never released.

**Why this priority**: This is the owner's decision of 2026-11-28 and constitution VII. Without it there is no
product export to release (IR-227).

**Independent Test**: Export a synthetic assembly with two subassemblies, one nested subassembly, a part that
joins them, a context part, a tool and a kit item. Read both files back and compare their trees with the
owner's structure.

**Acceptance Scenarios**:

1. **Given** that assembly, **When** it is exported, **Then** `product.step` holds the product and kit
   occurrences and no context or tooling occurrence, and `scene.step` holds every occurrence.
2. **Given** a subassembly with no bought part, **When** it is exported, **Then** it still holds an empty
   `[Purchased]` group after its `[Made]` group.
3. **Given** a bought screw placed eight times, **When** it is exported, **Then** one definition named with
   its part number, name and revision is placed eight times under `[Purchased]`, `[Fasteners]`.
4. **Given** the product tree, **When** its group nodes are read, **Then** each has a bracketed name, no part
   number and no BOM line.
5. **Given** a product file that contains a context or tooling part, **When** the release runs, **Then** it
   refuses the release.

---

### User Story 4 - A subassembly built on the bench is recorded as its own build (Priority: P2)

Some units are built on the bench and then joined as one. The agent opens each with a `bench` step that names
its base, marks the unit's steps with its `sub_build`, and installs the finished unit with a `place` or a
joining step. A glue or cure dwell is a `hold` step with its duration, fixture and orientation.

**Why this priority**: The test project builds several units this way and can't migrate until the record can say so
(IR-005, ADR-0021).

**Independent Test**: Validate synthetic records with one bench unit installed by `place`, one installed by
`fasten`, an unfinished unit, a unit installed twice, a second `bench` for one unit, and `hold` steps with and
without a datasheet-sourced cure.

**Acceptance Scenarios**:

1. **Given** a `bench` step that is first in its sub-build, then the unit's steps, then a `place` of the
   sub-build id that a later `fasten` retains, **When** validate runs, **Then** there is no finding.
2. **Given** two `bench` steps for one sub-build, or a `bench` that isn't first in its build, **When** validate
   runs, **Then** it gives `assembly.bench_misplaced`.
3. **Given** a sub-build that no step installs, **When** validate runs, **Then** it gives
   `assembly.sub_build_not_installed`.
4. **Given** a `hold` with a cure temperature that has no datasheet source, **When** validate runs, **Then**
   it gives `assembly.cure_unsourced`.
5. **Given** an existing part as the `part` of a `bench` step or of a joining step, **When** validate runs,
   **Then** it gives `existing.installed`.

---

### User Story 5 - What is hidden opens hidden, and a failing check shows its cause (Priority: P2)

The user opens either file in a CAD tool and sees the product and the equipment it mounts to. Tooling,
envelopes, poses, joints, findings and construction start hidden. Sections are saved views, not cut bodies.
When a check fails, its finding can turn on the envelope, joint or pose that caused it.

**Why this priority**: The scene holds far more than the product. Opened as written, it hides the product
behind tools and envelopes.

**Independent Test**: Export the synthetic assembly of User Story 3 with one blocking interference finding and
one motion envelope. Read each item's visibility, the saved views and the finding's links.

**Acceptance Scenarios**:

1. **Given** the exported scene, **When** it is read back, **Then** the product's `[Made]` and `[Purchased]`,
   `[Mounting]` and `[Existing]` are visible, and the kit, `[Tooling]`, `[Envelopes]`, `[Reference]`,
   `[Neighbours]`, `[Joints]`, `[Poses]`, `[Findings]` and `[Construction]` are hidden.
2. **Given** a section that the review asks for, **When** it is exported, **Then** it is a named saved view
   with a clipping plane, and neither file holds a cut body.
3. **Given** the blocking interference finding, **When** its `[Findings]` item is read, **Then** it names the
   finding and the envelope, joint or pose involved.
4. **Given** both files, **When** FreeCAD imports them, **Then** the hidden items each file holds open hidden,
   and the product file holds none of the scene-only groups.

---

### User Story 6 - A single part follows the same structure (Priority: P2)

A printed part with heat-set inserts exports with the same groups, scaled down: its body with `[Made]` for
the inserts it owns, `[Purchased]` for its installed hardware, and a scene with its context, insert tool,
print-bed and tool-access envelopes, findings and construction.

**Why this priority**: The owner: "This should also apply to the individual parts as well as the assembly (all
of the above)."

**Independent Test**: Export one synthetic printed part with two heat-set inserts and a print-bed envelope.
Compare its two trees with an assembly export.

**Acceptance Scenarios**:

1. **Given** the part exported with its inserts, **When** it is read back, **Then** the inserts are under
   `[Purchased]`, `[Inserts]`.
2. **Given** the part's scene, **When** it is read back, **Then** the insert tool is under `[Tooling]`, the
   print-bed volume is under `[Envelopes]`, and both are hidden.
3. **Given** an assembly built twice from an unchanged record, **When** both are read back, **Then** each
   part and occurrence has the same identity in both builds and in every file, and each occurrence maps to
   exactly one filter category.

---

### User Story 7 - The test project's assembly forms are covered for a future migrate (Priority: P3)

The test project uses `bench` steps without `sub_build`, `retained_by` as one id, and the prototype's
`install`. Migrate is deprecated (owner decision 003-Q4), so `apply` and `resume` refuse. Main registers the
conversion `assembly-bench-unit` and the refusal rows `assembly-bench-sub-build` and `assembly-place-retained-by`
(FR-031), and no row covers `install`: a literal `install` fails schema validation until the user writes it as
`place`. The rows are for a future apply that copies `hw/` into `design/` and leaves `hw/` untouched. Sealed snapshots still
read, and a copy of the record validates after the documented hand edits.

**Why this priority**: The test project's record can't validate until one design covers every form (ADR-0021),
and a future apply needs the conversions written down.

**Independent Test**: Read every sealed snapshot fixture after the contract bumps, and check that
`record/migrate/rules.py` registers the three rows.

**Acceptance Scenarios**:

1. **Given** a sealed assembly written before `retained_by` existed, with a `place` step and no `retained_by`,
   **When** it is read through the in-memory upgrade, **Then** it reads with no error and its bytes don't change.
   *Amended 2026-12-21 (owner, bead `bhn-g4zs0`): the evidence reader no longer reads a prototype snapshot through the in-memory upgrade; it refuses one with `evidence.prototype_sealed`, which refuses the acceptance too, so `evidence.assess`, `evidence.digest` and the evidence anchor form no digest over one. This scenario holds for the kept rule (`migrate.sealed`) run directly, not for a read.*
2. **Given** a copy of a record whose bench step opens a unit installed into another open unit, **When**
   `assembly-bench-unit` runs on it, **Then** it refuses with `migrate.sub_build_nested`, and a unit key that
   another subassembly or unit has gives `migrate.sub_build_id_taken`.
3. **Given** the package source, **When** it is searched for the three row ids, **Then** `record/migrate/rules.py`
   registers `assembly-bench-sub-build` and `assembly-place-retained-by` as refusal rows only: each returns its file
   unchanged and reports `migrate.bench_sub_build` or `migrate.retained_by_scalar`, one finding per step. The bench
   conversion is the separate row `assembly-bench-unit`, and no row `assembly-install-place` exists.

---

### User Story 8 - Written step guidance is kept without becoming a fact (Priority: P3)

The user writes guidance for a step ("hold the collar while tightening"). The build guide and the assembly
sheets print it. No check reads it, so it can't stand in for a fact. A step's direction is read in the
receiving part's model frame. The record doesn't check which frame a direction was written in: IR-220's access
check does (FR-028, amended 2026-12-14).

**Why this priority**: The test project has written guidance for its steps and nowhere to keep it (IR-006).
A direction in the wrong frame failed most fastens at access (bead `bhn-ghx`); the access check now catches it.

**Independent Test**: Validate a record whose steps carry `instructions`, then change only the instructions
and compute staleness. Validate a step whose receiver is rotated and whose direction is an assembly axis, and see no
finding.

**Acceptance Scenarios**:

1. **Given** a step with `instructions: ["hold the collar"]`, **When** validate runs, **Then** there is no
   finding. An empty list or a blank string is refused.
2. **Given** a change to a step's instructions only, **When** staleness is computed, **Then** only the build
   guide is stale.
3. **Given** a receiver placed with a rotation and a step whose direction is an assembly axis but not a
   receiver axis, **When** validate runs, **Then** there is no finding (FR-028, amended 2026-12-14).

---

### Edge Cases

- A part used as product in one assembly and as a jig in another: the occurrence's own `role: tooling` wins
  over the part's default.
- A subassembly with a role: its occurrences take it unless they state their own.
- An existing part moved by the customer: it is the `part` of a `disassemble`, then of a `place` later in the
  same build. A `place` with no earlier `disassemble` gives `assembly.installed_twice`.
- An existing part is never the base of the main build or of a sub-build.
- A `place` that cites an interface: the placed part must be one end of that interface.
- A `retained_by` written as an open fact (`unknown` or `not_applicable` with a reason) satisfies the
  requirement and stays visible as an open fact.
- A step inside a sub-build is retained before its unit is installed.
- A hold time that is not a positive time stays `unknown`. A quantity interval with one bound is refused.
- A `[Purchased]` group with no part of a class: that subgroup is left out. `[Made]` and `[Purchased]` are
  never left out.
- A kit with no items: the kit node is left out of the product tree.
- A sealed snapshot written before `retained_by` existed still reads, because the schema never requires it.
- A product export where a moved product occurrence changes the placements: the product-export evidence is
  stale.
- A variant or size class is its own project (RULE-06), so one product tree never holds two.
- A kit tool stowed on a bracket, with no joint: it skips the joint-bore and connection checks and stays in the
  collision check, the sweeps and the access plan. A kit item that a joint mounts takes every check.
- A subassembly marked `final_assembly` that has a parent or children: its node is labelled `[Final assembly]`
  where the record nests it. Its children stay under it, and no member's placement changes.
- Two subassemblies with one title, or a title such as `[Made]`: their nodes stay distinct, because a node is
  keyed by the subassembly's id.
- A pushing tool that is itself a project part: its `tool_access` entry cites the part, and rebuilding the tool
  changes the envelope the access check reads with no record edit.
- A record past the size budget: validate refuses it with one finding before it builds the inventory, and no
  reader gets a partial result.

## Requirements *(mandatory)*

### Functional Requirements

**Occurrence roles and existing equipment**

- **FR-001**: An occurrence and a subassembly MUST each accept an optional `role`: `product`, `context`,
  `tooling` or `kit`. (Source: plan §12a; ADR-0021 §8; IR-025, owner decision 2026-11-27.)
- **FR-002**: An occurrence's role MUST resolve in this order: its own `role`, then its subassembly's, then
  the default from its part, where `existing` gives `context` and any other `make_buy` gives `product`. Every
  reader MUST get the same resolved role. (Source: `docs/phases/phase-2-assembly-kinds.md`, "the kinds design",
  D6, accepted by ADR-0021.)
- **FR-003**: Validate MUST refuse an occurrence of an `existing` part whose role resolves to `product` or
  `kit`, with `assembly.role_conflict`. A kit item is a `make` or `buy` part. (Source: the kinds design D6;
  owner clarification 2026-11-28, kit items.)
- **FR-004**: A part MUST accept `make_buy: existing`. An existing part MUST carry a dimension range with its
  basis (`measured`, `standard`, `user_declared` or `assumed`) and its sources. It MUST NOT carry `supplier`,
  `procurement`, `manufacture` or `intent`. (Source: prototype #333; plan §12a; RULE-01; IR-003.)
- **FR-005**: For an existing part, the evidence generator MUST record the purchase, route, process, form and
  manufacture obligations as `not_applicable` with the role as the reason. The interface, clearance, sweep
  and access obligations MUST stay. (Source: plan §12a; RULE-01; RULE-36; port survey #333, "Divergence from
  the plan".)
- **FR-006**: A change to an existing part's dimension range MUST make its geometry, interface and clearance
  evidence stale and leave its purchase evidence fresh. Its cited sources MUST join the `source` fingerprint
  domain. A part without `existing` MUST keep its fingerprint. (Source: plan §12a; port survey #333,
  `impact.py`.)
- **FR-007**: An existing occurrence MUST be present from the start of every build and MUST NOT be the base
  of a build or a member of a sub-build. (Source: ADR-0021 §7; prototype #333 and #334.)
- **FR-008**: An existing occurrence MAY be the `part` of a `place` or a `disassemble` only. A `place` of it
  MUST come after a `disassemble` of it in the same build, or validate gives `assembly.installed_twice`. As
  the `part` of a joining kind, `close` or `bench`, it gives `existing.installed`. As the `part` of an `adjust`, `inspect` or
  `hold` step, an existing occurrence gives `existing.equipment_operated` (lead ruling 2026-12-04, bhn-jv5p).
  (Source: ADR-0021 §7; the kinds design D4, owner question 1.)
- **FR-009**: The `existing.interface_missing` guard of prototype #333 MUST be ported with its tests as cases,
  resolving `@occurrence` references through the assembly inventory. (Source: port survey #333.)
- **FR-010**: Context, tooling and kit occurrences MUST take part in the collision check, the sweeps and the access
  plan like product occurrences. A stowed `kit` occurrence, one that no joint names as an end, MUST be exempt from
  the joint-bore and connection checks, because it is kept, not mounted. A `kit` occurrence that a joint names is
  mounted and takes every check. The resolver MUST say whether each occurrence is a stowed kit item, and the Phase
  4 checks read that. (Source: IR-025; plan §12a; ledger amendment, tool issue #67; bead `bhn-z5p2`.)

**Subassemblies**

- **FR-011**: The record MUST be able to nest a subassembly in another. Validate MUST refuse a nesting that
  names an unknown subassembly or makes a cycle. Validate MUST also refuse a subassembly id defined twice: each
  repeat gets `assembly.subassembly_duplicate` and the inventory is refused. (Source: owner decision
  2026-11-28, product tree item 1.)
- **FR-012**: A subassembly MUST accept its own placement, applied to every member by the pose and the
  static checks. (Source: IR-029, deferred to this capability by `docs/specs/record-validation.md`.)
- **FR-013**: The product tree's subassemblies MUST be the record's subassemblies. At most one subassembly MAY
  be marked as the final assembly, and its occurrences form `[Final assembly]`, the parts that join
  subassemblies. Validate MUST refuse a second subassembly marked as the final assembly. Nothing derives that
  membership, and every occurrence still belongs to exactly one subassembly. The marked subassembly's node is
  labelled `[Final assembly]` where the record nests it: its parent, its child subassemblies and its members'
  composed placements stay as they are, and its children stay nested under it. (Source: owner decision
  2026-11-28, product tree item 3; owner clarification 2026-11-28, subassemblies; the kinds design D3; critique
  C3.)

**Assembly steps**

- **FR-014**: Before the new kinds land, the prototype's order checks at the pin (`assembly_operations.py`)
  MUST be ported unchanged, against the prototype's `test_assembly_operations.py` cases at `412b5d9`.
  (Source: ADR-0021 Consequences; the kinds design, Port order step 7.)
- **FR-015**: A step MUST take one of 13 kinds: `press_fit`, `heat_set`, `retaining_ring`, `insert`,
  `fasten`, `join`, `close`, `adjust`, `inspect`, `disassemble`, `place`, `bench` and `hold`. The joining
  kinds are `press_fit`, `heat_set`, `retaining_ring`, `insert`, `fasten` and `join`. (Source: ADR-0021 §1.)
- **FR-016**: A `place` step MUST install its `part` without a joint. It requires `into`, `direction` and
  `acceptance`, and allows `interface`, `path`, `retained_by`, `sub_build`, `tools`, `tool_access`,
  `consumables`, `verify_joint`, `inspection`, `predecessors` and `instructions`. It MUST NOT carry `edge_distance`, `engagement`, `torque`, `retention`,
  `closes` or the `hold` fields. An interface it cites MUST have the placed part at one end. When the interface id repeats, the check reads the first entry of that id, and the sequence digest that every step's `assembly.order` row holds takes that entry's `from`, `to` and `pair` and nothing else of it. For that digest a description-only edit leaves it unchanged, and an edit of an end or the pair, or an earlier entry of the same id with other ends, changes it; an earlier entry identical in its ends changes nothing. The digest is not the only input: when an end of the cited interface names an occurrence a step operates, that occurrence's inputs hash the interface whole, so any edit of it stales the row. (Source: ADR-0021
  §2; the kinds design, "Per kind: place".)
- **FR-017**: `retained_by` MUST be a list of at least one unique step id, or an open fact (`unknown` with a
  reason, or `not_applicable` with a reason and an optional decision). It MUST be allowed on `place` only.
  (Source: ADR-0021 §3; the kinds design D5.)
- **FR-018**: Each `retained_by` id MUST name a joining step of the same build that comes later in record
  order. A step in a sub-build MUST be retained before its unit is installed. An id that names no step gives
  `assembly.retained_by_unknown`, and any other breach gives `assembly.retained_by_not_joining`. (Source:
  the kinds design D5 and Findings.)
- **FR-019**: Validate MUST require `retained_by` on a `place` whose part resolves to `product`, and on a
  `place` of a sub-build unit, with `assembly.place_unretained`. It MUST NOT require it for `context`,
  `tooling` or `kit`. The schema MUST NOT require it, so sealed snapshots stay readable. (Source: ADR-0021 §3,
  owner question 3.)
- **FR-020**: A `place` step's joint obligation MUST be `not_applicable`, with a reason in one of three forms:
  the known retaining step ids when `retained_by` is a list; the open fact and its authored reason when
  `retained_by` is `unknown` or `not_applicable`, so the open fact stays visible; or an exempt placement (a
  `context`, `tooling` or `kit` part) with no retainer. A retaining joining step's `assembly.joint` coverage MUST
  name the parts it holds, and only an id that FR-018 accepts counts: an open fact or an invalid id gives no
  coverage. A change to a retaining joint MUST make the held parts' evidence stale. (Source: plan §12b; IR-007;
  plan Phase 2, "placed parts `not_applicable` with a reason"; critique C5.)
- **FR-021**: A `bench` step MUST open a sub-build and name its base as `part`. It requires `sub_build` and
  allows `fixture`, `orientation` and `instructions` only. Each sub-build MUST have at most one `bench`, it
  MUST be the first step of that sub-build in record order, its part MUST NOT be installed in that build, and
  its part MUST resolve to `product`. A breach gives `assembly.bench_misplaced`. Its `sub_build` MUST be the id
  of the record subassembly the unit builds, or validate gives `assembly.bench_subassembly_unknown`. Its
  access obligation MUST be `not_applicable` with the reason "a bench step moves nothing". (Source:
  ADR-0021 §4; the kinds design D2 and "Per kind: bench"; owner clarification 2026-11-28, subassemblies.)
- **FR-022**: The main build MUST keep the pin's inferred base. (Source: ADR-0021 §4.)
- **FR-023**: Every step of a unit MUST carry its `sub_build` key (`^[a-z][a-z0-9_-]*$`). Validate MUST give
  #334's findings: `assembly.sub_build_unfinished`, `assembly.sub_build_shared`, `assembly.sub_build_unknown`,
  `assembly.sub_build_not_installed`, `assembly.installed_twice`, `assembly.closed_before_install` and
  `assembly.never_installed` per build. A unit MUST NOT be installed into another open sub-build. (Source:
  ADR-0021 §4; prototype #334; the kinds design D3.)
- **FR-024**: A sub-build id MAY be the `part` of `place` and of the joining kinds only, or validate gives
  `assembly.sub_build_part_kind`. When it is the `part` of a joining step, the joint's part end MUST be the
  sub-build's base occurrence, or validate gives `assembly.sub_build_joint_end`. A unit MUST NOT be installed when its
  base occurrence isn't in place in the sub-build at its install, or validate gives `assembly.sub_build_base_absent`.
  Validate judges only the unit's first install, because a repeat install is `assembly.installed_twice`. It leaves an
  existing base to `existing.base`. A step MUST NOT disassemble an installed unit's base while another occurrence its
  install moved is still in place, or validate gives `assembly.sub_build_base_removed` (lead ruling 2026-12-04,
  bhn-gh8m). (Source: ADR-0021 §2;
  the kinds design D1, owner question 2.)
- **FR-025**: A `hold` step MUST carry `duration`, `fixture` and `orientation`, and MAY carry
  `cure: {time, temperature}`, and the shared `consumables`, `verify_joint` and `inspection` that the contract
  accepts on `place` too. It MUST NOT carry `into`, `direction`, `path`, `edge_distance` or
  `retained_by`. A cure figure MUST count only as a known fact with a datasheet source, or validate gives
  `assembly.cure_unsourced`. Validate MUST give #334's `assembly.hold_short` in #334's cases. A known duration
  in a unit that isn't a time unit MUST be refused, as spec 005 refuses a quantity of the wrong dimension, and
  so MUST a known cure figure that isn't a quantity of its dimension, an unlisted unit, a value that isn't a
  finite number and a quantity interval with one bound. A refused figure fails closed and never stays `unknown`.
  A duration that is an open fact, or a time that isn't positive (zero, negative, or an interval from zero or
  below), MUST leave the hold `unknown` and is not refused. (Source: ADR-0021 §5; prototype #334; lead ruling
  on the verify of `bhn-mol-lrc`.)
- **FR-026**: A `hold` step MUST have an `assembly.access` obligation. It MUST be `not_applicable` when the hold
  names no tool, and stays open for the access check when it names one. An uncited tool MUST give a
  `not_assessed` advisory row, and a cited tool envelope MUST be measured. (Source: prototype #334; the kinds
  design "Per kind: hold". The advisory row and the measurement are the access check's, Phase 4, spec 31.)
- **FR-027**: Every kind MUST accept an optional `instructions` list of non-blank strings, at least one. No
  check MUST read it. A change to it MUST make only the build guide and the assembly sheets stale: no fingerprint
  domain of a check changes (Phase 2), and the documentation-set spec (spec 37) marks the guide and the sheets for
  rebuilding (Phase 4). (Source: ADR-0021 §6, owner question 7; IR-006; critique C6.)
- **FR-028**: The assembly contract MUST state that a step's `direction` and `path` are in the receiving
  part's model frame. Validate gives no finding on a direction's frame: the `assembly.direction_frame` warning
  is gone (owner decision 2026-12-14, bead `bhn-65sel`, superseding `bhn-esgte`). A correct model-frame
  direction and an assembly-frame literal look the same to the record, so a check on the axes could only guess.
  IR-220, the Phase 4 access check, replaces it: it takes a fasten's direction into the assembly frame and tests it against the joint axis.
  (Source: bead `bhn-ghx`, prototype bead `benchhand-s9rx`; amended 2026-12-14.)
- **FR-029**: The evidence generator MUST write `assembly.order` and `assembly.access` for every step and
  `assembly.joint` for every joining step, with the `not_applicable` rows of FR-020, FR-021 and FR-026. The order row's sequence digest selects
  the first interface entry of each id a `place` step cites (FR-016) and takes its `from`, `to` and `pair`. The access row
  of a unit install selects the unit's base as the access check resolves it (a bench `part` that is an
  `@occurrence` reference or a part number placed exactly once; any other bare id gives no base), so a change in
  how that base resolves stales the row, even
  when the bench step and the build's `base` are unchanged.
  (Source: `evidence/obligations.py` at `bb817137`; plan Phase 2.)
- **FR-030**: A step MUST declare interference only as a `heat_set` on exactly its occurrence pair. A
  `place`, `bench` or `hold` declares none, and a placed part's fit comes from the interface it cites. (Source:
  RULE-39 and `docs/design/edit-loop-performance.md`, "Interference rule"; the kinds design D10.)

**Migration and contract versions**

- **FR-031**: Migrate is deprecated (owner decision 003-Q4): `apply` and `resume` refuse with
  `migrate.deprecated` and read nothing. The assembly forms are still covered by three rows that main registers in
  `record/migrate/rules.py`, for a future apply that copies `hw/` into `design/` and leaves `hw/` untouched:
  - `assembly-bench-unit` is the conversion. It adds `sub_build` to each `bench` step and to every step of its unit,
    keys the unit to a subassembly that holds exactly its members or writes a child subassembly that takes them,
    and sets the install step's `part` to the key, by the membership rule of the kinds design. It refuses with
    `migrate.sub_build_nested`, `migrate.sub_build_id_taken` and its other `migrate.sub_build_*` findings.
  - `assembly-bench-sub-build` is a refusal row that runs only when `assembly-bench-unit` did not refuse the file:
    the dispatcher skips it after a conversion refusal, and that refusal speaks for it. A `bench` step with no
    `sub_build` that `assembly-bench-unit` leaves as it is gives `migrate.bench_sub_build`, one finding per step,
    and the file stays unchanged.
  - `assembly-place-retained-by` is a refusal row for a `place` step only. A `place` step whose `retained_by` is
    one step id gives `migrate.retained_by_scalar`, one finding per step, until the user writes it as a list. A
    step of another kind is not read, and the file stays unchanged.

  No row `assembly-install-place` exists. The prototype's `install` kind is not one of the 13 kinds, so a literal
  `install` step fails schema validation, and no row rewrites it. The user writes `kind: place` by hand. Only after
  that edit can validate report `assembly.place_unretained` for an unretained unit; the finding doesn't replace the
  edit. The rows are listed in `docs/contract/record-migration.md`. (Source: ADR-0021 §9; owner decision
  003-Q4; critique C1; `record/migrate/rules.py`.)
- **FR-032**: The YAML editor splices that main has are `insert_after`, which adds a key to a mapping (`sub_build`
  after `kind` in each step of a unit), and `replace_text`, which replaces a scalar's text (the installing step's
  `part` becomes the key), both in `record/migrate/yaml_edit.py`. The splice that would put a flow sequence where a
  scalar was is not built, because `assembly-place-retained-by` refuses and edits nothing. (Source: ADR-0021 §9;
  owner decision 003-Q4.)
- **FR-033**: Each contract change MUST be an additive minor bump under `docs/contract/versioning.md`, and
  never a major bump. A patch bump for a change that accepts the same instances, such as B4's `flow/flow`
  0.2.1, whose `NonblankText` became a bare `$ref` to `record/common`'s `nonblank_text`, meets this rule and
  is in scope. Every sealed snapshot of the fixtures MUST still read, with its bytes unchanged. The sealed read
  MUST stay a transformation of supplied text, opening no path itself. Out-of-root and symlink refusal is spec
  003's storage path control (bead `bhn-kumu`), which every legacy read goes through. (Source: constitution II;
  ADR-0021 Consequences; security S4; lead ruling on the verify of `bhn-mol-lrc`.)

**The product and scene exports**

These are observable results of an export. The "Build kernel" spec owns how a kernel writes them.

- **FR-034**: Every exported model MUST produce a product file (`product.step`) and a scene file
  (`scene.step`), both STEP AP242, with GLB files that hold the same occurrences. This MUST hold for an
  assembly and for a single part. (Source: owner decision 2026-11-28, "Every exported model"; constitution VII;
  plan §12a; the kinds design D6, owner question 6.)
- **FR-035**: The product file MUST hold only occurrences that resolve to `product` or `kit`. The scene file
  MUST hold every occurrence. (Source: owner decision 2026-11-28; constitution VII; IR-227.)
- **FR-036**: The product tree MUST put the built subassemblies at the top, nested as the record nests them.
  Each subassembly, nested or not, MUST hold `[Made]` then `[Purchased]`, even when one is empty. `[Made]`
  holds `make` parts and `[Purchased]` holds `buy` parts. A subassembly node MUST be keyed by the subassembly's
  id and labelled with its title, so two subassemblies with one title, or a title equal to a bracketed group
  name, stay distinct nodes. (Source: owner decision 2026-11-28, product tree item 1; critique C3.)
- **FR-037**: `[Purchased]` MUST split into `[Fasteners]`, `[Inserts]`, `[Bearings and shafts]`,
  `[Retaining]`, `[Springs]`, `[Electrical]` and `[Other]`, in that order. A bought part MUST accept an optional
  purchased-part class, one of these seven, and a bought part with no class goes under `[Other]`. A subgroup
  with no part is left out. (Source: owner decision 2026-11-28, product tree item 2; owner clarification
  2026-11-28, group fields.)
- **FR-038**: A group node MUST have a bracketed name, no part number and no BOM line. (Source: owner decision
  2026-11-28, product tree item 2.)
- **FR-039**: `[Final assembly]` and the kit MUST each hold `[Made]` then `[Purchased]`, split as FR-037 says.
  The BOM MUST list kit items in a kit section. (Source: owner decision 2026-11-28, product tree items 3 and
  4; owner clarification 2026-11-28, kit items.)
- **FR-040**: A part's name in either file MUST be its part number, name and revision. A standard part MUST be
  one definition placed many times. (Source: owner decision 2026-11-28, product tree item 5.)
- **FR-041**: The scene tree MUST hold, in this order:
  - the product, as one placement;
  - `[Context]`, split into `[Mounting]`, `[Existing]`, `[Neighbours]` and `[Reference]`;
  - `[Tooling]`;
  - `[Joints]`, one marker per joint, named with its type and limits;
  - `[Poses]`, the moving subassembly only, at each limit;
  - `[Envelopes]`, split into `[Motion]`, `[Access]` and `[Keep-out]`;
  - `[Findings]`, the overlap solids and the blocked access points;
  - `[Construction]`.

  (Source: owner decision 2026-11-28, scene tree.)
- **FR-042**: A context occurrence and a subassembly MUST accept an optional context group: `[Mounting]`,
  `[Existing]`, `[Neighbours]` or `[Reference]`. Each context occurrence MUST belong to exactly one of them,
  resolved like the role of FR-002. With none stated, an existing part goes under `[Existing]` and any other
  context part under `[Reference]`. Customer-furnished equipment (an `existing` part) MUST be `[Existing]` or
  `[Reference]`: one whose group resolves to `[Mounting]` or `[Neighbours]`, stated on it or inherited from its
  subassembly, gives `assembly.customer_group`. The pose and static checks apply the composed placement of
  FR-012 to every role (Phase 4, spec 31).
  (Source: owner decision 2026-11-28, scene tree and "What this settles"; owner clarification 2026-11-28,
  group fields; critique C4.)
- **FR-043**: Each `[Findings]` item MUST name the finding it shows and the envelope, joint or pose involved, so
  that opening a failing check can turn them on. (Source: owner decision 2026-11-28, "A failing check shows its
  envelope". The viewer behaviour is the viewer spec's.)
- **FR-044**: Sections, cut-throughs and slices MUST be named saved views with clipping planes (AP242 saved
  views). Neither file MUST hold a cut body. The exploded view and the kit view MUST be saved views too, and
  PMI MUST stay attached to the faces it annotates. (Source: owner decision 2026-11-28, "Views, not bodies".)
- **FR-045**: Each file MUST mark visible the items it holds of these: the product's `[Made]` and `[Purchased]`,
  `[Mounting]`, `[Existing]`, and parts nested inside other parts. It MUST mark hidden with AP242 invisibility
  the items it holds of these: the kit, `[Tooling]`, `[Envelopes]`, `[Reference]`, `[Neighbours]`, `[Joints]`,
  `[Poses]`, `[Findings]` and `[Construction]`. An item a file doesn't hold (FR-035) is absent from it, not
  hidden: the product file holds the product groups and the kit only. (Source: owner decision 2026-11-28,
  "Hidden by default"; critique C7.)
- **FR-046**: Import tests MUST check that FreeCAD, Fusion and Onshape honour the hidden flags of FR-045. The
  FreeCAD test MUST be automated and run with the end-to-end tests. Fusion and Onshape MUST be checked by hand
  at each phase review from the first one that produces the files, and the phase document MUST record the
  result by application and version, with any unsupported behaviour. (Source: owner decision 2026-11-28,
  "The hidden flag"; owner clarification 2026-11-28, import tests; critique C7.)
- **FR-047**: A single part's export MUST follow the same structure, scaled down:
  - the part body, with `[Made]` for the printed or machined inserts it owns;
  - `[Purchased]` for its installed hardware when it is exported with them;
  - a scene with `[Context]`, `[Tooling]`, `[Envelopes]` (such as print-bed and tool-access volumes),
    `[Findings]` and `[Construction]`;
  - saved section views;
  - the hidden-by-default rules of FR-045.

  (Source: owner decision 2026-11-28, "A single part".)
- **FR-048**: The scene file MUST NOT be released. The checks, motion and sweeps MUST read the scene, and the
  release and the BOM MUST read the product. (Source: owner decision 2026-11-28, scene tree and "What this
  settles"; IR-227.)
- **FR-049**: The evidence generator MUST write a product-level obligation `cad.product_exports` that the
  release requires, fingerprinted on the `geometry` and `occurrences` domains, so that moving a product
  occurrence makes it stale. (Source: prototype #337; the kinds design, Port order step 10.)
- **FR-050**: The release MUST refuse a product file that is missing, that isn't the sealed product file the
  release names (checked against spec 003's sealed manifest and its byte hash), or whose contents don't
  reconcile exactly with the same sealed record. A matching hash proves only the bytes. The release MUST also
  read the file's occurrences back and compare their `PN@occurrence` identities (FR-052) with the sealed
  record's shipping occurrences, those that resolve to `product` or `kit` (FR-035). It MUST refuse a missing
  shipping occurrence, an extra occurrence and an identity present twice. It MUST also refuse a context or
  tooling occurrence and any scene-only content, hidden or visible. The scene MUST NOT be attached to a release.
  (Source: plan §12a; prototype #337; security S1. The release itself is the Phase 4 `release-packaging`
  capability, spec 36.)

**What the viewer reads**

The viewer spec (list item 39) consumes these. Its filter and part-selector UI is its own.

- **FR-051**: Every occurrence MUST map to exactly one viewer filter category. The categories are made parts
  (`product`, `make`), bought components (`product`, `buy`), existing and external parts (`context` in
  `[Existing]` or `[Reference]`), `[Mounting]`, `[Neighbours]`, kit items and tooling. `[Joints]`, `[Poses]`,
  `[Envelopes]`, `[Findings]` and `[Construction]` are categories of scene items, which aren't occurrences. The
  mapping MUST come from the resolved role, `make_buy` and the group fields, by the same rules as the trees of
  FR-036 to FR-042. Validate MUST give `assembly.category_ambiguous` for an occurrence that maps to no category or
  to two. An occurrence whose part number has no part record yet isn't categorised: an explicit one gives
  `assembly.unknown_part`, and the template's implicit placeholder is covered by `record.no_parts` from the parts
  stage on. A part record that doesn't read isn't categorised either; the reader's finding on it blocks. (Source:
  owner requirement 2026-11-28, viewer filters; lead decision 006-Q2.)
- **FR-052**: Each part definition and each occurrence MUST carry a stable identity in the product file, the
  scene file and the GLB files: the part number for a definition, and `PN@occurrence` for an occurrence. Each
  item of `[Joints]`, `[Poses]`, `[Envelopes]` and `[Findings]` MUST carry its own stable id. An identity MUST
  stay the same across rebuilds until the record changes it, so the viewer can isolate one part from a part
  selector or a tab. (Source: owner requirement 2026-11-28, working on a single part.)

**Tool envelopes**

- **FR-053**: A `tool_access` entry MUST be able to cite a project part as its envelope, by part number in
  `envelope_part`, in place of an `envelope` file. Validate MUST give `assembly.envelope_part_unknown` for a part
  number the record doesn't hold, and `assembly.envelope_conflict` for an entry with both `envelope` and
  `envelope_part`. The cited part MUST join the step's access fingerprint members, so a change to the tool part
  makes the step's access evidence stale with no record edit. The access check (Phase 4, spec 31) MUST resolve
  the cited part to its built geometry in the version under check, with no copied file and no hand-entered
  digest. (Source: tool issue #64, IR-237.)
- **FR-054**: The assembly contract MUST state the frame a tool envelope is placed in: its geometry is in the
  model frame of the step's operated part (its `part`, or a sub-build's base occurrence) at the engaged pose,
  and its `approach` is in the receiving part's model frame, as `direction` is (FR-028). A project-part envelope
  (FR-053) is that part's geometry in its own model frame, placed the same way. The engaged pose is where the
  envelope geometry is authored relative to the operated part, so it adds no transform of its own. The resolver
  MUST give each envelope's placement in the assembly frame as exactly the operated occurrence's composed
  placement (FR-012), at its installed pose. A step's `path` offsets and its `approach` don't change it. The
  access check (Phase 4, spec 31) MUST report each envelope's placed bounding box in the assembly frame. That box
  is the placement applied to the envelope geometry, so an offset shows at once. The access check
  reads a unit install's base as resolved, and its evidence row stales when that resolution changes (FR-029). (Source: tool issue #73,
  IR-242; `access.py` at `412b5d9` and its access fixture, "the tool envelope in the screw's frame at the
  engaged pose"; analyze check N1.)

**Limits and authored text**

- **FR-055**: Validate, the resolver and the build preflight MUST refuse, with `assembly.too_large` naming the
  limit and the count, a record past a structural bound:
  - subassembly nesting: default 32 levels (registry entry `assembly.max_depth`; ceiling 256), the one setting;
  - occurrences: at most 5,000;
  - subassemblies: at most 1,000;
  - steps: at most 2,000;
  - `retained_by` ids: at most 10,000 in total.

  These are fixed bounds (ADR-0026; security cut S22 retired the settings
    `assembly.max_occurrences`, `assembly.max_subassemblies`, `assembly.max_steps` and
    `assembly.max_retained_by_ids`, and kept the numbers as constants).

  The counts and the nesting MUST be counted before the inventory, the tree paths or the build state are built, and the nesting walk MUST be iterative. After the refusal no
  resolved occurrence, tree path, order report or evidence row is given, so no reader acts on a partial result.
  The `kernel.build` helper (`prepare` in `kernel/build.py`) runs the same structural check and refuses before it
  calls `dispatch`. The public `model.build` and `model.export` tools are still stubs, so no tool reaches the
  helper yet (Phase 4, the Build kernel, spec 29).

  The order walk has its own bound, separate from the structural ones. Validate MUST stop the walk and give one
  `assembly.too_large` error when the walk's per-step build states would hold more than 1,000,000 occurrence and
  closure references in total (`MAX_STEP_STATE` in `record/rules/assembly_steps.py`). A step that changes nothing shares its
  build's state with the step before it, so only a step after a change adds one. The walk stops before it makes the
  state that would pass the bound (CWE-400), and the order check gives that one error and no order findings. The
  caps on occurrences and steps alone still let a walk hold millions. This check runs while the order is
  walked, after the inventory is built, and its message names the bound, not the count. Validate reports the
  walk's error (`validator_findings` in `record/rules/assembly_steps.py`), and evidence fingerprinting runs the
  same bounded walk and catches its refusal without an order finding (`record/evidence/fingerprints.py`). Neither
  the resolver's inventory check nor the `kernel.build` helper runs it. **Outstanding (2026-12-21):** the tool
  wiring (`model.build` and `model.export` are stubs) and the enforcement of `MAX_STEP_STATE` before dispatch
  are not on main. (Source: security S2; analyze check S2.)
  The nesting depth is a default, held in spec 009's limit registry with its ceiling, the non-tunable maximum. The user's file and `--limit` may raise the value up to its ceiling, and a project's file may lower it (009 FR-071, FR-072, FR-074; ADR-0024). Research R21 lists the entry.
- **FR-056**: The build guide, the assembly sheets, the viewer and the CAD labels (Phase 4, specs 29, 37 and 39)
  MUST treat `instructions`, titles, labels and finding text as plain text, encoded for each output, and source
  references as data, never as markup or commands. Shared logs and public manifests MUST NOT copy raw
  instructions, credential-bearing source references or host paths. They reuse spec 011's logging and finding
  boundaries and add none of their own. (Source: security S3.)
- **FR-057**: Each case ported from a prototype PR MUST cite its merge revision: #333 at `2ef059f8`, #334 at
  `95999a32` and #337 at `2e840b64`. Only reviewed case data MAY be copied, after a licence and privacy check.
  The tests MUST run on local fixtures, and no test fetches or runs prototype code. The phase document MUST hold
  a case-to-test inventory, keyed by the pin and these revisions, that names the test for every oracle case or
  its named equivalent. (Source: security S5; ADR-0015.)
- **FR-058**: The validator states `assembly.joint_tree` (error) when a part is the child of more than one joint, or
  when joints form a parent/child cycle. The finding names the joint by id and points at the second parent joint,
  or the first joint of the cycle in record order. It quotes no other record value, and the inventory is not
  refused. The validator gives no `assembly.joint_tree` finding at all when the inventory is refused or a joint
  has an end that resolves to no occurrence (that end is `assembly.joint_reference`). It gives no cycle finding
  when a joint is its own parent and child (also `assembly.joint_reference`) or when a part has a second parent
  joint: the duplicate-parent finding is given and the cycle check doesn't run. (Source: the pin's check_joints and joint_tree at 412b5d9; ADR-0015; bead bhn-z5nd.)
- **FR-059**: A ledger entry that names an obligation the record decides (an existing part's `existing.purchase`,
  `existing.route`, `existing.process`, `existing.form` or `existing.manufacture`) credits nothing. The assessment
  states `evidence.record_decided` (warning) on the entry, pointing at its `obligation`, with the entry's id as
  subject and a fixed message that quotes no record value. The entry's own result is `unknown`, so it can't stand
  as replacement evidence, and it doesn't count toward its requirement. (Source: the lead's ruling of 2026-12-04
  on the review of PR #191; bead bhn-iabc.)
- **FR-060**: A ledger entry that names an obligation the record doesn't expect credits nothing. The assessment states `evidence.unexpected_obligation` (warning) on the entry, pointing at its `obligation`, with the entry's id as subject and a fixed message that quotes no record value. The entry's own result is `unknown`, so it can't stand as replacement evidence, and it doesn't count toward its requirement. (Source: the lead's ruling of 2026-12-04 on the review of PR #191; bead bhn-mol-592.2.)

### Key Entities

- **Occurrence**: one placement of a part definition in the assembly, with an id, a part number, a placement
  and an optional role.
- **Subassembly**: a named group of occurrences, with an optional role, an optional placement and an optional
  parent subassembly. It is a node of the product tree.
- **Role**: what the exports do with an occurrence. `product` ships installed, `kit` ships loose, and `context`
  and `tooling` stay in the scene.
- **Existing part**: a part with `make_buy: existing`, provided by the customer, with a dimension range, its
  basis and its sources.
- **Step**: one assembly operation, of one of the 13 kinds, in the main build or in one sub-build.
- **Sub-build**: a unit built on the bench. A `bench` step opens it and names its base, its steps carry its
  `sub_build`, and one `place` or joining step installs it.
- **Retaining steps**: the later joining steps that hold a placed part, or an open fact with a reason.
- **Product tree**: the structure of the product file: subassemblies, `[Made]`, `[Purchased]` and its
  subgroups, `[Final assembly]` and the kit.
- **Scene tree**: the structure of the scene file: the product, `[Context]`, `[Tooling]`, `[Joints]`,
  `[Poses]`, `[Envelopes]`, `[Findings]` and `[Construction]`.
- **Group node**: a display-only node with a bracketed name, no part number and no BOM line.
- **Saved view**: a named view with clipping planes and visibility, stored in the AP242 file.
- **Filter category**: the one viewer category an occurrence maps to: made parts, bought components, existing
  and external parts, kit items, tooling, or a scene group.
- **Stable identity**: the part number of a definition, `PN@occurrence` of an occurrence, or the id of a scene
  item, the same in every exported file and across rebuilds.
- **Stowed kit item**: a `kit` occurrence that no joint names as an end. It is kept, not mounted.
- **Tool envelope**: the solid a `tool_access` entry gives for a tool and its holder: a cited file, or a project
  part by part number. It is authored in the operated part's model frame at the engaged pose, and placed in the
  assembly by that part's composed placement.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every case of the pin's `test_assembly_operations.py` passes in its port, which lands unchanged
  before the new kinds, except `JointTests`, whose cases pass in the existing `evidence/joints.py` tests that the
  case inventory names as their equivalents. Every case of #333, #334 and #337 that the inventory lists passes
  (FR-057).
- **SC-002**: On the synthetic assembly of User Story 3, the product file holds 0 context or tooling
  occurrences and every product and kit occurrence. The scene file holds 100% of the occurrences.
- **SC-003**: Every group node in the product file has no part number, and the BOM has no line for any group
  node.
- **SC-004**: FreeCAD import of each file shows each hidden-by-default item that the file holds hidden, each
  visible item that it holds visible, and no item that FR-035 leaves out of it.
- **SC-005**: A single-part export and an assembly export use the same group names, and each group of the
  single part is one that FR-047 lists.
- **SC-006**: A copy of the test project's record, in a `mktemp -d` folder, validates with
  0 assembly errors after the documented hand edits. They include the manual edit of each `kind: install` step to
  `kind: place`, which no migration row performs, and the remedies for the two refusals FR-031 lists: the user
  names the `sub_build` of a bench step and writes a scalar `retained_by` of a `place` step as a list. Each is a
  hand edit that remedies a refusal or the conversion `assembly-bench-unit` describes, and no migration row runs. The
  original record and every sealed snapshot of the fixtures keep their bytes, and every sealed snapshot still
  reads.
- **SC-007**: The contracts check records only minor bumps, or patch bumps that FR-033 allows, for this spec's
  contract changes, and no major bump.
- **SC-008**: `just check` passes, with the ruff complexity limits unchanged.
- **SC-009**: On the synthetic assembly of User Story 3, each occurrence maps to exactly one filter category,
  and two builds of the unchanged record give the same identity to 100% of the definitions, occurrences and
  scene items.

## Assumptions

- **The record folder.** The spec says "the record". ADR-0023 renames `hw/` to `design/`. Until bead `bhn-aef`
  lands, the record is under `hw/`.
- **Phases.** Phase 2 builds the record side: FR-001 to FR-030, FR-033, FR-049, the category mapping of FR-051,
  FR-053's and FR-054's record halves, FR-055's record half, FR-057 and the resolver every export reads. FR-031
  and FR-032 are the rows and splices main registers (`record/migrate/`), with `apply` deprecated. FR-034 to FR-048, FR-050, FR-052, FR-056, FR-055's dispatch half (the structural guard is in the `kernel.build` helper on main; the tool wiring and `MAX_STEP_STATE` before dispatch are outstanding) and the
  check halves of FR-010, FR-026, FR-053 and FR-054 are Phase 4 acceptance. Other specs own that build, check,
  export, documentation, viewer and release work (plan, "Phase 4 owner trace"). Their tests run
  with the end-to-end tests, because they need a kernel (constitution IX). No Phase 2 task waits on them.
- **The single part's files.** A single part gets its own product file and scene file. The "Build kernel" spec
  names them.
- **Kit items.** `retained_by` isn't required for a kit item (FR-019), because it ships loose. A stowed kit item
  skips only the joint-bore and connection checks (FR-010).
- **Import automation.** Onshape could later be automated through its API. Until then its check is manual
  (FR-046).
- **Subassembly names.** A subassembly has an id and a title and no part number, so its node shows its title.
- **Release context.** Plan §12a lets a release attach the scene as installation context. The owner's decision
  of 2026-11-28 says the scene is never released, and this spec follows the later decision.
- **Variants.** A variant or size class is its own project (RULE-06). No check in this spec enforces it.
- **Range ends.** The clearance and sweep checks run at both ends of an existing part's dimension range (plan
  §12a). This spec supplies the range, and the Phase 4 checks run them.
- **Fixtures.** All test data is synthetic or the public fixture (RULE-22). Ported prototype cases follow FR-057.
  The phase review runs on a copy of the test project in a temporary folder, and tracked documents carry no
  counts or content from it (constitution X).

Other specs own these, and this spec depends on them:

- **Record model extensions (spec 005).** It may also change `record/part` and `record/assembly`. The second
  change to land takes the next minor version.
- **Record validation and evidence (spec 007).** It owns the validate host and its completeness rule. The
  `not_applicable` obligation outcome of FR-005, FR-020, FR-021 and FR-026 is `record/common`'s `outcome`, and the
  evidence assessment that records it is on `main`. Spec 007's own `not_applicable` is a verification-row result.
  Its completeness rule counts BOM rows only for occurrences that resolve to `product` or `kit` (FR-048).
- **The CEL rules pipeline (spec 002) and the flow engine (spec 001).** Gates read the obligations, and this
  spec adds rows to them. Nothing else changes there.
- **Build kernel (spec 016).** It writes the product and scene files from an assembly request that carries the
  occurrences and the groups that hold them, and nothing else (spec 016 FR-021). That is FR-034 to FR-040 and
  FR-042, FR-041's product, `[Context]` and `[Tooling]`, FR-047's part body, `[Made]`, `[Purchased]`, `[Context]`
  and `[Tooling]`, and FR-045, FR-046 and FR-052 for the definitions, occurrences and groups they hold. It writes
  no other content of FR-041 to FR-047. The owner of each adds it to the request with a minor protocol version when
  its producer lands. Motion analysis owns `[Joints]` and `[Poses]`. Checks (list item 31) own `[Envelopes]` and
  `[Findings]` with FR-043's naming. `[Construction]` has no owner yet. Renders and drawings (list item 35) own
  FR-044's saved views and FR-047's section views. The owner of each item also adds FR-052's stable ids of that
  item. The `kernel.build` helper refuses a record past FR-055's structural bounds before it calls `dispatch`. Tool wiring and `MAX_STEP_STATE` before dispatch are outstanding (FR-055).
- **Viewer (list item 39).** It filters by the categories of FR-051 and isolates one part by the identity of
  FR-052, from a part selector or a tab. It applies the hidden defaults itself, and opens a failing check with
  its `[Findings]` item, envelope, and joint or pose (FR-043). Its filter UI is its own.
- **Tool contract and middleware (spec 011).** It owns the descriptor shape and the middleware. This spec
  names no tool. A tool that later reads these structures declares its descriptor in the spec that owns it.
- **Project storage (spec 003).** Its path controls (bead `bhn-kumu`) own the rooted read boundary for sealed
  and legacy reads (FR-033).
- **Record migration (spec 46).** It holds FR-031's rows and FR-032's splices in `record/migrate/`, and `apply`
  stays deprecated until it comes back.
- **Check orchestration, interference and access (Phase 4).** They read the scene. The interference check
  applies RULE-39, and FR-030 gives it the step's declarations. The access check sweeps a whole sub-build as
  one body (IR-088), measures a hold's cited tool (FR-026), resolves a project-part envelope (FR-053) and
  reports each envelope's placed bounding box (FR-054). The joint-bore and connection checks skip a stowed kit
  item and the collision check keeps it (FR-010).
- **BOM and documentation set (Phase 4).** The parts list leaves out context and tooling. The BOM and the build
  guide add a table "Customer-furnished equipment (not supplied)" with the required ranges, drawings draw
  context parts in phantom lines, and the build guide prints `instructions`, `bench` and `hold` steps.
- **Release packaging (Phase 4).** It ships the product file only, checked as FR-050 says, and carries
  `mates_with` in its manifest
  (ADR-0021 §8).

Out of scope:

- Test coupons and their results (the coupon half of `assembly-steps-and-coupons`). They move to the validation
  and evidence work (owner clarification 2026-11-28).
- `mount` on fixed joints (#341), fits by explicit limits (#348) and the `fit-limits-mm` row.
- IR-136, the cylindrical joint, which `docs/specs/record-validation.md` defers to `assembly-steps-and-coupons`.
  It moves to the joints and motion work (owner clarification 2026-11-28).

`make_buy: existing` stays in this spec (FR-004 to FR-010).

## Current state

On `main` at `bb817137`:

- **Contracts.** `record/assembly` 1.0.0 holds occurrences (id, PN, placement), flat subassemblies (id, title,
  parts or occurrences), joints and 10 step kinds. It has no `role`, `place`, `bench`, `hold`, `sub_build`,
  `retained_by` or `instructions`, and no subassembly nesting or placement. `record/part` 1.2.0 has
  `make_buy` `make` or `buy` only. No release manifest contract exists.
- **Record rules.** `record/rules/assembly.py` builds the inventory, where each occurrence belongs to exactly
  one subassembly, and checks joints and couplings. It has no step order checks. The reference map lists
  `assembly_operations.py` as Phase 2, planned.
- **Evidence.** `evidence/obligations.py` writes `assembly.order` and `assembly.access` per step and
  `assembly.joint` for the 6 joining kinds. It writes no `not_applicable` row for a placed or existing part.
- **Migrate.** 11 rows, none for the assembly forms. The YAML editor replaces scalars and removes entries
  only.
- **Exports.** No build writes a product or scene file. The build is Phase 4.
- **Pin.** `release.toml` `reference_commit` is `412b5d9`. Prototype #333, #334 and #337 landed after it and
  are surveyed in `docs/phases/prototype-port-331-341.md`.
