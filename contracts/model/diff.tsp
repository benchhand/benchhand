// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/model/diff/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `model/diff.schema.json` moves from 0.3.0 to 0.4.0 (design-v8.7 §8 and §14 M4.4; bead `bhn-hdcaj.4`): the geometry diff from `builds/`. `DiffVersionSelector` gains a third member, `DiffSavedVersion`, a saved version's name such as `0.1.0`, beside the sealed label `v1` and `{staged: <job id>}`, so `a` and `b` of `DiffInput` and of `VersionDiffResult` take it. It is `store/manifest`'s `ManifestSemver` written out, with a bound of 256 characters, because `store/manifest` reaches `model/diff` through `provider/protocol`; `tests/test_kernel_contracts.py` checks that the two accept the same values. On a v8 project `model.diff` reads a saved version from its attached build, `<P>/builds/<V>`, read whole, with a receipt row for each part the version models: each part's STEP is the one the build's receipt lists. A staged build is refused there, since a job directory, such as one of some parts, is no attached build; the old layout still reads it. The descriptor is `v8_layout`, so the server that binds a v8 project lists it. The members are disjoint, a string that starts with `v`, one that starts with a digit, and an object, and every 0.3.0 instance is still valid, so the change widens the schema and raises the minor version. Migration note: none for a caller of the old layout; a v8 caller names `0.1.0` once its build is attached.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `model/diff.schema.json` moves from 0.2.0 to 0.3.0.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `model/diff.schema.json` 0.2.0 lets `model.diff` compare a staged build as well as a sealed version (spec 016, FR-039, FR-065): `a` and `b` of `DiffInput`, and of the result `VersionDiffResult`, are each a `DiffVersionSelector`, a `oneOf` of a `DiffVersion` label and a `DiffStagedBuildRef`, `{staged: <job id>}`, and refuse any other value. `DiffStagedBuildRef` is `model/export`'s `StagedBuildRef` written out, with `DiffJobId` as `jobs/job`'s `JobId`, because `model/export` and `jobs/job` each reach `model/diff` through `provider/protocol`, and a cycle of contracts breaks the generated models. `tests/test_kernel_contracts.py` checks that the two accept the same values. The branches are disjoint, a string and an object, and every label 0.1.0 accepted is still accepted, so the change widens the schema and raises the minor version. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `model/diff.schema.json` (version `0.1.0`) is provisional. Its root, `VersionDiffResult`, is the output of the `kernel/inspect` hook's `diff` operation and the payload of `model.diff`, and list item 30's edit loop reuses it unchanged (spec 016, FR-039 to FR-042). It requires `a` and `b`, version labels of at most 16 characters (`DiffVersion`, a bounded variant of `record/common` `version`), `parts`, at most 10,000, `budget_s`, 0 to 480, and `complete`, and refuses any other key. Each row of `parts` is a `DiffRow`, a `oneOf` of exactly the combinations of the data model's table (FR-041). A `DiffUnchangedRow` is `unchanged` by `hash` or `exact`, with no other field. A `DiffExactRow` is `changed` by `exact`, with `shared_mm3`, `a_only_mm3` and `b_only_mm3`. A `DiffApproximateRow` is `changed` by `approximate` and adds `pitch_mm` to them. A `DiffPresenceRow` is `added` or `removed`, with no method and no field. A `DiffUnknownRow` is `unknown` by `unknown`, with its `reason`, `budget` or `provider_failed`, and no volume. A `DiffErrorRow` is `error` by the method that failed, with its `message` of at most 4,000 characters. An `if` makes `complete` false when a row is approximate, unknown or an error, and true otherwise. The result has no verdict (IR-201). Spec 016 owns it. Migration note: none, because no message of this shape existed before.\n
        `model/diff.schema.json` 0.1.0 also holds `DiffInput`, the arguments of `model.diff`: `a` and `b`, two `DiffVersion` labels, and no other key (spec 016, FR-039, FR-065). It carries the `model.diff` descriptor, a read tool, `sync-or-job`, behind the flag `kernel-tools`, whose payload is the root `VersionDiffResult`. No release tag holds 0.1.0 yet, so the version stays. Migration note: none.
        """,
    }
  ]
)
namespace Models.Diff;

const ModelDiffTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.diff",
  title: "Compare two versions",
  description: "Compares two versions part by part, each a saved version, a sealed version or a staged build by its job id, and returns one row per part in either version. On a v8 project a saved version is read from its attached build, builds/<V>, and a version with no whole attached build is refused. A part whose STEP data sections hash equal is unchanged without a geometry comparison; a changed part gives its shared, A-only and B-only volumes by an exact partition under the time budget. A part the budget doesn't reach is approximate, with its voxel pitch, or unknown, never unchanged; a part whose comparison fails is an error row, and the diff goes on. Measures only and gives no verdict.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the version diff result (spec 016, FR-039 to FR-042). It is the payload of model.diff, which the host builds: the kernel/inspect hook's diff operation returns only the rows of the parts the host's fast path didn't settle, and the host merges them with its fast-path rows and adds the version labels, the budget in force and complete. List item 30's edit loop reuses it unchanged. One row per part in either version, ordered by part number. A part whose STEP data sections hash equal is unchanged by hash, without a geometry comparison, and one the exact partition finds equal is unchanged by exact; a changed part gives its shared, A-only and B-only volumes by an exact partition. A part only one version has is added or removed, with no method. A part the budget didn't reach is approximate, with its voxel pitch, or unknown, never unchanged. A part that failed is an error row, and the diff goes on. budget_s is the budget in force: the smaller of kernel.diff_time_budget_s and the host's remaining deadline less kernel.diff_reply_headroom_s, and 0 when nothing was left to run. complete is false exactly when a row is approximate, unknown or an error. The result measures and holds no verdict (IR-201) */
@summary("benchhand version diff result, provisional")
@id("https://benchhand.dev/contracts/model/diff.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
@extension(
  "if",
  #{
    properties: #{
      parts: #{
        contains: #{
          anyOf: #[
            #{
              required: #["method"],
              properties: #{ method: #{ `const`: "approximate" } },
            },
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
  /** The earlier version, as the call named it */
  a: DiffVersionSelector;

  /** The later version, as the call named it */
  b: DiffVersionSelector;

  /** One row per part in either version, ordered by part number: at most 10,000, twice spec 006's budget of 5,000 occurrences */
  @maxItems(10000)
  parts: DiffRow[];

  /** The budget in force for the exact partition, in seconds, at most kernel.diff_time_budget_s's ceiling of 480 */
  @minValue(0)
  @maxValue(480)
  budget_s: float64;

  /** false when any row is approximate, unknown or an error, and true otherwise */
  complete: boolean;
}

/** The arguments of model.diff: the two versions to compare, a the earlier and b the later, each a saved version, a sealed version or a staged build by its job id (FR-039, FR-065). The host resolves each once per call. It carries the ModelDiffTool descriptor, and its payload is VersionDiffResult */
@extension("x-tool", ModelDiffTool)
@extension("x-tool-payload", VersionDiffResult)
model DiffInput {
  a: DiffVersionSelector;
  b: DiffVersionSelector;
}

/** A version model.diff compares: a sealed version by its label, a saved version by its name, or a staged build by its job id, as model/export's VersionSelector names it (FR-065) */
@oneOf
union DiffVersionSelector {
  DiffVersion,
  DiffSavedVersion,
  DiffStagedBuildRef,
}

/** A saved version's name, such as 0.1.0: store/manifest's ManifestSemver, written out because store/manifest reaches model/diff through provider/protocol, bounded to 256 characters. tests/test_kernel_contracts.py checks that the two accept the same values */
@pattern("^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)(-(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(\\.(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?$")
@maxLength(256)
scalar DiffSavedVersion extends string;

/** A staged build, by the job id that names its folder under .benchhand/staging/. It is model/export's StagedBuildRef, written out because model/diff can't refer to model/export or jobs/job: each reaches model/diff through provider/protocol, and a cycle of contracts breaks the generated models. tests/test_kernel_contracts.py checks that the two accept the same values */
model DiffStagedBuildRef {
  staged: DiffJobId;
}

/** A job id, as jobs/job's JobId: a letter or digit, then up to 63 letters, digits, _ or - */
@pattern("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
@maxLength(64)
scalar DiffJobId extends string;

/** A built version label of at most 16 characters: Records.Common.version, bounded */
@maxLength(16)
scalar DiffVersion extends Records.Common.version;

/** One part's row: one of the combinations data-model.md's table lists, and no other (FR-041). unchanged by hash or exact, with no field; changed by exact, with the three volumes; changed by approximate, with the three volumes and the pitch; added or removed, with no method and no field; unknown by unknown, with its reason; error by the method that failed, with its message */
@oneOf
union DiffRow {
  DiffUnchangedRow,
  DiffExactRow,
  DiffApproximateRow,
  DiffPresenceRow,
  DiffUnknownRow,
  DiffErrorRow,
}

/** A part that didn't change: by hash when its STEP data sections hash equal, or by exact when the partition found no A-only and no B-only volume */
model DiffUnchangedRow {
  pn: Records.Common.pn;
  state: "unchanged";
  method: DiffUnchangedMethod;
}

/** How an unchanged part was decided */
union DiffUnchangedMethod {
  "hash",
  "exact",
}

/** A changed part, compared by the exact partition, a common and two cuts */
model DiffExactRow {
  pn: Records.Common.pn;
  state: "changed";
  method: "exact";
  ...DiffVolumes;
}

/** A changed part the exact partition's budget didn't reach, compared by a voxel count at a stated pitch */
model DiffApproximateRow {
  pn: Records.Common.pn;
  state: "changed";
  method: "approximate";
  ...DiffVolumes;

  /** The voxel pitch, in mm */
  @minValueExclusive(0)
  pitch_mm: float64;
}

/** A part only one version has: added when only version b has it, removed when only version a has it. No comparison runs, so the row has no method */
model DiffPresenceRow {
  pn: Records.Common.pn;
  state: DiffPresenceState;
}

/** Which version alone has the part */
union DiffPresenceState {
  "added",
  "removed",
}

/** A part with no comparison: budget when the budget ran out before or during its exact operation or its fallback didn't fit, provider_failed when the provider died or missed its deadline */
model DiffUnknownRow {
  pn: Records.Common.pn;
  state: "unknown";
  method: "unknown";
  reason: DiffUnknownReason;
}

/** Why a part has no comparison */
union DiffUnknownReason {
  "budget",
  "provider_failed",
}

/** A part whose comparison failed; the diff went on */
model DiffErrorRow {
  pn: Records.Common.pn;
  state: "error";
  method: DiffErrorMethod;

  /** The failure, as text, of 1 to 4,000 characters */
  @minLength(1)
  @maxLength(4000)
  message: string;
}

/** The comparison that failed: the hash, the exact partition or the voxel count */
union DiffErrorMethod {
  "hash",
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
      #{ pn: "LMP-0002", state: "unchanged", method: "exact" },
      #{
        pn: "LMP-0003",
        state: "changed",
        method: "exact",
        shared_mm3: 41250.5,
        a_only_mm3: 0.0,
        b_only_mm3: 1820.25,
      },
      #{ pn: "LMP-0007", state: "added" }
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

@@example(DiffInput, #{ a: "v3", b: "v4" });
@@example(DiffInput, #{ a: "v4", b: #{ staged: "build-01JDQ4" } });
@@example(DiffInput, #{ a: "0.1.0", b: "0.1.1" });

@@example(
  DiffUnchangedRow,
  #{ pn: "LMP-0001", state: "unchanged", method: "hash" }
);
@@example(
  DiffExactRow,
  #{
    pn: "LMP-0003",
    state: "changed",
    method: "exact",
    shared_mm3: 41250.5,
    a_only_mm3: 0.0,
    b_only_mm3: 1820.25,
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
@@example(DiffPresenceRow, #{ pn: "LMP-0002", state: "removed" });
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
