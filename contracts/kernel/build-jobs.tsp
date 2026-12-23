// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The internal child jobs of a build (spec 016, FR-057, FR-060, FR-061; research R16, R18; data-model.md,
// kernel/build-jobs): the build coordinator runs one kernel.build_parts job per kernel provider with parts to
// build, then one kernel.build_assemble job, under the parent model.build job. Each child input names its stage's
// params of Provider.Protocol.KernelBuildParams by $ref and copies no field of it; the child result states the
// provider's output without its paths. The two descriptors are private: x-tool-registry "internal" puts them in the internal
// tool registry, which only the build coordinator's chain loads, so no surface lists or dispatches them (FR-060).
// Spec 011's descriptor contract is unchanged. Each child kind is an own-tool kind of jobs/job, named after its
// descriptor with . read as / (FR-061).

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../provider/protocol.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/kernel/build-jobs/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `kernel/build-jobs.schema.json` (version `0.2.0`) is provisional. It holds a build's internal child jobs (spec 016, FR-057, FR-060 and FR-061; research R16 and R18; data-model.md, kernel/build-jobs). Its root, `BuildJobResult`, is the payload of both child descriptors. It holds `provider`, `kernel-cadquery` or `kernel-build123d`; `output`, a `BuildJobOutput` that holds no path; and `artifacts`. A `parts` output lists one `BuildJobPartResult` per part: the diagnostics of `provider/protocol`'s `KernelPartResult` without its `record`. An `assemble` output lists each model's name without its files. The host keeps those files, and the artifacts name them. `artifacts` holds at most 32,000 entries, each a `BuildJobArtifact`: the host's verified copy named by its `pn` or its `model`, with its `role`, its `sha256` and its `bytes`, and never a path. The host keeps the copies for the build coordinator, so `jobs.result` on a child is diagnostics only. `PartsJobInput` and `AssembleJobInput` each hold `parent_job_id`, a `jobs/job` `JobId`, the `provider` and `params`: `provider/protocol`'s `KernelBuildPartsInput` or `KernelBuildAssembleInput` by `$ref` alone, so no field of the protocol is copied, and each object is closed. Each carries its descriptor, `kernel.build_parts` or `kernel.build_assemble`: a write tool of execution mode `job` and stage-gate class `none`, behind the flag `kernel-tools`, whose payload is `BuildJobResult`. Each input also carries `x-tool-registry: internal`, so the generator writes the two descriptors into `benchhand_contracts/internal_tools/`, a registry of their own that only the build coordinator's chain loads: the public registry, which every surface's view is built from, holds neither, and spec 011's descriptor contract is unchanged. A model is named by `provider/protocol`'s `KernelModelName` by `$ref`. Spec 016 owns it. Migration note: none, because no message of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `kernel/build-jobs.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Kernel.BuildJobs;

const KernelBuildPartsTool: Tool.Descriptor.ToolDescriptor = #{
  name: "kernel.build_parts",
  title: "Build one provider's parts",
  description: "Internal: one child job of a model.build, which builds the parts one kernel provider owns through its kernel/build hook at the parts stage. Only the build coordinator of a running parent build starts it, through its own chain; no surface lists or dispatches it. Its payload names each verified artifact by part, role, sha256 and size, never by a path.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "job",
  phase: 4,
  flag: "kernel-tools",
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

