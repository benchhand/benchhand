// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A failed build's log, build-failed.json in the commit that <P>/build-failed/<version-oid>/<ulid> names (design-v8.7
// §3 refs, §5 Attach; M4.3, bead bhn-hdcaj.3). The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../jobs/job.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/build-failed/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/build-failed.schema.json` (version `0.1.0`) is provisional and new. Its root, `BuildFailedLog`, is `build-failed.json`, the log in the commit that `<P>/build-failed/<version-oid>/<ulid>` names (design-v8.7 §3, §5 Attach; M4.3, bead `bhn-hdcaj.3`). Attach records a build of every part that it can't attach there: one with a part that didn't build, a planned output missing, or a job directory that doesn't hold the whole build its receipt lists. The commit's parent is the version commit, and it holds the job's `receipt.json` and `checks.json` beside the log when the job published them. The log holds `format` (`benchhand.build-failed/1`, the format dispatch key [C-40]), the `version` and `version_commit` the build read, the `job_id` of the build job, and `findings`, the errors and warnings that say why, at most 1,000. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.BuildFailed;

/** Provisional: why a build of a version wasn't attached (design-v8.7 §5 Attach). version and version_commit are the version the build read, job_id the build job, whose job directory was job-<job_id>, and findings the errors and warnings of the build and of its attach, at most 1,000. The object is closed */
@summary("BuildFailedLog")
@id("https://benchhand.dev/contracts/store/build-failed.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model BuildFailedLog {
  format: "benchhand.build-failed/1";
  version: Store.Manifest.ManifestSemver;
  version_commit: Store.Manifest.CommitId;
  job_id: Jobs.Job.JobId;

  @maxItems(1000)
  findings: Common.Finding.Finding[];
}

@@example(
  BuildFailedLog,
  #{
    format: "benchhand.build-failed/1",
    version: "0.1.0",
    version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
    job_id: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    findings: #[
      #{
        code: "output.missing",
        severity: "warning",
        subject: "project",
        message: "outputs_present: env/lock.txt has no bytes in the build",
      }
    ],
  }
);
