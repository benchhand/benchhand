# `record/trial` version history

`record/trial.schema.json` (version `0.1.0`) is provisional. It is `hw/trials.yaml`, the trials of a project (spec 001, FR-073; [the flow contract delta](../../flow-hybrid-delta.md)). It holds `trials`, at least one. A trial requires these fields and refuses any other key:

- `id`, such as `TRL-001`, and `requirement`, the requirement it verifies;
- `version`, the candidate version it ran on;
- `revision`, with `id`, a `Common.revision`, and `manifest_sha256`, the version digest of the trial's version;
- `specimen`, with `id`, a `Common.nonblank_text`, and `made_from`, the sealed bundle the specimen was made from: a `bundle` path, under `.benchhand/sealed/` or a legacy `hw/` path, and the sha256 of its `manifest.json`;
- `conditions` and `observed`, each a `Common.nonblank_text`;
- `result`, the new union `trial_result`: `pass`, `fail` or `inconclusive`.

It may also name a `decision`. The two sha256 values bind the revision and the specimen to seals, so validation can check that each is known. A name alone doesn't identify what was tested. Validation refuses a trial in these cases:

- the revision's digest isn't the verified digest of its version;
- the specimen's bundle doesn't verify, has another sha256 or is bound to another version.

The schema only checks that `revision.id` is a well-formed revision. Trials are due before freeze as well as before issue. A trial due before issue must name the revision being issued, `flow.release_purpose.revision`, and the release step checks that (bead `bhn-9fbb`). No sealed manifest records a specimen id, so the specimen is bound by its bundle only. Validation also refuses a trial whose seals it can't read, a cited decision with no readable record, and a trial id that the file repeats. The schema sets no maximum. Validation refuses more than 1,000 trials, and a `conditions` or `observed` longer than 4,000 characters. Spec 009's limit registry will hold both limits (bead `bhn-ektj`). Until a seal reader serves those checks (bead `bhn-sqtk`), validation refuses every trial as unverified. The release step decides which trials count (bead `bhn-9fbb`). Spec 001 owns the contract. Migration note: none, because no file of this shape existed before.
