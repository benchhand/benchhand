// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/jobs/job/")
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
@extension(
  "x-history",
  #[
    #{
      version: "6.0.0",
      note: """
        `jobs/job.schema.json` 6.0.0 removes two members from `OwnToolJobKind`: `version/seal` and `release/package` (bead `bhn-frwtm`). Each read as a tool, `version.seal` and `release.package`, and the v8 registry holds neither. A `jobs.start` of either kind was refused with `jobs.kind_requires_own_tool` and a next action that called the tool, so an agent followed it to an unknown tool. It is refused with `jobs.unknown_kind` now, as any kind no host registered. The removal is breaking (docs/contract/versioning.md), so the contract takes a major bump. `JobKind`, `JobJournalEntry` and every other member are unchanged. A journal entry of either kind still validates, because `JobKind` takes any name that its pattern allows. Migration note: a consumer that held `version/seal` or `release/package` as a member of `OwnToolJobKind` drops it. The examples of a job, its handle and its journal entry are real `model.build` records now, captured from a live `benchhand mcp` run on a copy of `tests/fixtures/lamp-fdm` (a running, a succeeded, a failed and an interrupted build; the host name is set to `workstation`). They named `collision/sweep` and `fem/solve`, and a `jobs.start` of either was never possible in 0.3.0: `jobs.start` is off by default and, with its flag on, the v8 server registers no kind for it, so it answers `jobs.unknown_kind` before it writes a row. They also showed a `kernel.build_parts` child job, which the 0.3.0 server never starts. `JobKind` still accepts any name its pattern allows, `collision/sweep` and `fem/solve` included, but no job kind of those names ships in 0.3.0, and `kernel/build_parts` and `kernel/build_assemble` are reserved: `OwnToolJobKind` keeps them, and no shipped code starts them.
        """,
    },
    #{
      version: "5.0.1",
      note: """
        `jobs/job.schema.json` 5.0.1 changes one `@@example` and one description (bead `bhn-am9yq`; the lead's check of fix1). The journal entry of a `version.seal` job is the entry of a `kernel.build_parts` child job now, whose `recoveryAction` is its parent's `model.build` call, as the journal holds it for a build, and the description of `OwnToolJobKind` no longer lists `version.seal` as a tool that starts a job. The member `version/seal` stays. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "5.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `jobs/job.schema.json` moves from 4.1.0 to 5.0.0.
        """,
    },
    #{
      version: "4.1.0",
      note: """
        `jobs/job.schema.json` 4.1.0 adds three members to `OwnToolJobKind`: `model/build`, the parent kind of a build, and `kernel/build_parts` and `kernel/build_assemble`, its child kinds, each spelled with `_` so it names its internal descriptor with `/` read as `.` (spec 016, FR-061; research R16; security review S7). `jobs.start` refuses each with `jobs.kind_requires_own_tool` before anything is journaled, as it does `version/seal`. `JobKind` admits `_` for the same reason: its pattern is `^[a-z][a-z0-9./_-]{0,63}$`, so `jobs.start`'s `kind`, a handle's and a journal entry's accept the two child kinds, and each kind that the old pattern accepted it still accepts. The change is additive, so the minor version goes up. Migration note: none.
        """,
    },
    #{
      version: "4.0.0",
      note: """
        `jobs/job.schema.json` 4.0.0 is the last of spec 004's three steps (bhn-5qa). It removes `JobRecord`, makes the root union `JobJournalEntry` or `JobHandle`, and makes the handle's `idempotencyKey` and `inputsDigest` required; a handle without either is refused. The job service now journals each job in the `jobs` table of `.benchhand/state.sqlite` and writes no file under `.benchhand/runs/`. The change refuses documents that 3.0.0 accepted, so it takes a major version. Migration note: nothing reads `.benchhand/runs/`. The service's start report names a leftover folder with the action to delete it by hand. A handle producer sets `idempotencyKey`, null for an unkeyed job, and `inputsDigest`.
        """,
    },
    #{
      version: "3.0.0",
      note: """
        `jobs/job.schema.json` 3.0.0 removes `max_arguments_bytes` and `result_max_bytes` from `JobSettings` (ADR-0024 amendment; ADR-0026, cut 8). A start's argument size is the chain's bound (spec 011 FR-069), and a job's result has a fixed cap of 8 MiB, so neither is a setting. Both are retired keys of `benchhand.toml`: the loader removes each before the contract check and warns with `settings.retired_key`. The change refuses a `JobSettings` that 2.0.0 accepted, so it takes a major version. Migration note: remove both keys from any `benchhand.toml`; until then each one warns and is ignored.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `jobs/job.schema.json` 2.0.0 is the second of spec 004's three steps. It bounds every string, timestamp and number of `JobHandle`, so a serialised handle has a largest size (spec 004 FR-058; spec 011 FR-063 and A8). The changes are:\n
        - The new `UtcTimestamp`, and `OptionalUtcTimestamp`, is UTC: the offset is `Z`, and a second takes at most three fractional digits. A numeric offset is refused, `+00:00` included. `JobRecord`, `JobHandle` and `JobJournalEntry` take their `createdAt`, `startedAt` and `finishedAt` from it. `Timestamp` stays as it was, because `tool/audit`'s `time` and `record/staged-build`'s `completed_at` refer to it, and FR-058 bounds only the job's times. `UtcTimestamp` has no `format: date-time`, an annotation, so the generated models hold it as the string given. A model built from `.412Z` writes `.412Z` back, inside an `Envelope` too, where an `AwareDatetime` would write `.412000Z`, which the pattern refuses.
        - The new `JobFilePath` is a `/` and at most 511 more characters, none of them a control character (U+0000 to U+001F and U+007F to U+009F). The handle's and the journal entry's `logPath` and `resultPath` use it.
        - The new `JobText` holds at most 500 characters. The handle's and the entry's `error` use it, and so does `progress.message`, which keeps its 500.
        - `exitCode` is an integer from -255 to 255, or null. A `JobWork` that isn't a POSIX process reports 0 for success and 1 for failure. `JobRecord`, `JobHandle` and `JobJournalEntry` share the property through a spread of `ExitCodeField`, and the `ExitCode` definition is gone. A named integer under a union with null generates a pydantic `RootModel`, so `exit_code == 3` would be false.
        - `JobId` and `JobKind` state `maxLength` 64, and `IdempotencyKey` states 128, the lengths their patterns already allowed.
        - `ProcessIdentity` takes a `pid` of at most 2^31 - 1, the largest `pid_t`. Its `identity` keeps no upper bound, because the handle doesn't carry it.\n
        The largest handle the schema accepts, and the budget `JOB_HANDLE_MAX_BYTES` that it fits, are in [the job contract](../../../jobs.md#the-handles-budget). `JobRecord` kept its own unbounded strings until 4.0.0 removed it. The envelope's `job` refers to `JobHandle`, and the envelope stays provisional at `0.2.0`.\n
        The change refuses instances that 1.1.0 accepted. Before the first release a narrowing may keep its version, but spec 004's plan announces this one with a major version. The breaking-change check against `main` reports these changes, and accepts each with the major bump:\n
        - `ref-changed` on each `createdAt`, `startedAt` and `finishedAt`, and `definition-removed` for `ExitCode`;
        - `bound-tightened` and `type-narrowed` on each `exitCode`, and `ref-changed` on each `logPath`;
        - `constraint-added` for the `oneOf` of each `resultPath`, `error` and `progress.message`;
        - `bound-tightened` for each new `maxLength` and the `pid` maximum.\n
        It finds no unannounced breaking change. With no release tag reachable, `task contracts-check` skips it.\n
        Migration note: the job service writes its times as whole-second UTC strings ending in `Z`. Its paths are absolute, and it refuses a start whose log or result path `JobFilePath` refuses, before it records or spawns anything. The refusal is a `benchhand_contracts.ContractRefusal` that names the field and the rule, never the path. In `benchhand_contracts.models.jobs.job_schema`, `created_at`, `started_at` and `finished_at` change from `AwareDatetime` to `str` with the pattern. No code in this repository read them as a `datetime`. The generated models carry the path, text, time and exit-code bounds.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `jobs/job.schema.json` 1.1.0 is the first of three steps that replace the per-job run record with the `jobs` table of the state database (ADR-0023 §7, spec 004). It adds the following, and removes nothing:\n
        - the `interrupted` status, which a consumer that switches on `status` must handle
        - `IdempotencyKey`, `OwnToolJobKind`, `JobSettings` with its defaults, and `ReRunCall`
        - `JobJournalEntry`, one row's entry, outside the root union
        - the handle's optional `idempotencyKey` and `inputsDigest`\n
        `JobRecord` stayed, because the job service still wrote it. 2.0.0 bounds every field of the handle (spec 004 FR-058). 3.0.0 removes two settings from `JobSettings`, and 4.0.0 removes `JobRecord` (both below). The per-job files under `.benchhand/runs/` aren't migrated, because jobs end with the session.
        """,
    }
  ]
)
namespace Jobs.Job;

