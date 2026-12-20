// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/jobs/job/")
@extension(
  "x-keyword-order",
  #[
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "uniqueItems"
  ]
)
namespace Jobs.Job;

/** A long-running job of the job service. JobJournalEntry is the entry of one row of the jobs table in the state database; JobHandle is what jobs.start, jobs.status and jobs.result return to the agent. */
@summary("benchhand job")
@id("https://benchhand.github.io/benchhand/contracts/jobs/job.schema.json")
@oneOf
@extension("x-version", "4.1.0")
union Job {
  JobJournalEntry,
  JobHandle,
}

@pattern("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
@maxLength(64)
scalar JobId extends string;

/** What the job does, named by whoever starts it, for example collision/sweep. A kind may hold an underscore, as the build's child kinds kernel/build_parts and kernel/build_assemble do. */
@pattern("^[a-z][a-z0-9./_-]{0,63}$")
@maxLength(64)
scalar JobKind extends string;

/** queued: recorded, process not started. running. succeeded: the process exited 0. failed: it exited otherwise. cancelled: cancellation stopped it. interrupted: it was queued or running when its owner went, judged once the judging service holds the job's fence, with finishedAt set at the judgement. succeeded, failed, cancelled and interrupted are final. */
union JobStatus {
  "queued",
  "running",
  "succeeded",
  "failed",
  "cancelled",
  "interrupted",
}

/** The caller's key for one start. With the same tool and inputs digest, the key replays a queued, running or succeeded job, returning its handle, and starts a fresh run after a failed, cancelled or interrupted one. With another tool or digest it is refused. */
@pattern("^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
@maxLength(128)
scalar IdempotencyKey extends string;

/** A job kind that only its own tool starts, so jobs.start refuses it. The tool is the kind with / read as .: version.seal, release.package and model.build. kernel/build_parts and kernel/build_assemble are a build's child jobs, which only the build coordinator of a running model.build starts, each under the internal descriptor its kind names (spec 016, FR-061). */
union OwnToolJobKind {
  "version/seal",
  "release/package",
  "model/build",
  "kernel/build_parts",
  "kernel/build_assemble",
}

/** The jobs table of benchhand.toml. Each field is the limit jobs.<field> of the settings registry, which holds its ceiling. A start's argument size is the chain's bound, and a worker's output and a finalised result have a fixed cap of 8 MiB, so neither is a field: jobs.max_arguments_bytes and jobs.result_max_bytes are retired keys, which the loader ignores with a warning. */
model JobSettings {
  /** Days a finished entry is kept. Older ones are pruned at start and after each final write. */
  @minValue(1)
  journal_retention_days?: integer = 30;

  /** Finished entries kept. The oldest ones, and their files, are pruned at start and after each final write. */
  @minValue(1)
  journal_max_rows?: integer = 20000;

  /** Jobs one service runs at once. One more start is refused with jobs.too_many_running. */
  @minValue(1)
  max_running_jobs?: integer = 8;

  /** Bytes of a job's log. A longer log is cut, ending with the line benchhand: log truncated at <N> bytes. */
  @minValue(1)
  log_max_bytes?: integer = 16777216;

  /** Milliseconds a start waits for the journal's writer. Past it the start answers jobs.journal_busy and nothing is spawned. */
  @minValue(1)
  writer_wait_ms?: integer = 5000;

  /** Milliseconds the start transaction may hold the journal's writer. Past it the transaction rolls back, nothing is spawned, and the start answers jobs.journal_busy. */
  @minValue(1)
  writer_hold_ms?: integer = 2000;
}

/** A tool call that recovers a job, which the service turns into an envelope next action. */
model ReRunCall {
  tool: Tool.Descriptor.ToolName;
  arguments: Record<unknown>;
}

/** The last progress the job reported: the same fraction and message as a provider $/progress notification. Both are null until the first report. */
model JobProgress {
  @minValue(0)
  @maxValue(1)
  fraction: float64 | null;

  @oneOf
  message: JobText | null;
}

/** Text the job service writes for a person: a progress message or an error. At most 500 characters. */
@maxLength(500)
scalar JobText extends string;

/** The absolute path of one of the job's files: a / and at most 511 more characters, none of them a control character (U+0000 to U+001F, U+007F to U+009F). */
@pattern("^/[^\\u0000-\\u001f\\u007f-\\u009f]*$")
@maxLength(512)
scalar JobFilePath extends string;

/** A date-time, RFC 3339-shaped with an explicit offset: Z or a numeric one, after an uppercase T. The pattern refuses a lowercase t or z, which the validators of each language disagree on; it doesn't check that the date exists. The job service writes UTC. */
@format("date-time")
@pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)(\\.[0-9]+)?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$")
scalar Timestamp extends string;

@oneOf
union OptionalTimestamp {
  Timestamp,
  null,
}

/** A job's date-time in UTC, RFC 3339-shaped: an uppercase T, at most three fractional digits of a second, and the offset Z. The pattern refuses a numeric offset, even +00:00, and a lowercase t or z, which the validators of each language disagree on; it doesn't check that the date exists. The job service writes whole seconds. It has no format: date-time, so the generated models hold it as the string given, and a model never writes .412Z back as .412000Z, which the pattern refuses. */
@pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)(\\.[0-9]{1,3})?Z$")
scalar UtcTimestamp extends string;

