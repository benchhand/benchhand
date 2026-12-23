# `record/approve-decision` version history

`record/approve-decision.schema.json` (version `0.1.0`) is provisional and new. It holds the arguments of `record.approve_decision` and carries its write tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`): `op_id`, `id`, `decision_sha256`, `status` (`accepted` or `rejected`), `by` and `quote` (nonblank) and `channel` (`chat` or `app`). The payload is `Store.Result.DecisionReply` (design-v8.7 §5 Decisions, step 6; O18; bead `bhn-gp6tx.13`) [C-13]. Migration note: none, because the contract is new.
