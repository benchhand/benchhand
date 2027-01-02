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
@baseUri("${ID_PREFIX}jobs/tools/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `jobs/tools.schema.json` moves from 0.3.0 to 0.4.0 (owner's timing report, 2027-01-02; bead `bhn-b6npy`). `JobResult`, the payload of `jobs.result`, gains `timing`, a `JobTiming`: the seconds between the job's recorded lifecycle times, whole seconds as the journal writes them: creation to start (`created_to_started_s`) and start to the reap that finished it (`started_to_finished_s`), each absent when its times read backwards; the seconds its timed stages span (`stages_s`), the build's top-level stages as each ran in total, in the order a build runs them (`top_level`, each a `StageTotal`), its slowest stages of any level (`slowest`, at most 5, each a `TimedStage` as the payload's `stages` lists it) and `cache_reused`, which names what the build's cache supplied instead of doing it and which no build fills yet, so it is absent. A job whose kept result lists no stages has the lifecycle fields and empty lists; a stage row that fails `TimedStage`'s schema is left out. A build leaves out a stage that had nothing to do. No input changes, and `timing` is a new field of an output that a client reads by name. Migration note: none.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `jobs/tools.schema.json` moves from 0.2.2 to 0.3.0 (owner's rc.11 walkthrough, timing pass 2: the agent learnt a build had finished 1,724 s late over five builds; bead `bhn-etzaf`). `JobStatusInput` gains the optional `wait_s`, 0 to 60 seconds, none by default: on the MCP server a call with `wait_s` above 0 answers once the job's status or progress changed since the call began, or the job ended, or `wait_s` passed, whichever is first, and a job that already ended, or that this server doesn't run, answers at once. A call that gives a `progressToken` gets the job's progress changes as `notifications/progress` of that token instead, and answers once the job ended or `wait_s` passed. The server keeps a job's latest change alone, so changes in quick succession coalesce into one notification of the latest; the job's end ends the call, whose answer is the job's final status. Another surface answers at once. The `jobs.status` descriptor's description says so. Migration note: a client that sends no `wait_s` sees no change.
        """,
    },
    #{
      version: "0.2.2",
      note: """
        `jobs/tools.schema.json` moves from 0.2.1 to 0.2.2 (bead `bhn-frwtm`). The description of `JobStartInput` says that the 0.3.0 server ships `jobs.start` off and registers no job kind for it, so a call answers `jobs.unknown_kind`, and that its two examples are schema-only. No input or payload changes and no field or constraint changes. Migration note: none.
        """,
    },
    #{
      version: "0.2.1",
      note: """
        `jobs/tools.schema.json` moves from 0.2.0 to 0.2.1 (design-v8.7 §14 M3.7; bead `bhn-ni4ib.8`). The four descriptors are `v8_layout`, so the server that binds a v8 project lists `jobs.status`, `jobs.result` and `jobs.cancel`, and `jobs.start` behind its flag, and they follow a v8 build job. No input or payload changes. Migration note: none.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `jobs/tools.schema.json` (version `0.2.0`) is provisional. It holds the inputs and payloads of the four `jobs.*` tools, and their descriptors (spec 004, FR-046 and FR-047). Each tool has its own input model, which carries its own `x-tool` and `x-tool-payload` (analyze T4):\n
        - The root, `JobIdInput`, holds `job_id`, the `JobId` of `jobs/job`. `JobStatusInput`, `JobResultInput` and `JobCancelInput` spread it.
        - `JobStartInput` holds `kind`, a `JobKind`, and `arguments`, a JSON object. Its optional `idempotency_key` is an `IdempotencyKey`, so the schema refuses a key outside that pattern (FR-026).
        - `JobResult` is the payload of `jobs.result`. It holds the `job`, a `JobHandle`, and the kept, finalised `result`.
        - `jobs.status` and `jobs.cancel` name `JobHandle` as their payload. `jobs.start` names `NoPayload`, because its handle travels in the envelope's `job` field.\n
        The descriptors take the values of [spec 004's data model](../../../../../specs/004-jobs/data-model.md#tool-descriptors). `jobs.start` is phase 4, with the first registered job kind, and sits behind the `jobs-start` feature flag, off by default (spec 014, FR-035). The other three tools are phase 3 and carry no flag (critique C10, lead decision LD2). Spec 004 declares the descriptors, and spec 011 owns their model. Spec 24 registers the tools, and until then each body is a stub. Migration note: none, because the contract is new.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `jobs/tools.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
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
  v8_layout: true,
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
  description: "Returns a job's handle by id, including a job that a restart interrupted, with its re-run call. With wait_s, on the MCP server, it waits up to that many seconds for the job to change, its status or its progress, or to end, and answers then: follow a running job with repeated calls of wait_s 50 rather than sleeping between calls. A call that gives a progressToken gets the job's progress changes as progress notifications instead, changes in quick succession coalesced into one of the latest, and answers once the job ended or wait_s passed.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const jobsResultTool: Tool.Descriptor.ToolDescriptor = #{
  name: "jobs.result",
  title: "Job result",
  description: "Returns a finished job's kept result and its handle, with its timing: its recorded lifecycle times, each top-level stage a build ran and its slowest stages. Needs a job that succeeded, failed or was cancelled, and whose result file still exists.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

const jobsCancelTool: Tool.Descriptor.ToolDescriptor = #{
  name: "jobs.cancel",
  title: "Cancel a job",
  description: "Stops a running job of this server: TERM to its group, the grace period, then KILL. A job that already ended keeps its status.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the job id that jobs.status, jobs.result and jobs.cancel take, which their input models spread */
@summary("benchhand job id input, provisional")
@id("${ID_PREFIX}jobs/tools.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
model JobIdInput {
  job_id: Jobs.Job.JobId;
}

/** The arguments of jobs.start. Its payload is NoPayload: the handle travels in the envelope's job field, because the result is pending. The 0.3.0 server ships jobs.start off, and with its flag on it registers no job kind, so every call answers error with jobs.unknown_kind and writes no row. The examples are schema-only: they show a valid shape of the arguments, and no call with them starts a job */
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

  /** On the MCP server, the most seconds the call waits for the job's status or progress to change, or for the job to end, before it answers; with a progressToken, for the job to end, its progress changes sent as progress notifications, changes in quick succession coalesced into one of the latest. 0 or none answers at once, and so does a job that already ended or that this server doesn't run */
  @minValue(0)
  @maxValue(60)
  wait_s?: float64;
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

/** The payload of jobs.result: the job's handle, its kept, finalised result and its timing */
model JobResult {
  job: Jobs.Job.JobHandle;

  /** The kept, finalised result */
  result: Record<unknown>;

  /** Where the job's time went: read from the handle's times and from the stages of the kept result's payload, which a model/build job lists */
  timing: JobTiming;
}

/** The timing report of a finished job. It reports only what was recorded, each field named by what it measures. The two lifecycle fields are read from the handle's journal times, which are whole seconds: startedAt is written once the job's work was launched and finishedAt once the service reaped its end, which may be after the work exited, so neither is the work's own run time. An interval whose end reads before its start is absent, never 0. The stage fields come from the kept result's payload, in seconds as its build clock read them, and list each stage the build timed as doing its work: a build leaves out a stage that had nothing to do, such as export without a document or attach on a build of some parts. A kept result written before that rule may list such a stage. The build-speed record of PR #1851 is built from these fields: its total_s is stages_s, absent here when no stage was timed, and its top_level map is this top_level list keyed by stage, empty when no stage was timed */
model JobTiming {
  /** Seconds from the job's createdAt to its startedAt, as the journal recorded them, launch included; absent for a job that never started or whose times read backwards */
  @minValue(0)
  created_to_started_s?: float64;

  /** Seconds from the job's startedAt to its finishedAt, as the journal recorded them, the wait for the service to reap the job included; absent for a job that never started, has no end or whose times read backwards */
  @minValue(0)
  started_to_finished_s?: float64;

  /** Seconds from the start of the job's work to the end of its last timed stage; absent when no stage was timed. */
  @minValue(0)
  stages_s?: float64;

  /** The top-level stages the result lists as run, each with the seconds of all its runs summed, in the order a build runs them. */
  @maxItems(16)
  top_level: StageTotal[];

  /** The longest stages of any level, slowest first, at most 5. A stage that holds others, such as parts, is listed as well as what it holds */
  @maxItems(5)
  slowest: TimedStage[];

  /** What the build's cache supplied instead of doing it. Reserved: no build reports it yet, so it is absent, and a later build fills it without another change to the payload's shape */
  @maxItems(5000)
  cache_reused?: CacheReuse[];
}

/** One top-level stage of a build and the seconds of all its runs */
model StageTotal {
  /** The stage's name, such as process */
  @minLength(1)
  @maxLength(64)
  stage: string;

  @minValue(0)
  seconds: float64;
}

/** One timed stage as the kept result's payload lists it: its name, what it ran on, when it started after the job's work did and how long it took, in seconds */
model TimedStage {
  /** The stage's name, such as request */
  @minLength(1)
  @maxLength(64)
  stage: string;

  /** What the stage ran on: a provider, a part number, or a provider and its hook */
  @minLength(1)
  @maxLength(200)
  detail?: string;

  /** Seconds from the start of the job's work to the stage's */
  @minValue(0)
  offset_s: float64;

  /** How long the stage took, in seconds */
  @minValue(0)
  seconds: float64;
}

/** Work the build's cache supplied instead of doing it: the stage that would have run and what it would have run on */
model CacheReuse {
  /** The stage the cache stood in for, such as part */
  @minLength(1)
  @maxLength(64)
  stage: string;

  /** What the stage would have run on: a part number, for one */
  @minLength(1)
  @maxLength(200)
  detail?: string;
}

// The two JobStartInput examples below are schema-only. A `jobs.start` of either, with its flag on, answers `error` with
// `jobs.unknown_kind`, because the 0.3.0 server registers no kind (tests/test_contract_examples_tools.py runs it).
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
