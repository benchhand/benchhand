# `store/save-result` version history

`store/save-result.schema.json` (version `0.1.0`) is provisional and new. Its root, `SaveResultRecord`, is the blob that `<P>/results/<wt>/<op_id>` names once a named save finishes, so a retry with the same `op_id` returns the same version and disposition (design-v8.7 §§3, 5 Named save step 9; bead `bhn-gp6tx.9`). It holds `format` (`benchhand.save-result/1`), `op_id`, `kind`, `at` and `reply`: the version, its tag, the tag object, the version commit, `base` and the `disposition` of `store/pending-save`. Migration note: none, because the contract is new.
