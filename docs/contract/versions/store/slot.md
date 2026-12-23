# `store/slot` version history

`store/slot.schema.json` (version `0.1.0`) is provisional and new. Its root, `SlotRecord`, is the record `.benchhand/recovered/<plan-ulid>/<attempt-ulid>.json` that a write writes before it renames a path into that slot: the path, the plan's kind and direction, the start sha256 and mode, the commit that holds start or `none`, and the time, under the format `benchhand.slot/1` (design-v8.7 §5, Write plans step 2; bead `bhn-gp6tx.3`). Migration note: none, because the contract is new.