const KernelBuildAssembleTool: Tool.Descriptor.ToolDescriptor = #{
  name: "kernel.build_assemble",
  title: "Assemble the built parts",
  description: "Internal: the last child job of a model.build, which writes each exported model's product and scene files through one kernel provider's kernel/build hook at the assemble stage, from the trees and the verified geometry of every part. Only the build coordinator of a running parent build starts it, through its own chain; no surface lists or dispatches it. Its payload names each verified artifact by model, role, sha256 and size, never by a path.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "job",
  phase: 4,
  flag: "kernel-tools",
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: a build's child jobs (spec 016, FR-060; research R18). The root is BuildJobResult, the payload of both internal descriptors: the provider's `kernel/build` output without any path, and the host's verified copy of each artifact by its part or model, its role, sha256 and size, never a path. The host keeps the copies for the build coordinator, so jobs.result on a child is diagnostics only. Each child input is a $defs entry that carries its descriptor */
@summary("A build's internal child jobs, provisional")
@id("https://benchhand.dev/contracts/kernel/build-jobs.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model BuildJobResult {
  provider: KernelProvider;

  /** What the provider replied, without any path: each part's diagnostics or each model's name, and the kernel */
  output: BuildJobOutput;

  /** Each verified artifact, at most 32,000: four per model of the largest assemble request */
  @maxItems(32000)
  artifacts: BuildJobArtifact[];
}

/** The provider's `kernel/build` output as a child's result states it: the same stage and kernel, and for each part or model what it says of itself, but never a path. The record path of a part and the files of a model stay with the host, which verified them: the artifacts name them by role, sha256 and size (FR-060; research R18) */
@oneOf
union BuildJobOutput {
  BuildJobPartsOutput,
  BuildJobAssembleOutput,
}

model BuildJobPartsOutput {
  stage: "parts";
  kernel: Provider.Protocol.KernelIdentity;

  /** One per requested part, in request order. A fail carries its error and a pass has none; neither carries a record path */
  @minItems(1)
  @maxItems(5000)
  parts: BuildJobPartResult[];
}

