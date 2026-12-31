# `policy/contribution` version history

`policy/contribution.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/policy/contribution.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-dvcjf.7` (M5.7, slice h, dead contracts), at x-version `0.2.0`. No shipped code, tool, route, generated client in use or test of real behaviour read or wrote it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `policy/contribution` document, so there is nothing to migrate.

## 0.2.0

`policy/contribution.schema.json` (version `0.2.0`) is provisional. It is what a policy provider adds to the flow ([policy](../../policy.md#provider-contributions)). Phase 2 builds the merge in the flow interpreter, in the composition the owner decided on 2026-11-27 (ADR-0020, "Open items"), and the provider protocol's `policy/evaluate` result doesn't refer to it yet. Version `0.1.1` changes only its example, with no shape change (bead `bhn-eosu`). Its `design_freeze` requirement now reads `record.bom.reconciled`, a field the gate scope declares. It replaces `record.verification`, which `Flow.Activation.RecordFacts` doesn't hold. Migration note: none.

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `policy/contribution.schema.json` moves from 0.1.1 to 0.2.0.
