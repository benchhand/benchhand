# `record/label-claim` version history

`record/label-claim.schema.json` (version `0.2.0`) is provisional. It is a label claim, `.benchhand/sealed/versions/<V>.<sha12>.claim.json`, which a seal writes beside its version folder (spec 003, FR-016, FR-024 and FR-059, owner answer 003-Q1). `<sha12>` is the first 12 hex digits of `manifest_sha256`. The claim requires three fields and refuses any other key:

- `version`, the label
- `manifest_sha256`, the version digest
- `build_digest`, the build digest

Two seals of one label leave two claims with different file names. A git merge keeps both, and validation can name each seal. Spec 003 owns it. Migration note: none, because no file of this shape existed before.
