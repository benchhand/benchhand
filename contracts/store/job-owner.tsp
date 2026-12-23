// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The owner record of a build's job directory, tmp/job-<ulid>/owner.json in the project folder (design-v8.7 §§5
// Build, 9; M3.1, bead bhn-ni4ib.1). A build writes it under the project's store lock when it creates the
// directory, and the sweep reads it: the directory is the job's while its owner process runs. The format field is
// the record's format dispatch key [C-40].

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/job-owner/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/job-owner.schema.json` (version `0.1.0`) is provisional and new. Its root, `JobOwnerRecord`, is `owner.json` in a build's job directory, `tmp/job-<ulid>/` (design-v8.7 §§5 Build, 9; M3.1, bead `bhn-ni4ib.1`). It holds `format` (`benchhand.job-owner/1`, the format dispatch key [C-40]), `pid`, `start_time`, the owner process's start identity as `jobs/job`'s `ProcessIdentity` gives it (the boot id and the start time on Linux, `ps` lstart elsewhere), and `host`, the host name. A directory whose owner process no longer runs, by pid and start identity, is the sweep's. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.JobOwner;

/** Provisional: who owns a build's job directory. The process with pid and start_time on host made it; once no process has that pid and start identity, the directory is no one's. The object is closed (design-v8.7 §§5, 9) */
@summary("JobOwnerRecord")
@id("https://benchhand.dev/contracts/store/job-owner.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model JobOwnerRecord {
  format: "benchhand.job-owner/1";

  /** The owner process's id: at most the largest pid_t, 2^31 - 1 */
  @minValue(1)
  @maxValue(2147483647)
  pid: integer;

  /** The owner process's start identity, as jobs/job's ProcessIdentity.identity gives it */
  @minLength(1)
  @maxLength(256)
  start_time: string;

  /** The host the owner process runs on */
  @minLength(1)
  @maxLength(255)
  host: string;
}

@@example(
  JobOwnerRecord,
  #{
    format: "benchhand.job-owner/1",
    pid: 41210,
    start_time: "6f1c9e8a-2b7d-4c3e-9a41-0d5e7b2c8f13:1843302",
    host: "bench-01",
  }
);
