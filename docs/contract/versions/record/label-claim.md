# `record/label-claim` version history

`record/label-claim.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/record/label-claim.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-dvcjf.7` (M5.7, slice h, dead contracts), at x-version `0.2.0`. No shipped code, tool, route, generated client in use or test of real behaviour read or wrote it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `record/label-claim` document, so there is nothing to migrate.

## 0.2.0

`record/label-claim.schema.json` (version `0.2.0`) is provisional. It is a label claim, `.benchhand/sealed/versions/<V>.<sha12>.claim.json`, which a seal writes beside its version folder (spec 003, FR-016, FR-024 and FR-059, owner answer 003-Q1). `<sha12>` is the first 12 hex digits of `manifest_sha256`. The claim requires three fields and refuses any other key:

- `version`, the label
- `manifest_sha256`, the version digest
- `build_digest`, the build digest

Two seals of one label leave two claims with different file names. A git merge keeps both, and validation can name each seal. Spec 003 owns it. Migration note: none, because no file of this shape existed before.

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/label-claim.schema.json` moves from 0.1.0 to 0.2.0.
