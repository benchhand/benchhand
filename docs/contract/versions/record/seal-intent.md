# `record/seal-intent` version history

`record/seal-intent.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/record/seal-intent.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-p1tp1` (M5.7, slice h, reconciled by bhn-dvcjf.8), at x-version `0.2.0`. No shipped code, tool, route, served guide, companion or generated client in use read or wrote it, and no tool schema, other contract or import outside benchhand-contracts referenced it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `record/seal-intent` document, so there is nothing to migrate.

## 0.2.0

`record/seal-intent.schema.json` (version `0.2.0`) is provisional. It is a seal intent, `.benchhand/staging/<job-id>/seal.json`, which a seal writes before its commit point (spec 003, FR-057, FR-059 and FR-060, analyze check C1). Recovery reads it to complete an interrupted seal without the database. The intent requires `version`, `manifest_sha256`, `build_digest` and `carried`, and refuses any other key. `carried` may be empty. Each carried check requires three fields:

- `kind`, which refers to the whole `BundleKind` of `record/bundle-manifest`. A `not` refuses `versions`, because a version is never a carried check.
- `subject`, one path segment with no NUL, never `.` or `..`.
- `staged_manifest_sha256`, the sha256 of the staged result's `manifest.json`.

The generated Python model drops the `not` rules and `uniqueItems`, so `benchhand_contracts.SealIntent` checks each intent it builds against the published schema. The seal writes `carried` in order of `kind`, then `subject`, with each pair once: a tool rule, not a schema rule. Spec 003 owns it. Migration note: none, because no file of this shape existed before.

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/seal-intent.schema.json` moves from 0.1.0 to 0.2.0.
