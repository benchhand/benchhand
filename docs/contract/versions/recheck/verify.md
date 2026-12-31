# `recheck/verify` version history

`recheck/verify.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/recheck/verify.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-dvcjf.7` (M5.7, slice h, dead contracts), at x-version `0.3.0`. No shipped code, tool, route, generated client in use or test of real behaviour read or wrote it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `recheck/verify` document, so there is nothing to migrate. Its tool, `recheck.verify`, went in M5.7b with the rest of the old tools.

## 0.3.0

`recheck/verify.schema.json` 0.3.0 removes the `recheckVerifyTool` descriptor from `RecheckVerifyArguments`, so the tool registry no longer holds `recheck.verify` and no surface serves it (design-v8.7 §13 and §14, M5.7b; bead `bhn-dvcjf.7`). The published schema doesn't change, but the registry entry goes, which is breaking, so the 0.x contract takes a minor bump. The shapes stay, historical, until M5.7h removes the contract. Its descriptions and examples are historical: they describe the removed tool. Migration note: a call to `recheck.verify` is refused as an unknown tool (`chain.dispatch.unknown_tool`); v8 has no recheck stamp to verify.

## 0.2.0

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `recheck/verify.schema.json` moves from 0.1.0 to 0.2.0.

## 0.1.0

`selection/assess.schema.json`, `flow/impact.schema.json`, `recheck/stamp.schema.json` and `recheck/verify.schema.json` (each version `0.1.0`) are provisional. They hold the arguments of spec 013's four tools and carry their descriptors (spec 013, FR-039, FR-042 and FR-064; research R12). Each descriptor is `sync`, with stage-gate class `none` and phase 3:

- `selection/assess`: its root, `SelectionAssessArguments`, is `NoArguments` and carries the read tool `selectionAssessTool`. The payload is `record/selection-assessment`.
- `flow/impact`: its root, `FlowImpactArguments`, requires `since_version`, a `record/common` `version`, and carries the read tool `flowImpactTool`. The payload is `record/change-impact`. The file sits in spec 001's `contracts/flow/` folder, and spec 013 owns it.
- `recheck/stamp`: its root, `RecheckStampArguments`, is `NoArguments`, because the tool stamps the staged record. It carries the write tool `recheckStampTool`. The payload is the written `record/recheck-stamp`.
- `recheck/verify`: its root, `RecheckVerdict`, is the payload. It requires `mode` (`staged` or `committed`), `required`, `status` (`pass`, `not_required` or `fail`), `changed_inputs`, `changed_inputs_omitted` and `findings`, and refuses any other key. An `if` ties `status` `not_required` to `required` false, and a `fail` requires at least one finding. `changed_inputs` lists `record/common` `project_path` values, sorted by path. The tool cuts the list at the fixed constant `RECHECK_MAX_CHANGED_INPUTS` in `benchhand_core.recheck.limits`, and the schema carries no bound. Its `$defs` entry `RecheckVerifyArguments` holds the optional `committed`, false by default, and carries the read tool `recheckVerifyTool`.

Each payload is a `$ref` to its owner's contract. No tool body or MCP binding exists yet, and spec 014 binds the tools in phase 3. Spec 013 owns the four contracts. Migration note: none, because no message of these shapes existed before.