/** One part's build as the provider reported it, the diagnostics of provider/protocol's KernelPartResult and not its record's path */
@extension("if", #{ properties: #{ status: #{ `const`: "fail" } } })
@extension("then", #{ required: #["error"] })
@extension("else", #{ not: #{ required: #["error"] } })
model BuildJobPartResult {
  ...Provider.Protocol.KernelPartDiagnostics;
}

model BuildJobAssembleOutput {
  stage: "assemble";
  kernel: Provider.Protocol.KernelIdentity;

  /** One per tree, in request order; the files are named by the artifacts, not here */
  @minItems(1)
  @maxItems(8000)
  models: {
    `model`: Provider.Protocol.KernelModelName;
  }[];
}

/** One of the two kernel providers, by its manifest's name */
union KernelProvider {
  "kernel-cadquery",
  "kernel-build123d",
}

/** A parts child's arguments: its parent build job, its provider and the parts stage's params, which name the parts that provider builds (FR-057, FR-061). The coordinator checks before the start that the parent is running and this server's, and that the provider is a kernel provider, and refuses a mismatch with kernel.build_job_mismatch */
@extension("x-tool", KernelBuildPartsTool)
@extension("x-tool-payload", BuildJobResult)
@extension("x-tool-registry", "internal")
model PartsJobInput {
  parent_job_id: Jobs.Job.JobId;
  provider: KernelProvider;
  params: Provider.Protocol.KernelBuildPartsInput;
}

/** The assemble child's arguments: its parent build job, the provider that assembles and the assemble stage's params, the trees and the verified geometry of every leaf (FR-058, FR-061) */
@extension("x-tool", KernelBuildAssembleTool)
@extension("x-tool-payload", BuildJobResult)
@extension("x-tool-registry", "internal")
model AssembleJobInput {
  parent_job_id: Jobs.Job.JobId;
  provider: KernelProvider;
  params: Provider.Protocol.KernelBuildAssembleInput;
}

/** A verified artifact of a child: a part's or a model's, by its role, sha256 and size */
@oneOf
union BuildJobArtifact {
  BuildJobPartArtifact,
  BuildJobModelArtifact,
}

/** A part's verified file: step, glb, manufacture-step or record */
model BuildJobPartArtifact {
  pn: Provider.Protocol.KernelPartNumber;
  role: BuildJobArtifactRole;
  sha256: Provider.Protocol.Sha256;

  @minValue(0)
  bytes: integer;
}

/** An exported model's verified file: product-step, scene-step, product-glb or scene-glb */
model BuildJobModelArtifact {
  `model`: Provider.Protocol.KernelModelName;
  role: BuildJobArtifactRole;
  sha256: Provider.Protocol.Sha256;

  @minValue(0)
  bytes: integer;
}

/** An artifact's role, as the provider protocol's Artifact states it */
@maxLength(64)
@pattern("^[a-z][a-z0-9-]*$")
scalar BuildJobArtifactRole extends string;

@@example(
  PartsJobInput,
  #{
    parent_job_id: "build-01JDQ4",
    provider: "kernel-build123d",
    params: #{
      stage: "parts",
      parts: #[
        #{
          pn: "LMP-0003",
          `model`: "/work/lamp/design/parts/LMP-0003/model.py",
          kernel: "build123d",
          outputs: #{
            step: "/work/lamp/out/parts/LMP-0003/part.step",
            glb: "/work/lamp/out/parts/LMP-0003/part.glb",
            record: "/work/lamp/out/parts/LMP-0003/build.json",
          },
          expectedSolids: 1,
        }
      ],
      workers: 1,
    },
  }
);
@@example(
  AssembleJobInput,
  #{
    parent_job_id: "build-01JDQ4",
    provider: "kernel-build123d",
    params: #{
      stage: "assemble",
      trees: #[
        #{
          `model`: "LMP-0003",
          product: #{
            key: "product",
            label: "LMP-0003",
            hidden: false,
            children: #[
              #{
                occurrence: "arm",
                pn: "LMP-0003",
                placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
              }
            ],
          },
          scene: #{
            key: "scene",
            label: "LMP-0003",
            hidden: false,
            children: #[
              #{
                occurrence: "arm",
                pn: "LMP-0003",
                placement: #[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
              }
            ],
          },
        }
      ],
      geometry: #[
        #{
          pn: "LMP-0003",
          step: #{
            path: "/work/lamp/out/verified/LMP-0003.step",
            sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
          },
          glb: #{
            path: "/work/lamp/out/verified/LMP-0003.glb",
            sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
          },
          source: "built",
        }
      ],
      outputs: #[
        #{
          `model`: "LMP-0003",
          productStep: "/work/lamp/out/models/LMP-0003/product.step",
          sceneStep: "/work/lamp/out/models/LMP-0003/scene.step",
          productGlb: "/work/lamp/out/models/LMP-0003/product.glb",
          sceneGlb: "/work/lamp/out/models/LMP-0003/scene.glb",
        }
      ],
    },
  }
);
@@example(
  BuildJobResult,
  #{
    provider: "kernel-build123d",
    output: #{
      stage: "parts",
      kernel: #{ name: "build123d", version: "0.13.0" },
      parts: #[
        #{ pn: "LMP-0003", status: "pass", seconds: 1.8, warnings: #[] }
      ],
    },
    artifacts: #[
      #{
        pn: "LMP-0003",
        role: "step",
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        bytes: 48211,
      },
      #{
        pn: "LMP-0003",
        role: "glb",
        sha256: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        bytes: 20733,
      }
    ],
  }
);
@@example(
  BuildJobResult,
  #{
    provider: "kernel-build123d",
    output: #{
      stage: "assemble",
      kernel: #{ name: "build123d", version: "0.13.0" },
      models: #[#{ `model`: "LMP-0003" }],
    },
    artifacts: #[
      #{
        `model`: "LMP-0003",
        role: "product-step",
        sha256: "4444444444444444444444444444444444444444444444444444444444444444",
        bytes: 91022,
      }
    ],
  }
);
@@example(
  BuildJobArtifact,
  #{
    pn: "LMP-0003",
    role: "record",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    bytes: 812,
  }
);
@@example(
  BuildJobPartArtifact,
  #{
    pn: "LMP-0003",
    role: "record",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    bytes: 812,
  }
);
@@example(
  BuildJobModelArtifact,
  #{
    `model`: "LMP-0003",
    role: "scene-glb",
    sha256: "4444444444444444444444444444444444444444444444444444444444444444",
    bytes: 30117,
  }
);