/** A long-running job of the job service. JobJournalEntry is the entry of one row of the jobs table in the state database; JobHandle is what jobs.start, jobs.status and jobs.result return to the agent. */
@summary("benchhand job")
@id("https://benchhand.dev/contracts/jobs/job.schema.json")
@oneOf
@extension("x-version", "6.0.0")
union Job {
  JobJournalEntry,
  JobHandle,
}

@pattern("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
@maxLength(64)
scalar JobId extends string;

/** What the job does, named by whoever starts it, for example a host's collision/sweep. The pattern admits any such name, and a name is a kind that runs only once a host registers it: collision/sweep is not shipped in 0.3.0, whose server registers no kind for jobs.start, so jobs.start answers jobs.unknown_kind for it. The one kind that 0.3.0 runs is model/build, through model.build. A kind may hold an underscore, as the build's child kinds kernel/build_parts and kernel/build_assemble do, which 0.3.0 reserves and never starts. */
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

/** A job kind that only its own tool starts, so jobs.start refuses it. The tool is the kind with / read as .: model.build for model/build. kernel/build_parts and kernel/build_assemble are a build's child jobs, which only the build coordinator of a running model.build starts, each under the internal descriptor its kind names (spec 016, FR-061). Each member names a tool the shipped registry or the internal registry holds. In 0.3.0 only model/build runs: the shipped server starts no child job, so kernel/build_parts and kernel/build_assemble are reserved names */
union OwnToolJobKind {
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

  /** The tool whose call started the job, such as jobs.start or model.build. */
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

// Every example below, of a handle and of a journal entry, is a real `model.build` record, captured from a live
// `benchhand mcp` run on a copy of tests/fixtures/lamp-fdm (bead `bhn-frwtm`): the running and the succeeded handle are
// two `jobs.status` replies of one build, the failed one is a build run with no `uv` on its PATH, and the interrupted
// one is a build whose server was killed, then judged by the next server's `jobs.status`. The journal entries are the
// rows of those builds in `.benchhand/jobs.sqlite`. The host name is set to `workstation`, and the project folder is
// /var/tmp/lamp. No example starts a job through `jobs.start`, which 0.3.0 ships off with no job kind to start.
@@example(
  Job,
  #{
    jobId: "01MB5YRPYTR9BBVJJGK5MQNTR3",
    kind: "model/build",
    idempotencyKey: null,
    inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "running",
    progress: #{ fraction: null, message: null },
    resultPath: null,
    logPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YRPYTR9BBVJJGK5MQNTR3.log",
    exitCode: null,
    error: null,
    createdAt: "2026-12-31T11:46:34Z",
    startedAt: "2026-12-31T11:46:34Z",
    finishedAt: null,
  }
);
@@example(
  Job,
  #{
    jobId: "01MB5YRPYTR9BBVJJGK5MQNTR3",
    kind: "model/build",
    idempotencyKey: null,
    inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "succeeded",
    progress: #{ fraction: null, message: null },
    resultPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YRPYTR9BBVJJGK5MQNTR3.output.json",
    logPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YRPYTR9BBVJJGK5MQNTR3.log",
    exitCode: 0,
    error: null,
    createdAt: "2026-12-31T11:46:34Z",
    startedAt: "2026-12-31T11:46:34Z",
    finishedAt: "2026-12-31T11:51:04Z",
  }
);
@@example(
  Job,
  #{
    jobId: "01MB5YR2GR41VE8B0R3FB7H9EH",
    kind: "model/build",
    idempotencyKey: null,
    inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "failed",
    progress: #{ fraction: null, message: null },
    resultPath: null,
    logPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YR2GR41VE8B0R3FB7H9EH.log",
    exitCode: 1,
    error: "the job exited with status 1",
    createdAt: "2026-12-31T11:46:13Z",
    startedAt: "2026-12-31T11:46:13Z",
    finishedAt: "2026-12-31T11:46:15Z",
  }
);
@@example(
  Job,
  #{
    jobId: "01MB5Z4AGDZA86MRZJH6120VRE",
    kind: "model/build",
    idempotencyKey: null,
    inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "interrupted",
    progress: #{ fraction: null, message: null },
    resultPath: null,
    logPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5Z4AGDZA86MRZJH6120VRE.log",
    exitCode: null,
    error: "the server that ran the job stopped before it finished",
    createdAt: "2026-12-31T11:52:55Z",
    startedAt: "2026-12-31T11:52:55Z",
    finishedAt: "2026-12-31T11:53:22Z",
  }
);

