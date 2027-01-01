# `record/evidence-assessment` version history

`record/evidence-assessment.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/record/evidence-assessment.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-p1tp1` (M5.7, slice h, reconciled by bhn-dvcjf.8), at x-version `3.0.0`. No shipped code, tool, route, served guide, companion or generated client in use read or wrote it, and no tool schema, other contract or import outside benchhand-contracts referenced it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `record/evidence-assessment` document, so there is nothing to migrate.

## 3.0.0

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/evidence-assessment.schema.json` moves from 2.0.0 to 3.0.0.

## 2.0.0

`record/evidence-assessment.schema.json` 2.0.0 takes the same change in the `bundle` of a critical finding, which may now name a sealed bundle under `.benchhand/sealed/` as well as a `design/` or `hw/` path (spec 003, FR-012; bead `bhn-9rr9`). It is a pure widening too, so every 1.x assessment still validates, and the check asks for a major version for the same reason. Migration note: none.

## 1.2.0

`record/evidence-assessment.schema.json` 1.2.0 adds the optional `accepted_not_verified` (bead `bhn-5yn`, spec 001 FR-071). It lists the result rows, each a `bundle` and an `obligation`, that the assessment let through because an `accepted_not_verified` disposition covers an unknown row and its decision accepts that exact row. The status of such an obligation still reads `unknown`. The change is additive, so a 1.1.0 assessment still validates. The field is left out when no row is let through, so the digest of an assessment with no accepted row doesn't change.

## 1.1.0

`record/evidence-assessment.schema.json` 1.1.0 adds the optional `causes` to an obligation status (bead `bhn-mol-t0l.3`, spec 005). A cause is a `code`, a `Common.finding_code`, and a `subject`, such as the assembly operation id. The status lists them for a joint the record judges, apart from its `reasons`, whose texts are fixed and quote no record value. The change is additive, so a 1.0.1 assessment still validates. The digest of an assessment leaves out a `causes` nobody set, so an approval over an assessment with no joint rows stays valid. An approval over an assessment whose joint rows changed their reason text, or gained `causes`, no longer matches: it refuses, which fails closed, and the owner must approve it again (a documented 0.x change).

## 1.0.1

The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
