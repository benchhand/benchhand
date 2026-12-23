# `kernel/settings` version history

`kernel/settings.schema.json` (version `0.2.0`) is provisional. Its root, `KernelSettings`, is the kernel table of `benchhand.toml`, which spec 009 composes into its settings contract (spec 016, FR-051; research R11). Its three optional integers each have a minimum of 1: `build_workers`, default 4, `diff_time_budget_s`, default 30, and `diff_reply_headroom_s`, default 5. The limit registry holds their ceilings, 64, 480 and 80. Spec 016 owns it. Migration note: none, because no table of this shape existed before.
