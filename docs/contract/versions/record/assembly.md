# `record/assembly` version history

`record/assembly.schema.json` 1.1.0 adds roles, context groups and subassembly nesting (spec 006, FR-001, FR-011 to FR-013 and FR-042). The new union `role` is `product`, `context`, `tooling` or `kit`. The new union `context_group` is `mounting`, `existing`, `neighbours` or `reference`. An occurrence gains an optional `role` and `context_group`. A subassembly gains the same two, and also these optional fields:

- `parent`, the id of the subassembly it nests in;
- `placement`, applied to every member before the member's own placement;
- `final_assembly`, only ever `true`.

A subassembly's `id` and `parent` refer to the new scalar `subassembly_id`, which holds the pattern `id` had inline. The alias rule reads the `id` change as unchanged. The breaking-change check against `main` reports nothing, because every new property is optional. Validate refuses an unknown parent, a cycle, a second final assembly and a context group on an occurrence that isn't `context`. Those rules need the whole record, so they aren't schema rules. The change is additive, so it raises the minor version. Spec 007's change to `record/assembly` and spec 006's step kinds each take the next minor when they land. Migration note: none.

Spec 006's contract changes are minor bumps, and none is major (FR-033, SC-007). A patch bump for a change that accepts the same instances meets that rule too, so B4's `flow/flow` 0.2.1, which makes `NonblankText` a bare `$ref` to `record/common`'s `nonblank_text`, is in spec 006's scope (lead ruling on the verify of `bhn-mol-lrc`).

`record/assembly.schema.json` 1.2.0 adds the step kinds `place`, `bench` and `hold` (spec 006, FR-015 to FR-017, FR-019, FR-024, FR-025, FR-027, FR-028, FR-053 and FR-054; ADR-0021). The changes are:

- `kind` gains `place`, `bench` and `hold`, for 13 kinds.
- `part` takes a sub-build id, a `subassembly_id`, beside a `part_ref`.
- A step gains these optional fields:
  - `sub_build`, the `subassembly_id` of the sub-build unit the step belongs to;
  - `retained_by`, a `retaining_steps` list of at least one unique step id, or a `Common.fact_open`;
  - `instructions`, at least one `Common.nonblank_text`;
  - the hold fields in prototype #334's form: `duration`, a `quantity_fact`; `fixture`, a `Common.text`; `orientation`, a `Common.vector`; and `cure`, with a required `time` and an optional `temperature`, each a `quantity_fact`.
- A `tool_access` entry gains the optional `envelope_part`, a PN.
- `id` and each `predecessors` entry refer to `Common.assembly_operation_id`, which has the pattern they had inline, and so do the `retaining_steps` entries. The alias rule reads `id` and `predecessors` as unchanged.
- The descriptions of `direction` and `approach` put them in the receiving part's model frame. Those of `envelope` and `envelope_part` put the envelope in the operated part's model frame at the engaged pose.
- Six conditionals join the `allOf`. Three gate on a new kind:
  - a `place` requires `into`, `direction` and `acceptance`, and refuses `edge_distance`, `engagement`, `torque`, `retention` and `closes`;
  - a `bench` requires `sub_build`, and allows only `id`, `kind`, `part`, `sub_build`, `fixture`, `orientation` and `instructions`;
  - a `hold` requires `duration`, `fixture` and `orientation`, and refuses `into`, `direction`, `path` and `edge_distance`.

  Three gate on a new property: `retained_by` needs a `place`, `duration` or `cure` needs a `hold`, and `fixture` or `orientation` needs a `hold` or a `bench`. The conditional on `path` adds `place` to the kinds it allows.

The breaking-change check against `main` reports `/allOf/7` to `/allOf/12` and `/properties/part/anyOf/0` as `schema-constrained`. The change still widens the schema (spec 006, research R2):

- the new `kind` values are an enum widening, and so is `place` in the `then` of the `path` conditional;
- each new `if` matches only a new kind or a new property. A 1.1.0 step is a closed object whose `kind` is one of the ten older kinds and which holds none of the new properties, so no new `then` applies to it;
- `part` becomes an `anyOf` of `part_ref` and `subassembly_id`. Every part that 1.1.0 accepted meets the first branch. The branches are disjoint: a sub-build id starts with a lowercase letter, a PN with an uppercase one, and an occurrence reference with `@`.

With no release tag reachable the check skips, so the widening is argued here and raises the minor version. `retained_by` stays optional in the schema (FR-019), so sealed snapshots still read. Validate states the rules that need the whole record:

- a sub-build id as the part of a kind other than `place` or a joining kind;
- a retaining step that is unknown or isn't a later joining step;
- an envelope part that names no part, and an entry with both `envelope` and `envelope_part`;
- the order of each sub-build.

Spec 005's `x-dimension` sweep (bead `bhn-o2v1`) lands after this change, so it declares `x-dimension` on `duration`, `cure.time` and `cure.temperature` (ledger 006-M4). Spec 007's change to `record/assembly` takes the next minor. The generated Python model leaves out the per-kind conditionals and the `uniqueItems` of `retaining_steps`. The record store checks each document against its schema before it builds the model. A consumer that switches on `kind` must handle the three new kinds, and a consumer of `part` must handle a sub-build id. Migration note: none.

`record/assembly.schema.json` 1.3.0 declares `x-dimension` on a step's seven quantity properties (spec 005, FR-053; lead decision 005-Q3; ledger 006-M4). A tool's `reach`, the `engagement` and the edge distance's `distance` are a `length`, and the `torque` a `torque`. The hold's `duration` and the `cure.time` are a `time`, and the `cure.temperature` a `temperature`. This is the one exception of FR-060 to FR-046: the Python validator gives `record.unit_dimension_mismatch` for a listed unit of the wrong dimension, and the generated TypeScript validators accept it (FR-086). The validator keyword lands with bead `bhn-gi0j`. Migration note: none, apart from a quantity whose unit has the wrong dimension for its field.

`record/assembly.schema.json` 1.4.0 adds `weld`, `braze` and `solder` to the `type` of a joint's `torque_path` (spec 007, FR-020; IR-094; bead `bhn-mol-opew.1`). A joint that a joining process carries the drive torque across names one of them, where it had to use `adhesive` or leave the path out. A new enum value is additive, so the minor version goes up, and the breaking-change check against `main` reports nothing. Every `torque_path` that validated before still validates. A consumer that switches on `torque_path.type` must handle the three new values. The rule that a welded, brazed or soldered path needs its joining operation is `bhn-2ip` and is not part of this version. Migration note: none.
