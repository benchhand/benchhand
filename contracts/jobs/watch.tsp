// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The lines of `benchhand jobs watch <id>` (bead bhn-ttpum): one JSON document per line on stdout, as the command
// follows one job of the project's jobs journal until it ends. The ids, statuses, findings and next actions are
// jobs/job's, common/finding's and envelope/envelope's, never a copy.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../envelope/envelope.tsp";
import "./job.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}jobs/watch/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `jobs/watch.schema.json` (version `0.1.0`) is provisional and new (bead `bhn-ttpum`). Its root, `JobWatchLine`, is one line that `benchhand jobs watch <id>` prints on stdout: exactly one of `job.status`, `job.stage`, `job.progress`, `job.finding` and `job.ended`, each a closed object with `type`, the `job_id` and its own fields. The command prints `job.status` for the job's first status and each change, `job.stage` for each stage line its build writes to the job's log, `job.progress` as a build stage starts, each finding of the job's final result as `job.finding`, and `job.ended` last, once, whose `outcome` and `exit_code` are the command's exit: `pass` 0, `fail` 1, `unknown` 3, `cancelled` 4 and `error` 5. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Jobs.Watch;

/** Provisional: one line that benchhand jobs watch prints on stdout, as the command follows one job until it ends. job.ended is the last line, printed once, and its exit_code is the command's exit code. Exactly one line model matches */
@summary("JobWatchLine")
@id("${ID_PREFIX}jobs/watch.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@oneOf
union JobWatchLine {
  JobWatchStatusLine,
  JobWatchStageLine,
  JobWatchProgressLine,
  JobWatchFindingLine,
  JobWatchEndedLine,
}

/** The job's status: its first one, then each change */
model JobWatchStatusLine {
  type: "job.status";
  job_id: Jobs.Job.JobId;
  status: Jobs.Job.JobStatus;
}

/** A stage of a build, as the job's log records it: started as it begins, ended with its seconds. A stage timed elsewhere, such as one part's build, is only ended */
model JobWatchStageLine {
  type: "job.stage";
  job_id: Jobs.Job.JobId;
  stage: JobWatchStageName;

  /** What the stage ran on, such as a provider or a part, or null */
  detail: JobWatchStageDetail | null;

  state: "started" | "ended";

  /** The stage's seconds once it ended, null as it starts */
  @minValue(0)
  seconds: float64 | null;

  /** When the log recorded the line */
  at: Jobs.Job.UtcTimestamp;
}

/** The job's progress as a build stage starts: the fraction of the build's stages done and the one running */
model JobWatchProgressLine {
  type: "job.progress";
  job_id: Jobs.Job.JobId;
  progress: Jobs.Job.JobProgress;
}

/** One finding of the job's final result, or of the answer that ends the watch */
model JobWatchFindingLine {
  type: "job.finding";
  job_id: Jobs.Job.JobId;
  finding: Common.Finding.Finding;
}

/** The last line: how the job ended, and the command's exit code. pass 0: the job succeeded and its credited verdict is pass: a build's is the weakest of the check results its evidence credits, any other job's the verdict of its final result. fail 1: that verdict is fail. unknown 3: it is unknown or not_assessed, or there is none, since nothing assessed is no pass. cancelled 4: the job was cancelled. error 5: the job failed or was interrupted, its result can't be credited, or the watch couldn't follow it, or was stopped; the findings before this line say why */
model JobWatchEndedLine {
  type: "job.ended";
  job_id: Jobs.Job.JobId;

  /** The job's last status, or null when the watch never read one */
  status: Jobs.Job.JobStatus | null;

  outcome: JobWatchOutcome;

  @minValue(0)
  @maxValue(5)
  exit_code: integer;

  /** The credited verdict of the job's final result, or null when nothing was assessed */
  verdict: Envelope.Envelope.Verdict | null;

  /** The calls to make next, such as the re-run of an interrupted job */
  next_actions: Envelope.Envelope.EnvelopeNextAction[];
}

/** How a watched job ended, as JobWatchEndedLine gives it with its exit code */
union JobWatchOutcome {
  "pass",
  "fail",
  "unknown",
  "cancelled",
  "error",
}

/** A stage's name, as the build's stage clock writes it */
@pattern("^[a-z][a-z0-9_]{0,63}$")
@maxLength(64)
scalar JobWatchStageName extends string;

/** What a stage ran on: at most 200 characters, none of them a control character */
@pattern("^[^\\u0000-\\u001f\\u007f]*$")
@maxLength(200)
scalar JobWatchStageDetail extends string;

@@example(
  JobWatchLine,
  #{
    type: "job.status",
    job_id: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    status: "running",
  }
);
@@example(
  JobWatchLine,
  #{
    type: "job.stage",
    job_id: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    stage: "parts",
    detail: null,
    state: "started",
    seconds: null,
    at: "2027-01-02T10:00:01.250Z",
  }
);
@@example(
  JobWatchLine,
  #{
    type: "job.stage",
    job_id: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    stage: "part",
    detail: "WB-0001",
    state: "ended",
    seconds: 4.211,
    at: "2027-01-02T10:00:05.461Z",
  }
);
@@example(
  JobWatchLine,
  #{
    type: "job.progress",
    job_id: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    progress: #{ fraction: 0.1, message: "process running" },
  }
);
@@example(
  JobWatchLine,
  #{
    type: "job.finding",
    job_id: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    finding: #{
      code: "check.clearance",
      severity: "error",
      subject: "WB-0001",
      message: "the clearance is 0.2 mm, under the 0.5 mm the requirement asks",
    },
  }
);
@@example(
  JobWatchLine,
  #{
    type: "job.ended",
    job_id: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    status: "succeeded",
    outcome: "fail",
    exit_code: 1,
    verdict: "fail",
    next_actions: #[],
  }
);
