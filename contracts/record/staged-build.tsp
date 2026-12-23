// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/staged-build/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `record/staged-build.schema.json` (version `0.3.0`) is provisional. It is `build.json`, the complete mark of a staged build under `.benchhand/staging/<job-id>/`, and its copy in the version that seals the build (spec 003, FR-054). It requires six fields: `job_id`, `completed_at`, `inputs`, `outputs`, `binaries` and `parts`, with `output_bytes` optional. `binaries` and `parts` may be empty, and the contract refuses any other key. Its sha256 in RFC 8785 canonical JSON is the build digest, a different value from the version digest. Spec 003 owns it. Migration note: none, because no file of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/staged-build.schema.json` moves from 0.2.0 to 0.3.0.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/staged-build.schema.json` 0.2.0 adds the optional `output_bytes`, a non-negative integer: the sum of the sizes in bytes of the build's outputs, which the build writer records (bead bhn-edsas; spec 003, FR-064). The seal sums it over the builds that its cleanup leaves in staging to report `staging_retained_bytes`, since FR-064 forbids walking staging to count. A new optional field is additive, so the minor version goes up. Migration note: a `build.json` written before 0.2.0 has no `output_bytes` and stays valid with its build digest unchanged; a reader takes its absence as not known, never as 0, so a seal that leaves such a build in staging reports no `staging_retained_bytes`.
        """,
    }
  ]
)
namespace Records.StagedBuild;

/** Provisional: build.json, the staged build manifest of .benchhand/staging/<job-id>/ and its copy in the version that seals the build. A build writes it last, as its complete mark. The build digest identifies the build: the sha256 of this document in RFC 8785 canonical JSON. It is a different value from a version digest, the sha256 of the raw bytes of a version's manifest.json. A staged build has no version label. Staged builds are ordered by completed_at, then by job_id, and a seal takes the latest. That each binaries entry and each part's output is a key of outputs is a tool rule, not a schema rule */
@summary("benchhand staged build manifest (build.json), provisional")
@id("https://benchhand.dev/contracts/record/staged-build.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model StagedBuildManifest {
  /** The build's job, which names its staging folder */
  job_id: Jobs.Job.JobId;

  /** When the build completed */
  completed_at: Jobs.Job.Timestamp;

  /** sha256 of each record file the build read, by its path relative to the record root */
  inputs: Record<Common.sha256>;

  /** sha256 of each output the build wrote, by its path relative to build/ */
  outputs: Record<Common.sha256>;

  /** The keys of outputs that are generated object-store binaries; empty when there are none */
  @uniqueItems
  binaries: BundleManifest.build_output_path[];

  /** The parts the build built, by PN; empty when there are none */
  parts: Record<BundleManifest.version_part>;

  /** The sum of the sizes in bytes of the outputs, as the build wrote them, so a seal can report what staging keeps without walking it; absent in a build.json that records no size, which a reader takes as not known, never as 0 */
  @minValue(0)
  output_bytes?: integer;
}

@@example(
  StagedBuildManifest,
  #{
    job_id: "build-01JDQ3",
    completed_at: "2026-11-28T09:30:00Z",
    inputs: #{
      `product.yaml`: "1111111111111111111111111111111111111111111111111111111111111111",
      `parts/LMP-0001/part.yaml`: "2222222222222222222222222222222222222222222222222222222222222222",
      `parts/LMP-0001/model.py`: "3333333333333333333333333333333333333333333333333333333333333333",
    },
    outputs: #{
      `parts/LMP-0001.step`: "4444444444444444444444444444444444444444444444444444444444444444",
      `assembly.step`: "5555555555555555555555555555555555555555555555555555555555555555",
    },
    binaries: #["parts/LMP-0001.step", "assembly.step"],
    parts: #{
      `LMP-0001`: #{
        source_sha256: "3333333333333333333333333333333333333333333333333333333333333333",
        outputs: #["parts/LMP-0001.step"],
      },
    },
    output_bytes: 2097152,
  }
);
@@example(
  StagedBuildManifest,
  #{
    job_id: "build-01JDQ4",
    completed_at: "2026-11-28T09:45:00Z",
    inputs: #{
      `product.yaml`: "1111111111111111111111111111111111111111111111111111111111111111",
    },
    outputs: #{
      `metrics.json`: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    },
    binaries: #[],
    parts: #{},
  }
);
