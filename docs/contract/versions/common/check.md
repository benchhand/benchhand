# `common/check` version history

`common/check.schema.json` 1.0.0 is new. It holds `check_id`, the one check id shape of a `checks_by_iteration` list, with the pattern that `flow/activation`'s `CheckId` held in 0.5.0. `flow/activation`'s `CheckId` is a bare `$ref` to it, and `record/bundle-manifest`'s `check` refers to it. A violation now names `common/check.schema.json#/$defs/check_id` as its schema path.
