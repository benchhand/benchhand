// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/kernel/settings/")
namespace Kernel.Settings;

/** Provisional: the kernel table of the user's and the project's benchhand.toml, which spec 009 composes into its settings contract (spec 016, FR-018, FR-040, FR-051; research R11). Every field is an entry of the limit registry, which holds its ceiling; the schema holds only its default and its minimum. The ceilings are 64 for build_workers, 480 for diff_time_budget_s and 80 for diff_reply_headroom_s, 16 times each default. Precedence is plain within the ceiling (ADR-0024, amendment). Every default is an estimate */
@summary("benchhand kernel settings, provisional")
@id("https://benchhand.github.io/benchhand/contracts/kernel/settings.schema.json")
@extension("x-version", "0.1.0")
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
}

@@example(KernelSettings, #{});
@@example(
  KernelSettings,
  #{ build_workers: 8, diff_time_budget_s: 60, diff_reply_headroom_s: 10 }
);
