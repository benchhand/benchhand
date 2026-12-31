# `record/recheck-stamp` version history

`record/recheck-stamp.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/record/recheck-stamp.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-dvcjf.7` (M5.7, slice h, dead contracts), at x-version `0.3.0`. No shipped code, tool, route, generated client in use or test of real behaviour read or wrote it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `record/recheck-stamp` document, so there is nothing to migrate.

## 0.3.0

`record/recheck-stamp.schema.json` (version `0.3.0`) is provisional. It is `.benchhand/recheck.json`, tool state outside the record (spec 013, FR-032, FR-045, FR-048 and FR-079). It requires `stage`, `gate`, `decision`, `version`, `manifest_sha256`, `manifest`, `expected_sha256` and `assessment_sha256` and `transition`, `{from, to}` as two stages. It refuses any other key, so it holds no date and no `record_sha256`. `manifest` maps each project-relative record path to `{blob, sha256}`. `blob` is the Git object id in the repository's own hash algorithm, 40 or 64 hex digits, and verify compares it alone. The entry count is bounded by the fixed constant `RECHECK_MAX_MANIFEST_ENTRIES` in `benchhand_core.recheck.limits`, and the schema carries no bound. `transition` copies the values of the gate decision's transition and doesn't refer to `record/decision`. Spec 013 owns it. Migration note: none, because no file of this shape existed before.

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/recheck-stamp.schema.json` moves from 0.2.0 to 0.3.0.

## 0.2.0

`record/recheck-stamp.schema.json` 0.2.0 makes `transition` required (bead bhn-3l97n, spec 013 FR-032). The stamp writer copies it from the staged gate decision, which spec 012 gave an optional `transition`, and verify refuses a stamp whose `transition` differs from the one its decision records as `recheck.stamp_stale`. The change is breaking, and while the contract is at 0.x a breaking change needs a minor bump. Migration note: a 0.1.0 stamp with no `transition` is `recheck.malformed`; stamp the record again with `recheck.stamp`. The stamp is tool state outside Git, so nothing else holds one.