@oneOf
union OptionalUtcTimestamp {
  UtcTimestamp,
  null,
}

/** A process id with its start identity. The kernel reuses ids, so a pid proves nothing once its process is gone: the process runs only while some process has that pid and that identity. On Linux the identity is the boot id and the start time, elsewhere ps lstart. */
model ProcessIdentity {
  /** At most the largest pid_t, 2^31 - 1. */
  @minValue(1)
  @maxValue(2147483647)
  pid: integer;

  /** The boot id and the start time on Linux, ps lstart elsewhere. */
  @minLength(1)
  identity: string;
}

/** The exitCode property that JobHandle and JobJournalEntry share by spread. A named integer scalar under a union with null generates a pydantic RootModel, so the bounds sit on the property. */
@extension("x-inline", true)
model ExitCodeField {
  /** The job's exit status, -255 to 255, or null until it ends. A negative value is the signal that ended it. A JobWork that isn't a POSIX process reports 0 for success and 1 for failure. */
  @minValue(-255)
  @maxValue(255)
  exitCode: integer | null;
}

model JobHandle {
  jobId: JobId;
  kind: JobKind;

  /** The key the job runs under, or null. */
  @oneOf
  idempotencyKey: IdempotencyKey | null;

  /** The sha256 of the starting call's arguments without the idempotency key, in RFC 8785 JSON. */
  inputsDigest: Provider.Protocol.Sha256;

  status: JobStatus;
  progress: JobProgress;

  /** The job's result file. Set only once the job succeeded and wrote it; null otherwise. */
  @oneOf
  resultPath: JobFilePath | null;

  logPath: JobFilePath;
  ...ExitCodeField;

  @oneOf
  error: JobText | null;

  createdAt: UtcTimestamp;
  startedAt: OptionalUtcTimestamp;
  finishedAt: OptionalUtcTimestamp;
}

model JobJournalEntry {
  jobId: JobId;

  /** The tool whose call started the job, such as jobs.start or version.seal. */
  tool: Tool.Descriptor.ToolName;

  kind: JobKind;

  /** The starting call's arguments, the idempotency key included. */
  arguments: Record<unknown>;

  @oneOf
  idempotencyKey: IdempotencyKey | null;

  /** The sha256 of the starting call's arguments without the idempotency key, in RFC 8785 JSON. */
  inputsDigest: Provider.Protocol.Sha256;

  status: JobStatus;

  /** The host the job ran on. An entry of another host cannot be checked. */
  @minLength(1)
  host: string;

  /** The server process that started the job. */
  owner: ProcessIdentity;

  /** The job's supervisor, judged and never signalled. Null while queued. */
  @oneOf
  process: ProcessIdentity | null;

  /** The job's log, under .benchhand/logs/jobs/. */
  logPath: JobFilePath;

  /** The kept result file, once written. Null with resultSha256 set means the finalised result was over the fixed 8 MiB result cap and wasn't kept. */
  @oneOf
  resultPath: JobFilePath | null;

  /** The sha256 of the finalised result's bytes, which are RFC 8785 JSON. Set for every finalised job, kept or not. */
  @oneOf
  resultSha256: Provider.Protocol.Sha256 | null;

  /** What to call when the kept result is gone: null to re-run the original call under a fresh key, otherwise the call the originating tool recorded at start. */
  @oneOf
  recoveryAction: ReRunCall | null;

  ...ExitCodeField;

  /** Why the job failed, was cancelled or was interrupted. */
  @oneOf
  error: JobText | null;

  createdAt: UtcTimestamp;
  startedAt: OptionalUtcTimestamp;
  finishedAt: OptionalUtcTimestamp;
}

