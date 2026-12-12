// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The inputs and payloads of the four jobs.* tools and their descriptors (spec 004, FR-046, FR-047;
// data-model.md, "Tool inputs and payloads" and "Tool descriptors"). This spec declares the descriptors; spec
// 011 owns the descriptor model, the chain and finalisation; spec 24 registers the tools (critique C8). Each
// id tool has its own input model, which spreads JobIdInput, so each carries its own x-tool and
// x-tool-payload (analyze T4). jobs.start is phase 4, with the first registered kind; jobs.status,
// jobs.result and jobs.cancel are phase 3, for jobs that their own tools start (critique C10, lead decision
// LD2).

import "@typespec/json-schema";
import "./job.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/jobs/tools/")
namespace Jobs.Tools;

const jobsStartTool: Tool.Descriptor.ToolDescriptor = #{
  name: "jobs.start",
  title: "Start a job",
  description: "Starts a registered job kind with its arguments and returns its handle. The same idempotency key with the same inputs returns the job that already ran. Seal and release kinds are refused.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "job",
  idempotency_key: "idempotency_key",
  phase: 4,
  flag: "jobs-start",
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

const jobsStatusTool: Tool.Descriptor.ToolDescriptor = #{
  name: "jobs.status",
  title: "Job status",
  description: "Returns a job's handle by id, including a job that a restart interrupted, with its re-run call.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

const jobsResultTool: Tool.Descriptor.ToolDescriptor = #{
  name: "jobs.result",
  title: "Job result",
  description: "Returns a finished job's kept result and its handle. Needs a job that succeeded, failed or was cancelled, and whose result file still exists.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

const jobsCancelTool: Tool.Descriptor.ToolDescriptor = #{
  name: "jobs.cancel",
  title: "Cancel a job",
  description: "Stops a running job of this server: TERM to its group, the grace period, then KILL. A job that already ended keeps its status.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the job id that jobs.status, jobs.result and jobs.cancel take, which their input models spread */
@summary("benchhand job id input, provisional")
@id("https://benchhand.github.io/benchhand/contracts/jobs/tools.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model JobIdInput {
  job_id: Jobs.Job.JobId;
}

/** The arguments of jobs.start. Its payload is NoPayload: the handle travels in the envelope's job field, because the result is pending */
@extension("x-tool", jobsStartTool)
@extension("x-tool-payload", Tool.Descriptor.NoPayload)
model JobStartInput {
  kind: Jobs.Job.JobKind;

  /** The job kind's arguments */
  arguments: Record<unknown>;

  idempotency_key?: Jobs.Job.IdempotencyKey;
}

/** The arguments of jobs.status, whose payload is the job's handle */
@extension("x-tool", jobsStatusTool)
@extension("x-tool-payload", Jobs.Job.JobHandle)
model JobStatusInput {
  ...JobIdInput;
}

/** The arguments of jobs.result, whose payload is JobResult */
@extension("x-tool", jobsResultTool)
@extension("x-tool-payload", JobResult)
model JobResultInput {
  ...JobIdInput;
}

/** The arguments of jobs.cancel, whose payload is the job's handle */
@extension("x-tool", jobsCancelTool)
@extension("x-tool-payload", Jobs.Job.JobHandle)
model JobCancelInput {
  ...JobIdInput;
}

/** The payload of jobs.result: the job's handle and its kept, finalised result */
model JobResult {
  job: Jobs.Job.JobHandle;

  /** The kept, finalised result */
  result: Record<unknown>;
}

@@example(JobIdInput, #{ job_id: "job-01" });
@@example(
  JobStartInput,
  #{
    kind: "collision/sweep",
    arguments: #{ step_mm: 0.5 },
    idempotency_key: "sweep-2026-01",
  }
);
@@example(JobStartInput, #{ kind: "collision/sweep", arguments: #{} });
@@example(JobStatusInput, #{ job_id: "job-01" });
@@example(JobResultInput, #{ job_id: "job-01" });
@@example(JobCancelInput, #{ job_id: "job-01" });
