# `record/staged-build` version history

`record/staged-build.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/record/staged-build.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-dvcjf.7` (M5.7, slice h, dead contracts), at x-version `0.3.0`. No shipped code, tool, route, generated client in use or test of real behaviour read or wrote it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `record/staged-build` document, so there is nothing to migrate.

## 0.3.0

`record/staged-build.schema.json` (version `0.3.0`) is provisional. It is `build.json`, the complete mark of a staged build under `.benchhand/staging/<job-id>/`, and its copy in the version that seals the build (spec 003, FR-054). It requires six fields: `job_id`, `completed_at`, `inputs`, `outputs`, `binaries` and `parts`, with `output_bytes` optional. `binaries` and `parts` may be empty, and the contract refuses any other key. Its sha256 in RFC 8785 canonical JSON is the build digest, a different value from the version digest. Spec 003 owns it. Migration note: none, because no file of this shape existed before.

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/staged-build.schema.json` moves from 0.2.0 to 0.3.0.

## 0.2.0

`record/staged-build.schema.json` 0.2.0 adds the optional `output_bytes`, a non-negative integer: the sum of the sizes in bytes of the build's outputs, which the build writer records (bead bhn-edsas; spec 003, FR-064). The seal sums it over the builds that its cleanup leaves in staging to report `staging_retained_bytes`, since FR-064 forbids walking staging to count. A new optional field is additive, so the minor version goes up. Migration note: a `build.json` written before 0.2.0 has no `output_bytes` and stays valid with its build digest unchanged; a reader takes its absence as not known, never as 0, so a seal that leaves such a build in staging reports no `staging_retained_bytes`.
