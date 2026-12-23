# `record/seal-intent` version history

`record/seal-intent.schema.json` (version `0.2.0`) is provisional. It is a seal intent, `.benchhand/staging/<job-id>/seal.json`, which a seal writes before its commit point (spec 003, FR-057, FR-059 and FR-060, analyze check C1). Recovery reads it to complete an interrupted seal without the database. The intent requires `version`, `manifest_sha256`, `build_digest` and `carried`, and refuses any other key. `carried` may be empty. Each carried check requires three fields:

- `kind`, which refers to the whole `BundleKind` of `record/bundle-manifest`. A `not` refuses `versions`, because a version is never a carried check.
- `subject`, one path segment with no NUL, never `.` or `..`.
- `staged_manifest_sha256`, the sha256 of the staged result's `manifest.json`.

The generated Python model drops the `not` rules and `uniqueItems`, so `benchhand_contracts.SealIntent` checks each intent it builds against the published schema. The seal writes `carried` in order of `kind`, then `subject`, with each pair once: a tool rule, not a schema rule. Spec 003 owns it. Migration note: none, because no file of this shape existed before.