@@example(
  JobJournalEntry,
  #{
    jobId: "01MB5YRPYTR9BBVJJGK5MQNTR3",
    tool: "model.build",
    kind: "model/build",
    arguments: #{ version: "0.1.0" },
    idempotencyKey: null,
    inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "succeeded",
    host: "workstation",
    owner: #{
      pid: 3243969,
      identity: "4315c36c-669f-4b75-8f81-dff1e46da439:41556910",
    },
    process: #{
      pid: 3243969,
      identity: "4315c36c-669f-4b75-8f81-dff1e46da439:41556910",
    },
    logPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YRPYTR9BBVJJGK5MQNTR3.log",
    resultPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YRPYTR9BBVJJGK5MQNTR3.result.json",
    resultSha256: "e5f04348a832f089c8fb3f61f0a95adbe470183848d64d35e929fa31ef06f002",
    recoveryAction: null,
    exitCode: 0,
    error: null,
    createdAt: "2026-12-31T11:46:34Z",
    startedAt: "2026-12-31T11:46:34Z",
    finishedAt: "2026-12-31T11:51:04Z",
  }
);
@@example(
  JobJournalEntry,
  #{
    jobId: "01MB5YR2GR41VE8B0R3FB7H9EH",
    tool: "model.build",
    kind: "model/build",
    arguments: #{ version: "0.1.0" },
    idempotencyKey: null,
    inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "failed",
    host: "workstation",
    owner: #{
      pid: 3236981,
      identity: "4315c36c-669f-4b75-8f81-dff1e46da439:41555632",
    },
    process: #{
      pid: 3236981,
      identity: "4315c36c-669f-4b75-8f81-dff1e46da439:41555632",
    },
    logPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YR2GR41VE8B0R3FB7H9EH.log",
    resultPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5YR2GR41VE8B0R3FB7H9EH.result.json",
    resultSha256: "7c470ba628ba82419331d654e229d4003c1add5945740362592fa7faf76ba164",
    recoveryAction: null,
    exitCode: 1,
    error: "the job exited with status 1",
    createdAt: "2026-12-31T11:46:13Z",
    startedAt: "2026-12-31T11:46:13Z",
    finishedAt: "2026-12-31T11:46:15Z",
  }
);
@@example(
  JobJournalEntry,
  #{
    jobId: "01MB5Z4AGDZA86MRZJH6120VRE",
    tool: "model.build",
    kind: "model/build",
    arguments: #{ version: "0.1.0" },
    idempotencyKey: null,
    inputsDigest: "701d838178929148f2eb418c3c97c99636c033fc2efa6874d65299f6df4929d2",
    status: "interrupted",
    host: "workstation",
    owner: #{
      pid: 3509545,
      identity: "4315c36c-669f-4b75-8f81-dff1e46da439:41594107",
    },
    process: #{
      pid: 3509545,
      identity: "4315c36c-669f-4b75-8f81-dff1e46da439:41594107",
    },
    logPath: "/var/tmp/lamp/.benchhand/logs/jobs/01MB5Z4AGDZA86MRZJH6120VRE.log",
    resultPath: null,
    resultSha256: null,
    recoveryAction: null,
    exitCode: null,
    error: "the server that ran the job stopped before it finished",
    createdAt: "2026-12-31T11:52:55Z",
    startedAt: "2026-12-31T11:52:55Z",
    finishedAt: "2026-12-31T11:53:22Z",
  }
);
