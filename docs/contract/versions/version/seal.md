# `version/seal` version history

`version/seal.schema.json` is no longer published. This page keeps its history, which was generated from the `x-history` in `contracts/version/seal.tsp` until the contract was removed.

## Removed

Removed by bead `bhn-dvcjf.7` (M5.7, slice h, dead contracts), at x-version `0.6.0`. No shipped code, tool, route, generated client in use or test of real behaviour read or wrote it. The last release tag that held it is `rc/v0.3.0-rc.10`. Every reachable release tag was a prerelease, so lead decision D23 allowed the removal ([versioning](../../versioning.md#removing-a-contract)). Migration note: nothing reads a `version/seal` document, so there is nothing to migrate.

## 0.6.0

`version/seal.schema.json` 0.6.0 removes the `VersionSealTool` descriptor from its root, so the tool registry no longer holds `version.seal` and no surface serves it (design-v8.7 §13 and §14, M5.7b; bead `bhn-dvcjf.7`). The published schema doesn't change, but the registry entry that 0.3.0 added goes, which is breaking, so the 0.x contract takes a minor bump. The shapes stay, historical, until M5.7h removes the contract. Its descriptions and examples are historical: they describe the removed tool. Migration note: a call to `version.seal` is refused as an unknown tool (`chain.dispatch.unknown_tool`); a v8 project saves a version with `version.save`.

## 0.5.0

`version/seal.schema.json` (version `0.5.0`) is provisional. Its root, `VersionSealInput`, is the arguments of `version.seal`: an optional `idempotency_key` and no other key (spec 003, FR-050). The key is spec 004's `IdempotencyKey` scalar from `jobs/job`, by `$ref` alone, so its pattern and length live in the jobs contract only (spec 004, FR-026). The root carries the `VersionSealTool` descriptor, whose key field is `idempotency_key`. Its `$defs` hold the payload, `VersionSealPayload` (spec 003, FR-030, FR-050, FR-057, FR-058, FR-060 and FR-064). It requires `version`, `path`, `manifest_sha256`, `build_digest`, `carried`, `not_carried`, `managed_files_restored` and `staging_removed`, with `staging_retained_bytes` and `recovered` optional, and `recovered` requires `version` and `completed`. Its `path` is only ever `.benchhand/sealed/versions/<V>`, the `version_folder` pattern, so a payload naming `hw/versions/<V>` is refused:

- A `carried` entry is a seal intent's carried check, its `kind` from `record/bundle-manifest`'s `BundleKind`, with its `sealed_path` under `.benchhand/sealed/`. An object-level `if` refuses `kind` `versions`, so `kind` stays a plain `$ref`.
- A `not_carried` entry is a carried check's three fields with a `reason`: `other_build`, `changed_input`, `manifest_unverified` or `writer_unverified`. An `if` in its `allOf` refuses `kind` `versions`, as in a `carried` entry. An `if` requires `changed_inputs` when the reason is `changed_input` and refuses it otherwise, and a `not` refuses a changed input that holds a NUL.
- `managed_files_restored` lists `.benchhand/.gitignore` or `.benchhand/.gitattributes`, each at most once.
- `staging_removed` lists job ids, and `staging_retained_bytes`, when present, is a non-negative integer.
- `recovered` names the version label of the interrupted seal this seal completed, and `completed` lists each recovery step the seal performed on it: `claim`, `carried_checks`, `managed_files` or `staging_cleanup`, each at most once (spec 003, FR-060 and data-model.md, `version.seal`; bead bhn-8r96). A step the interrupted seal had already finished is not listed, so the list is empty when recovery found every step done. The stub of 0.1.0 is gone. The tool lists the steps in the order of FR-060, which the schema doesn't check.

The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `version/seal.schema.json` moves from 0.4.1 to 0.5.0.

## 0.4.1

`version/seal.schema.json` 0.4.1 states what `staging_retained_bytes` counts (bead bhn-edsas; spec 003, FR-064): the sum of the `output_bytes` that each staged build the cleanup left in staging records in its `build.json`, from `record/staged-build` 0.2.0. The field stays absent when anything else is left in staging, such as a folder without `build.json` or a `build.json` that records no size, or when the cleanup stopped, so it is never a partial sum. Only the description changed, so the patch version goes up. Migration note: none.

## 0.4.0

`version/seal.schema.json` 0.4.0 makes `staging_retained_bytes` optional (bead bhn-5tze; spec 003, FR-064). FR-064 lets the seal report the bytes staging still holds only from sizes it already knows and forbids walking staging to count them, and neither `build.json` nor the job record holds a size yet, so the seal leaves the field out. The change is breaking for a reader that relied on the field, and while the contract is at 0.x a breaking change needs a minor bump. Migration note: a reader treats an absent `staging_retained_bytes` as not known, never as 0. Nothing produced a 0.3.0 payload yet, because the seal tool's body isn't built.

## 0.3.0

`version/seal.schema.json` 0.3.0 adds the optional `idempotency_key` to `VersionSealInput` and the `VersionSealTool` descriptor on its root, as the `x-tool` extension, with `x-tool-payload` naming `VersionSealPayload` (spec 003, FR-050 and B10; plan-review C6; spec 011, research R2). Key and descriptor land in one change, as C6 requires. The values are data-model.md's: access `write`, stage-gate class `seal`, mode `sync-or-job`, key field `idempotency_key`, phase 3, no flag, and all four annotations false. A new optional input field and a new registry entry are additive, so the minor version goes up, and the breaking-change check finds no breaking change. As with `version.parts`, a placeholder body satisfies the registry's body check (spec 011, FR-070) but is never listed or dispatched: no surface offers `version.seal`, and a call to it is refused as an unknown tool until its body lands. Migration note: a caller that sent `{}` still validates; a caller may now send `idempotency_key`.

## 0.2.0

`version/seal.schema.json` 0.2.0 adds the required `recovered.completed` (bead bhn-8r96). A 0.1.0 `recovered` without it is now refused, which is a minor version for a 0.x contract. Nothing produced a 0.1.0 `recovered` yet, because the seal tool isn't built, so no message needs migrating.

The generated Python models of both payloads drop the `if`, `then`, `else` and `not` rules: datamodel-code-generator translates none of them, and enforcing `kind` in the model would mean a narrowed copy of `BundleKind`. The published schema refuses what the models drop, and `tests/test_contracts.py` pins that refusal for the prototype `path`, for `kind` `versions` and for the `build_digest` rule. From `version/parts` 0.2.0 and `version/seal` 0.3.0 the validation step checks each `version.parts` and `version.seal` payload against its published schema at run time, because each tool's descriptor registers its payload. A payload the schema refuses, such as a `carried` or `not_carried` entry of `kind` `versions`, is withheld: the result is an error with a `chain.validation.result_invalid` finding. Each contract goes to `1.0.0` with its tool's public registration once the tool is implemented. Spec 003 owns them. Migration note: none, because no message of this shape existed before.
