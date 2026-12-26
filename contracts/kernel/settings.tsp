// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/kernel/settings/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `kernel/settings.schema.json` 0.5.0 returns `diff_time_budget_s` and `diff_reply_headroom_s` to `KernelSettings`, as optional integers of at least 1, with the defaults 30 and 5 that 0.3.0 had (bead `bhn-hdcaj.4`, M4.4; the retirement of 0.4.0, bead `bhn-04j49`). `model.diff` reads both again: the most time a diff's exact partition may take, and the time kept for its reply before the host's deadline. Both are limits in the registry again, with the old ceilings 480 and 80. The change is additive, so the minor version goes up. Migration note: none, because a `0.4.0` file that leaves them out gets the defaults. A file that kept them no longer gets the `settings.retired_key` warning.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `kernel/settings.schema.json` 0.4.0 removes `diff_time_budget_s` and `diff_reply_headroom_s` from `KernelSettings` (bead `bhn-04j49`; the limits re-measure of bead `bhn-3muc.1`). `model.diff` isn't built, so nothing read either value, and `benchhand config set` took a value that did nothing. A diff's budget and headroom return as settings when `model.diff` reads them. The config loader warns `settings.retired_key` for each key and drops it, so an older file keeps loading. Migration note: delete `diff_time_budget_s` and `diff_reply_headroom_s` from the `[kernel]` table; a file that keeps them still loads.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `kernel/settings.schema.json` 0.3.0 adds two optional integers to `KernelSettings`, each with a minimum of 1 (bead `bhn-unu8x`): `source_max_files`, default 4096, the most source files of one part's build request, and `source_max_bytes`, default 268435456, the most bytes of them. The limit registry holds their ceilings, 10,000 (the protocol's bound of `KernelPartSources.files`) and 4,294,967,296 (the job's bound of one source). A request over either is refused before it is sent with `build.sources_too_large`, never cut. Migration note: none: a `kernel` table that 0.2.0 accepted still validates and reads the defaults.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `kernel/settings.schema.json` (version `0.2.0`) is provisional. Its root, `KernelSettings`, is the kernel table of `benchhand.toml`, which spec 009 composes into its settings contract (spec 016, FR-051; research R11). Its three optional integers each have a minimum of 1: `build_workers`, default 4, `diff_time_budget_s`, default 30, and `diff_reply_headroom_s`, default 5. The limit registry holds their ceilings, 64, 480 and 80. Spec 016 owns it. Migration note: none, because no table of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `kernel/settings.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Kernel.Settings;

/** Provisional: the kernel table of the user's and the project's benchhand.toml, which spec 009 composes into its settings contract (spec 016, FR-018, FR-040, FR-051; research R11). Every field is an entry of the limit registry, which holds its ceiling; the schema holds only its default and its minimum. The ceilings are 64 for build_workers, 480 for diff_time_budget_s and 80 for diff_reply_headroom_s, 16 times each default, and 10,000 for source_max_files and 4 GiB for source_max_bytes. Precedence is plain within the ceiling (ADR-0024, amendment). Every default is an estimate */
@summary("benchhand kernel settings, provisional")
@id("https://benchhand.dev/contracts/kernel/settings.schema.json")
@extension("x-version", "0.5.0")
@extension("x-status", "provisional")
model KernelSettings {
  /** The part builds that run at once in one kernel provider; the pool caps it at use by the CPU count and the number of parts (FR-018) */
  @minValue(1)
  build_workers?: integer = 4;

  /** The most time a diff's exact partition may take, in seconds; the budget in force is also capped by the host's remaining deadline less diff_reply_headroom_s (FR-040) */
  @minValue(1)
  diff_time_budget_s?: integer = 30;

  /** The time kept between the diff budget's end and the host's deadline for the reply, in seconds (FR-040) */
  @minValue(1)
  diff_reply_headroom_s?: integer = 5;

  /** The most source files of one part's build request: each file below the part's folder and `lib/`, which its kernel reads, checks and copies. A part over it is refused before dispatch with build.sources_too_large. The default is what a 1 MiB kernel worker frame holds at about 256 bytes of path and sha256 for each file; the ceiling is the protocol's 10,000 (bead bhn-unu8x) */
  @minValue(1)
  source_max_files?: integer = 4096;

  /** The most bytes of the source files of one part's build request, in bytes. A part over it is refused before dispatch with build.sources_too_large. The default is the evidence job threshold, 256 MiB; the ceiling is the job's 4 GiB bound of one source (bead bhn-unu8x) */
  @minValue(1)
  source_max_bytes?: integer = 268435456;
}

@@example(KernelSettings, #{});
@@example(
  KernelSettings,
  #{
    build_workers: 8,
    diff_time_budget_s: 60,
    diff_reply_headroom_s: 10,
    source_max_files: 2048,
    source_max_bytes: 134217728,
  }
);
