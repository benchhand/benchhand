// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/model/diff/")
namespace Models.Diff;

/** Provisional: the version diff result (spec 016, FR-039 to FR-042). It is the output of the kernel/inspect hook's diff operation and the payload of model.diff, and list item 30's edit loop reuses it unchanged. One row per part in either version, ordered by part number. A part whose STEP data sections hash equal is unchanged by hash, without a geometry comparison; a changed part gives its shared, A-only and B-only volumes by an exact partition. A part the budget didn't reach is approximate, with its voxel pitch, or unknown, never unchanged. A part that failed is an error row, and the diff goes on. budget_s is the budget in force: the smaller of kernel.diff_time_budget_s and the host's remaining deadline less kernel.diff_reply_headroom_s, and 0 when nothing was left to run. complete is false exactly when a row is approximate, unknown or an error. The result measures and holds no verdict (IR-201) */
@summary("benchhand version diff result, provisional")
@id("https://benchhand.github.io/benchhand/contracts/model/diff.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension(
  "if",
  #{
    properties: #{
      parts: #{
        contains: #{
          anyOf: #[
            #{ properties: #{ method: #{ `const`: "approximate" } } },
            #{ properties: #{ state: #{ `enum`: #["unknown", "error"] } } }
          ],
        },
      },
    },
  }
)
@extension("then", #{ properties: #{ complete: #{ `const`: false } } })
@extension("else", #{ properties: #{ complete: #{ `const`: true } } })
model VersionDiffResult {
  /** The earlier version */
  a: Records.Common.version;

  /** The later version */
  b: Records.Common.version;

  /** One row per part in either version, ordered by part number */
  parts: DiffRow[];

  /** The budget in force for the exact partition, in seconds */
  @minValue(0)
  budget_s: float64;

  /** false when any row is approximate, unknown or an error, and true otherwise */
  complete: boolean;
}

/** One part's row. Each state takes only its methods and fields: unchanged, added and removed by hash carry no volumes; unchanged or changed by exact or approximate carry the three volumes, and approximate its pitch too; unknown carries its reason and no volume; error carries its message */
@oneOf
union DiffRow {
  DiffHashRow,
  DiffExactRow,
  DiffApproximateRow,
  DiffUnknownRow,
  DiffErrorRow,
}

/** A part decided without a geometry comparison: unchanged when its STEP data sections hash equal, added when only version b has it, removed when only version a has it */
model DiffHashRow {
  pn: Records.Common.pn;
  state: "unchanged" | "added" | "removed";
  method: "hash";
}

/** A part compared by the exact partition, a common and two cuts */
model DiffExactRow {
  pn: Records.Common.pn;
  state: "unchanged" | "changed";
  method: "exact";
  ...DiffVolumes;
}

/** A part the exact partition's budget didn't reach, compared by a voxel count at a stated pitch */
model DiffApproximateRow {
  pn: Records.Common.pn;
  state: "unchanged" | "changed";
  method: "approximate";
  ...DiffVolumes;

  /** The voxel pitch, in mm */
  @minValueExclusive(0)
  pitch_mm: float64;
}

/** A part with no comparison: budget when the budget ran out before or during its exact operation, provider_failed when the provider died or missed its deadline */
model DiffUnknownRow {
  pn: Records.Common.pn;
  state: "unknown";
  method: "unknown";
  reason: "budget" | "provider_failed";
}

/** A part whose comparison failed; the diff went on */
model DiffErrorRow {
  pn: Records.Common.pn;
  state: "error";
  method: DiffErrorMethod;

  /** The failure, as text */
  @minLength(1)
  message: string;
}

/** The comparison that failed: the exact partition or the voxel count */
union DiffErrorMethod {
  "exact",
  "approximate",
}

/** The partition of a part's volume */
alias DiffVolumes = {
  /** The volume both versions hold, in mm³ */
  @minValue(0)
  shared_mm3: float64;

  /** The volume only version a holds, in mm³ */
  @minValue(0)
  a_only_mm3: float64;

  /** The volume only version b holds, in mm³ */
  @minValue(0)
  b_only_mm3: float64;
};

@@example(
  VersionDiffResult,
  #{
    a: "v3",
    b: "v4",
    parts: #[
      #{ pn: "LMP-0001", state: "unchanged", method: "hash" },
      #{
        pn: "LMP-0003",
        state: "changed",
        method: "exact",
        shared_mm3: 41250.5,
        a_only_mm3: 0.0,
        b_only_mm3: 1820.25,
      },
      #{ pn: "LMP-0007", state: "added", method: "hash" }
    ],
    budget_s: 25.0,
    complete: true,
  }
);
@@example(
  VersionDiffResult,
  #{
    a: "v4",
    b: "v5",
    parts: #[
      #{
        pn: "LMP-0003",
        state: "changed",
        method: "approximate",
        shared_mm3: 41000.0,
        a_only_mm3: 250.0,
        b_only_mm3: 1750.0,
        pitch_mm: 0.5,
      },
      #{
        pn: "LMP-0004",
        state: "unknown",
        method: "unknown",
        reason: "budget",
      },
      #{
        pn: "LMP-0005",
        state: "error",
        method: "exact",
        message: "BRepAlgoAPI_Cut failed",
      }
    ],
    budget_s: 3.0,
    complete: false,
  }
);

@@example(DiffHashRow, #{ pn: "LMP-0002", state: "removed", method: "hash" });
@@example(
  DiffExactRow,
  #{
    pn: "LMP-0003",
    state: "unchanged",
    method: "exact",
    shared_mm3: 41250.5,
    a_only_mm3: 0.0,
    b_only_mm3: 0.0,
  }
);
@@example(
  DiffApproximateRow,
  #{
    pn: "LMP-0003",
    state: "changed",
    method: "approximate",
    shared_mm3: 41000.0,
    a_only_mm3: 250.0,
    b_only_mm3: 1750.0,
    pitch_mm: 0.5,
  }
);
@@example(
  DiffUnknownRow,
  #{
    pn: "LMP-0004",
    state: "unknown",
    method: "unknown",
    reason: "provider_failed",
  }
);
@@example(
  DiffErrorRow,
  #{
    pn: "LMP-0005",
    state: "error",
    method: "approximate",
    message: "the voxel count ran out of memory",
  }
);
