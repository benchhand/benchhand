# `store/slot-check` version history

`store/slot-check.schema.json` (version `0.1.0`) is provisional and new. Its root, `SlotCheck`, is the check record `<attempt-ulid>.check.json` beside a slot: the displaced file's sha256, whether it equals start, and whether it was linked back to its path, under the format `benchhand.slot-check/1` (design-v8.7 §5, Write plans step 3; bead `bhn-gp6tx.3`). Migration note: none, because the contract is new.
