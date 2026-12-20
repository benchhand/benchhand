// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model.build tool (spec 016, FR-014 to FR-020, FR-057, FR-064; data-model.md, model/*). Its descriptor
// carries the flag kernel-tools, off until the kernel tools' end-to-end test passes (research R12).

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../jobs/job.tsp";
import "../provider/protocol.tsp";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/model/build/")
namespace Models.Build;

const ModelBuildTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.build",
  title: "Build the record",
  description: "Builds each part whose inputs changed in its kernel provider, CadQuery or build123d, from its `model.py`, and writes STEP AP242, GLB, each part's build record and `build.json` last into a staged build under `.benchhand/staging/<job-id>/`. A part whose inputs are unchanged stands in from its stored build. Runs at any stage: building is never checked against `flow.stage`. Every build is a job: the call waits for it, or returns its handle when it estimates the work at over 30 s. Refused before any kernel runs when the record fails its budget or completeness check, or `kernel` doesn't match a part's `model.py`. A failed or cancelled build stages nothing.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  idempotency_key: "idempotency_key",
  phase: 4,
  flag: "kernel-tools",
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of model.build, which builds the record into a staged build (spec 016, FR-014 to FR-020, FR-064). The root carries the ModelBuildTool descriptor, whose idempotency key field is idempotency_key, and the payload is BuildPayload. parts limits the build to those parts, and kernel, when given, must be the kernel of every part's model.py (FR-008) */
@summary("model.build arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/model/build.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", ModelBuildTool)
@extension("x-tool-payload", BuildPayload)
model BuildInput {
  /** The parts to build, at least one and at most 5,000, each once; absent builds every part of the record */
  @minItems(1)
  @maxItems(5000)
  @uniqueItems
  parts?: Records.Common.pn[];

  /** The kernel every part's model.py must declare; absent takes each part's own (FR-008) */
  kernel?: Provider.Protocol.KernelName;

  /** The caller's idempotency key for this build, by spec 004's IdempotencyKey rules. A re-run under it after failed, cancelled or interrupted starts a fresh build (FR-064) */
  idempotency_key?: Jobs.Job.IdempotencyKey;
}

/** The result of a build, the parent job's finalised payload, whether the call waited or not (FR-016, FR-057, FR-064). job_id names the parent job and its staging folder. parts holds one row per requested part, in request order. A failed or cancelled build carries the same payload in its error envelope, and nothing is staged */
model BuildPayload {
  /** The parent build job, which names the staged build's folder */
  job_id: Jobs.Job.JobId;

  /** One row per requested part, at most 5,000 */
  @minItems(1)
  @maxItems(5000)
  parts: BuildPartRow[];

  /** The assembly request: built, reused from a stored assembly, or not_run when the build stopped before it */
  assembly: BuildAssemblyState;
}

/** What became of one requested part: built in its kernel provider, reused from its stored build, failed with its error, cancelled when its child job was stopped, or not_run when no child reached it (FR-064). error is present exactly when state is failed */
@extension(
  "if",
  #{ properties: #{ state: #{ `const`: "failed" } }, required: #["state"] }
)
@extension("then", #{ required: #["error"] })
@extension("else", #{ not: #{ required: #["error"] } })
model BuildPartRow {
  pn: Records.Common.pn;
  state: BuildPartState;
  error?: BuildPartError;
}

/** A part's state at the end of a build */
union BuildPartState {
  "built",
  "reused",
  "failed",
  "cancelled",
  "not_run",
}

/** The state of a build's assembly request */
union BuildAssemblyState {
  "built",
  "reused",
  "not_run",
}

/** Why a part failed: its code, such as kernel.glb_disagrees or kernel.worker_died, the error text and, for a model error, the project-relative file and line (FR-003). line needs file */
@extension("dependentRequired", #{ line: #["file"] })
model BuildPartError {
  @maxLength(128)
  @pattern("^[a-z][a-z0-9]*(\\.[a-z0-9_]+)+$")
  code: string;

  /** The error text, 1 to 4,000 characters */
  @minLength(1)
  @maxLength(4000)
  message: string;

  file?: Common.Finding.ProjectPath;

  @minValue(1)
  line?: integer;
}

@@example(BuildInput, #{});
@@example(
  BuildInput,
  #{
    parts: #["LMP-0003", "LMP-0004"],
    kernel: "build123d",
    idempotency_key: "build:2026-12-18:01",
  }
);
@@example(
  BuildPayload,
  #{
    job_id: "build-01JDQ4",
    parts: #[
      #{ pn: "LMP-0001", state: "reused" },
      #{ pn: "LMP-0003", state: "built" }
    ],
    assembly: "built",
  }
);
@@example(
  BuildPayload,
  #{
    job_id: "build-01JDQ5",
    parts: #[
      #{ pn: "LMP-0001", state: "built" },
      #{
        pn: "LMP-0003",
        state: "failed",
        error: #{
          code: "kernel.model_raised",
          message: "ValueError: fillet radius 4.0 is larger than the edge allows",
          file: "design/parts/LMP-0003/model.py",
          line: 42,
        },
      },
      #{ pn: "LMP-0004", state: "cancelled" },
      #{ pn: "LMP-0005", state: "not_run" }
    ],
    assembly: "not_run",
  }
);