@@example(
  Job,
  #{
    jobId: "3f9c1a7b02de",
    kind: "collision/sweep",
    idempotencyKey: "sweep:LMP-0003:7f1c",
    inputsDigest: "d007b8aba1d6c8265d215195734f1b6e07cb7f64dbad97fb305530b94b67edc5",
    status: "running",
    progress: #{ fraction: 0.4, message: "pair 12 of 30" },
    resultPath: null,
    logPath: "/work/lamp/.benchhand/logs/jobs/3f9c1a7b02de.log",
    exitCode: null,
    error: null,
    createdAt: "2026-03-02T09:14:07Z",
    startedAt: "2026-03-02T09:14:07Z",
    finishedAt: null,
  }
);
@@example(
  Job,
  #{
    jobId: "3f9c1a7b02de",
    kind: "collision/sweep",
    idempotencyKey: "sweep:LMP-0003:7f1c",
    inputsDigest: "d007b8aba1d6c8265d215195734f1b6e07cb7f64dbad97fb305530b94b67edc5",
    status: "succeeded",
    progress: #{ fraction: 1, message: "30 of 30 pairs" },
    resultPath: "/work/lamp/.benchhand/logs/jobs/3f9c1a7b02de.result.json",
    logPath: "/work/lamp/.benchhand/logs/jobs/3f9c1a7b02de.log",
    exitCode: 0,
    error: null,
    createdAt: "2026-03-02T09:14:07Z",
    startedAt: "2026-03-02T09:14:07Z",
    finishedAt: "2026-03-02T09:16:41Z",
  }
);
@@example(
  Job,
  #{
    jobId: "a81e5c0d77b4",
    kind: "fem/solve",
    idempotencyKey: null,
    inputsDigest: "f7c8d46e9478f46edf23fc68138057c57acdd386a6c9518f3ed7f99353787194",
    status: "failed",
    progress: #{ fraction: null, message: null },
    resultPath: null,
    logPath: "/work/lamp/.benchhand/logs/jobs/a81e5c0d77b4.log",
    exitCode: 3,
    error: "the job exited with status 3",
    createdAt: "2026-03-02T09:20:00Z",
    startedAt: "2026-03-02T09:20:00Z",
    finishedAt: "2026-03-02T09:20:12Z",
  }
);
@@example(
  Job,
  #{
    jobId: "5b07d3e8c912",
    kind: "fem/solve",
    idempotencyKey: "fem:LMP-0007:2",
    inputsDigest: "e5dcba957637c82e896d977f8942b2ba5bf8bb79884eea97ae9400b3239af5f0",
    status: "interrupted",
    progress: #{ fraction: 0.25, message: "case 3 of 12" },
    resultPath: null,
    logPath: "/work/lamp/.benchhand/logs/jobs/5b07d3e8c912.log",
    exitCode: null,
    error: "the server that ran the job stopped before it finished",
    createdAt: "2026-03-02T10:02:00Z",
    startedAt: "2026-03-02T10:02:01Z",
    finishedAt: "2026-03-02T10:41:37Z",
  }
);

@@example(
  JobJournalEntry,
  #{
    jobId: "3f9c1a7b02de",
    tool: "jobs.start",
    kind: "collision/sweep",
    arguments: #{
      kind: "collision/sweep",
      arguments: #{ version: "LMP-0003" },
      idempotency_key: "sweep:LMP-0003:7f1c",
    },
    idempotencyKey: "sweep:LMP-0003:7f1c",
    inputsDigest: "d007b8aba1d6c8265d215195734f1b6e07cb7f64dbad97fb305530b94b67edc5",
    status: "succeeded",
    host: "workstation",
    owner: #{
      pid: 4121,
      identity: "6f3a0c1e-9d1b-4a52-8d0e-0b7d2f5f1c11:48213377",
    },
    process: #{
      pid: 4188,
      identity: "6f3a0c1e-9d1b-4a52-8d0e-0b7d2f5f1c11:48213391",
    },
    logPath: "/work/lamp/.benchhand/logs/jobs/3f9c1a7b02de.log",
    resultPath: "/work/lamp/.benchhand/logs/jobs/3f9c1a7b02de.result.json",
    resultSha256: "59837fe0c16aa5c04db4ca0cabfd0af6164522fd3187b4725c66474acfd90692",
    recoveryAction: null,
    exitCode: 0,
    error: null,
    createdAt: "2026-03-02T09:14:07Z",
    startedAt: "2026-03-02T09:14:07Z",
    finishedAt: "2026-03-02T09:16:41Z",
  }
);
@@example(
  JobJournalEntry,
  #{
    jobId: "9e41b6a2f0c5",
    tool: "version.seal",
    kind: "version/seal",
    arguments: #{ idempotency_key: "seal:2026-03-02:01" },
    idempotencyKey: "seal:2026-03-02:01",
    inputsDigest: "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
    status: "succeeded",
    host: "workstation",
    owner: #{
      pid: 4121,
      identity: "6f3a0c1e-9d1b-4a52-8d0e-0b7d2f5f1c11:48213377",
    },
    process: #{
      pid: 4302,
      identity: "6f3a0c1e-9d1b-4a52-8d0e-0b7d2f5f1c11:48219004",
    },
    logPath: "/work/lamp/.benchhand/logs/jobs/9e41b6a2f0c5.log",
    resultPath: "/work/lamp/.benchhand/logs/jobs/9e41b6a2f0c5.result.json",
    resultSha256: "416b739ae9f9f12a539514511587c2697806cfd501961f03dac1f42810bf435a",
    recoveryAction: #{ tool: "version.parts", arguments: #{ version: "v3" } },
    exitCode: 0,
    error: null,
    createdAt: "2026-03-02T11:30:00Z",
    startedAt: "2026-03-02T11:30:00Z",
    finishedAt: "2026-03-02T11:31:12Z",
  }
);
