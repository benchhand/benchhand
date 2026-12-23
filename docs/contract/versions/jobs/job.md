# `jobs/job` version history

`jobs/job.schema.json` 1.1.0 is the first of three steps that replace the per-job run record with the `jobs` table of the state database (ADR-0023 §7, spec 004). It adds the following, and removes nothing:

- the `interrupted` status, which a consumer that switches on `status` must handle
- `IdempotencyKey`, `OwnToolJobKind`, `JobSettings` with its defaults, and `ReRunCall`
- `JobJournalEntry`, one row's entry, outside the root union
- the handle's optional `idempotencyKey` and `inputsDigest`

`JobRecord` stayed, because the job service still wrote it. 2.0.0 bounds every field of the handle (spec 004 FR-058). 3.0.0 removes two settings from `JobSettings`, and 4.0.0 removes `JobRecord` (both below). The per-job files under `.benchhand/runs/` aren't migrated, because jobs end with the session.

`jobs/job.schema.json` 2.0.0 is the second of spec 004's three steps. It bounds every string, timestamp and number of `JobHandle`, so a serialised handle has a largest size (spec 004 FR-058; spec 011 FR-063 and A8). The changes are:

- The new `UtcTimestamp`, and `OptionalUtcTimestamp`, is UTC: the offset is `Z`, and a second takes at most three fractional digits. A numeric offset is refused, `+00:00` included. `JobRecord`, `JobHandle` and `JobJournalEntry` take their `createdAt`, `startedAt` and `finishedAt` from it. `Timestamp` stays as it was, because `tool/audit`'s `time` and `record/staged-build`'s `completed_at` refer to it, and FR-058 bounds only the job's times. `UtcTimestamp` has no `format: date-time`, an annotation, so the generated models hold it as the string given. A model built from `.412Z` writes `.412Z` back, inside an `Envelope` too, where an `AwareDatetime` would write `.412000Z`, which the pattern refuses.
- The new `JobFilePath` is a `/` and at most 511 more characters, none of them a control character (U+0000 to U+001F and U+007F to U+009F). The handle's and the journal entry's `logPath` and `resultPath` use it.
- The new `JobText` holds at most 500 characters. The handle's and the entry's `error` use it, and so does `progress.message`, which keeps its 500.
- `exitCode` is an integer from -255 to 255, or null. A `JobWork` that isn't a POSIX process reports 0 for success and 1 for failure. `JobRecord`, `JobHandle` and `JobJournalEntry` share the property through a spread of `ExitCodeField`, and the `ExitCode` definition is gone. A named integer under a union with null generates a pydantic `RootModel`, so `exit_code == 3` would be false.
- `JobId` and `JobKind` state `maxLength` 64, and `IdempotencyKey` states 128, the lengths their patterns already allowed.
- `ProcessIdentity` takes a `pid` of at most 2^31 - 1, the largest `pid_t`. Its `identity` keeps no upper bound, because the handle doesn't carry it.

The largest handle the schema accepts, and the budget `JOB_HANDLE_MAX_BYTES` that it fits, are in [the job contract](../../jobs.md#the-handles-budget). `JobRecord` kept its own unbounded strings until 4.0.0 removed it. The envelope's `job` refers to `JobHandle`, and the envelope stays provisional at `0.2.0`.

The change refuses instances that 1.1.0 accepted. Before the first release a narrowing may keep its version, but spec 004's plan announces this one with a major version. The breaking-change check against `main` reports these changes, and accepts each with the major bump:

- `ref-changed` on each `createdAt`, `startedAt` and `finishedAt`, and `definition-removed` for `ExitCode`;
- `bound-tightened` and `type-narrowed` on each `exitCode`, and `ref-changed` on each `logPath`;
- `constraint-added` for the `oneOf` of each `resultPath`, `error` and `progress.message`;
- `bound-tightened` for each new `maxLength` and the `pid` maximum.

It finds no unannounced breaking change. With no release tag reachable, `task contracts-check` skips it.

Migration note: the job service writes its times as whole-second UTC strings ending in `Z`. Its paths are absolute, and it refuses a start whose log or result path `JobFilePath` refuses, before it records or spawns anything. The refusal is a `benchhand_contracts.ContractRefusal` that names the field and the rule, never the path. In `benchhand_contracts.models.jobs.job_schema`, `created_at`, `started_at` and `finished_at` change from `AwareDatetime` to `str` with the pattern. No code in this repository read them as a `datetime`. The generated models carry the path, text, time and exit-code bounds.

`jobs/job.schema.json` 3.0.0 removes `max_arguments_bytes` and `result_max_bytes` from `JobSettings` (ADR-0024 amendment; ADR-0026, cut 8). A start's argument size is the chain's bound (spec 011 FR-069), and a job's result has a fixed cap of 8 MiB, so neither is a setting. Both are retired keys of `benchhand.toml`: the loader removes each before the contract check and warns with `settings.retired_key`. The change refuses a `JobSettings` that 2.0.0 accepted, so it takes a major version. Migration note: remove both keys from any `benchhand.toml`; until then each one warns and is ignored.

`jobs/job.schema.json` 4.0.0 is the last of spec 004's three steps (bhn-5qa). It removes `JobRecord`, makes the root union `JobJournalEntry` or `JobHandle`, and makes the handle's `idempotencyKey` and `inputsDigest` required; a handle without either is refused. The job service now journals each job in the `jobs` table of `.benchhand/state.sqlite` and writes no file under `.benchhand/runs/`. The change refuses documents that 3.0.0 accepted, so it takes a major version. Migration note: nothing reads `.benchhand/runs/`. The service's start report names a leftover folder with the action to delete it by hand. A handle producer sets `idempotencyKey`, null for an unkeyed job, and `inputsDigest`.

`jobs/job.schema.json` 4.1.0 adds three members to `OwnToolJobKind`: `model/build`, the parent kind of a build, and `kernel/build_parts` and `kernel/build_assemble`, its child kinds, each spelled with `_` so it names its internal descriptor with `/` read as `.` (spec 016, FR-061; research R16; security review S7). `jobs.start` refuses each with `jobs.kind_requires_own_tool` before anything is journaled, as it does `version/seal`. `JobKind` admits `_` for the same reason: its pattern is `^[a-z][a-z0-9./_-]{0,63}$`, so `jobs.start`'s `kind`, a handle's and a journal entry's accept the two child kinds, and each kind that the old pattern accepted it still accepts. The change is additive, so the minor version goes up. Migration note: none.
