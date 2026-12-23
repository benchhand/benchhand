# `store/one-path-plan` version history

`store/one-path-plan.schema.json` (version `0.1.0`) is provisional and new. Its root, `OnePathPlan`, is a one-path write's `plan.json` in `.benchhand/tmp/write-<ulid>/`, beside the goal's bytes (design-v8.7 §5, One-path writes; bead `bhn-gp6tx.3`). It names the path relative to the project folder, the sha256 of the bytes the caller read there or `absent`, the goal's sha256, the call's `op_id` and an id the write allocated, under the format `benchhand.plan/1`. Migration note: none, because the contract is new.
