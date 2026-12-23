# `record/manufacturing-findings` version history

`record/manufacturing-findings.schema.json` 1.1.0 adds the `accepted_not_verified` disposition (spec 001, FR-070 and FR-071), as [flow-hybrid-delta](../../flow-hybrid-delta.md) proposes. The hybrid flow extends this file rather than adding a second disposition record. The changes are:

- `status` gains `accepted_not_verified`.
- A disposition gains three optional fields:
  - `version`, a `Common.version`;
  - `requirement`, a `Common.requirement_id`;
  - `obligation`, a `Common.obligation_id`.
- A fourth conditional joins the `allOf`. An `accepted_not_verified` disposition requires the three new fields and `decision`. The result bundle and its current result are the `producer` bundle and its `manifest_sha256`, which every disposition already names. That scope identifies the row, so the disposition needs no `finding`: a check packet can hold an `unknown` outcome with no findings. The conditional's `else` requires `finding` for every other status, so `finding` leaves the disposition's `required` list.
- `producer.bundle` accepts a sealed bundle path under `.benchhand/sealed/` (spec 003), the `BundleManifest.sealed_bundle_path` scalar, as well as the legacy `hw/` path.
- The descriptions say that the file is append-only. The profile's route table derives the activity that owns a finding from its code, so the record doesn't store it.

The breaking-change check against `main` reports `/$defs/disposition/allOf/3` as `schema-constrained`. The change still widens the schema. The new `if` matches only the new status, which 1.0.0 refused, so its `then` never applies to a 1.0.0 disposition. Its `else` requires `finding`, which every 1.0.0 disposition names. The sealed path only adds accepted bundle paths. With no release tag reachable the check skips, so this note argues the widening, and the minor version goes up.

The schema can't say that the named row reads `unknown`, or that the decision's scope covers the row. Both need the producer bundle and the decision record, so the evidence assessment checks them (spec 001, bead `bhn-5yn`). Until it does, an `accepted_not_verified` disposition settles nothing. A consumer that switches on `status` must handle `accepted_not_verified`, and a consumer of `finding` must handle a disposition without one. Migration note: none.

`record/manufacturing-findings.schema.json` 1.2.0 names two definitions, so `flow/activation`'s finding facts can refer to them (spec 001, FR-070 and FR-071). The changes are:

- `producer_bundle` is the producer bundle a disposition names, its `bundle` and its `manifest_sha256`. `disposition.producer` is now a `$ref` to it, with the same shape.
- `finding_status` holds the statuses of a producer finding: every value of `disposition.status` but `accepted_not_verified`, which names a result row and never a finding. `disposition.status` stays one flat enum of five values, so a CEL scope over a disposition still types it as a `string` (ADR-0020). A test keeps the two lists apart by exactly that one value.

The file accepts the same instances as 1.1.0, and the breaking-change check against `main` reports no breaking change. New definitions are additive, so the minor version goes up. A CEL scope that reaches `disposition.producer` now names its message `ProducerBundle`, after the definition, where it was `DispositionProducer`. No shipped scope reaches it. The generated Python model's `Producer` is now `ProducerBundle`, and `FindingStatus` is new. No code in this repository used the old name. Migration note: import `ProducerBundle`.
