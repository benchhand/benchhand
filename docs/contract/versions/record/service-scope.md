# `record/service-scope` version history

`record/service-scope.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/record/service-scope.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-dvcjf.7` (M5.7, slice h, dead contracts), at x-version `0.2.0`. No shipped code, tool, route, generated client in use or test of real behaviour read or wrote it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `record/service-scope` document, so there is nothing to migrate.

## 0.2.0

`record/service-scope.schema.json` (version `0.2.0`) is provisional. It is the service-class table, which ships once as package data, `benchhand_core/record/evidence/data/service-scope.yaml` (spec 007, FR-032, research R2). It requires `always_in_scope`, a list of obligation family prefixes, and `classes`, which maps each service class to a `ServiceClassPolicy`. A policy requires five fields and refuses any other key:

- `families`, a list of family prefixes, or `all`
- `levels` and `claims`, each a non-empty set of `record/common`'s `evidence_level`
- `trial` and `waivers`, each a boolean

A class key must be a `record/common` `service_class`, and a `not` refuses `unknown`. That the keys are every other class is a loader rule, not a schema rule. The generated Python model drops the `not` and `uniqueItems`, so a reader checks the file with `benchhand_contracts.violations`. It is provisional because the prototype's PR #347 changes the service-class scope, and a port of that PR is expected to change the table. Spec 007 owns it. Migration note: none, because no record holds the table.

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/service-scope.schema.json` moves from 0.1.0 to 0.2.0.
