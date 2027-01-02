// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The events of GET /api/events, a Server-Sent Events stream (design-v8.8-m6 §M6.1 Events; bead bhn-bn3w.9.31):
// one model per event, each the JSON of one message's data. The ids are store/manifest's, jobs/job's and
// project/flow's, never a copy.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../jobs/job.tsp";
import "../project/flow.tsp";
import "../store/manifest.tsp";
import "../store/pending-save.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}serve/events/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `serve/events.schema.json` moves from 0.3.0 to 0.4.0 (bead `bhn-fv377`: a cancelled build kept showing as building until a reload). `build.cancelled` is new, the eleventh event: a `model/build` job was cancelled, by `jobs.cancel` or because a build of a newer version superseded it. It carries the job and its version, and is told once, after `build.queued` for a job first seen cancelled, as a cancelled job may never have started. A client that shows the job as building stops doing so. Migration note: a client that doesn't know `build.cancelled` keeps showing the job as running until it reads the routes again, as before; one that does clears it.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `serve/events.schema.json` moves from 0.2.0 to 0.3.0 (bead `bhn-86eah`, the r1 P0 of #1563). `feed.degraded` is new, the tenth event: the feed can no longer read the project's version tags or build refs (the project holds more tags or refs than one poll reads), so it tells no `version.saved`, `build.attached`, `build.failed` of a ref or `release.composed` until it reads them again. A client that gets it must not claim live updates, nor that a build is running, until it reads the routes again; the stream ends the degradation with `resync`, and it sends `feed.degraded` again to a stream that opens, or that gets a `resync`, while the feed is degraded. Migration note: additive; a consumer that ignores a type it doesn't know goes on showing live updates the feed no longer has, so it should handle `feed.degraded`.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `serve/events.schema.json` moves from 0.1.0 to 0.2.0, with no change to any shape (bead `bhn-asfud`, the r1 P2 of #1533). `build.attached` now means what its text says: the ref `<P>/builds/<V>` names a whole attached build of the version, checked by its receipt as `attached_receipt` checks it (its commit's parent is the version commit, its receipt, `checks.json` and tree inventory agree), and not only a ref that peels to a commit. A ref that is no whole build of its version tells no event. The bytes of each output aren't read, so a consumer that needs them reads the build through `GET /api/build/<V>` and the file routes, which hold each to its receipt row. Migration note: none; a consumer that refetched on the event still does, and one that credited it as a commit now gets it only for a build whose receipt holds together.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/events.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1 Events; bead `bhn-bn3w.9.31`). Its root, `ServeEvent`, is the `data` of one message of `GET /api/events`, a Server-Sent Events stream whose `event` is the data's `type` and whose `id` is the event's place in the stream: exactly one of `version.saved`, `build.queued`, `build.started`, `build.finished`, `build.attached`, `build.failed`, `release.composed`, `flow.stage_changed` and `resync`, each a closed object with `type` and its own fields. `resync` tells a client that reconnected with a `Last-Event-ID` the stream no longer holds to read every route again. The prototype's `gate.opened`, `gate.decided` and `record.changed` aren't events. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Events;

/** Provisional: the data of one message of GET /api/events, a Server-Sent Events stream (design-v8.8-m6 §M6.1 Events). Each message's event field is the data's type and its id field the event's place in the stream, so a client that reconnects with Last-Event-ID resumes after it; one whose id the stream no longer holds gets resync first. The stream's heartbeat is an SSE comment line, which carries no data. Exactly one event model matches */
@summary("ServeEvent")
@id("${ID_PREFIX}serve/events.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/events (text/event-stream)")
@oneOf
union ServeEvent {
  VersionSavedEvent,
  BuildQueuedEvent,
  BuildStartedEvent,
  BuildFinishedEvent,
  BuildAttachedEvent,
  BuildFailedEvent,
  BuildCancelledEvent,
  ReleaseComposedEvent,
  FlowStageChangedEvent,
  ResyncEvent,
  FeedDegradedEvent,
}

/** A named save made a version: its tag points at its version commit */
model VersionSavedEvent {
  type: "version.saved";
  version: Store.Manifest.ManifestSemver;
  tag: Store.PendingSave.TagName;
  version_commit: Store.Manifest.CommitId;
}

/** A build of a version was queued as a job */
model BuildQueuedEvent {
  type: "build.queued";
  job: Jobs.Job.JobId;
  version: Store.Manifest.ManifestSemver;
}

/** A queued build's job started */
model BuildStartedEvent {
  type: "build.started";
  job: Jobs.Job.JobId;
  version: Store.Manifest.ManifestSemver;
}

/** A build's job finished with its outputs; build.attached follows when the build is kept */
model BuildFinishedEvent {
  type: "build.finished";
  job: Jobs.Job.JobId;
  version: Store.Manifest.ManifestSemver;
}

/** A finished build was attached as the version's kept build, <P>/builds/<V>: whole by its receipt, its commit's parent the version commit, though no output's bytes were read */
model BuildAttachedEvent {
  type: "build.attached";
  version: Store.Manifest.ManifestSemver;
  build_commit: Store.Manifest.CommitId;
}

/** A build's job failed, or its build lacked a planned output and was recorded as failed; reason says why */
model BuildFailedEvent {
  type: "build.failed";
  job: Jobs.Job.JobId;
  version: Store.Manifest.ManifestSemver;
  reason: Common.Finding.FindingCode;
}

/** A build's job was cancelled, by jobs.cancel or a build of a newer version that superseded it; it never counts as the version's build */
model BuildCancelledEvent {
  type: "build.cancelled";
  job: Jobs.Job.JobId;
  version: Store.Manifest.ManifestSemver;
}

/** A release of a version was composed: its release tag exists */
model ReleaseComposedEvent {
  type: "release.composed";
  version: Store.Manifest.ManifestSemver;

  /** The release tag's name, release/ and the version's tag name, such as release/v0.2.0 */
  @maxLength(520)
  @pattern("^release/[^/\\u0000-\\u001f\\u007f]+$")
  tag: string;
}

/** The project's current flow stage changed: from is the stage before, null when there was none */
model FlowStageChangedEvent {
  type: "flow.stage_changed";
  from: global.Project.Flow.FlowName | null;
  to: global.Project.Flow.FlowName;
}

/** The client reconnected with a Last-Event-ID the stream no longer holds, or the stream lost events: read every route again */
model ResyncEvent {
  type: "resync";
}

/** The feed can't read the project's version tags or build refs, so it tells no tag or ref event until it reads them again: the client shows no live updates, shows no build as running, and reads every route again; resync ends it */
model FeedDegradedEvent {
  type: "feed.degraded";
}

@@example(
  ServeEvent,
  #{
    type: "version.saved",
    version: "0.2.0",
    tag: "v0.2.0",
    version_commit: "4444444444444444444444444444444444444444",
  }
);
@@example(
  ServeEvent,
  #{ type: "build.queued", job: "01KDG0A1B2C3D4E5F6G7H8J9K0", version: "0.2.0" }
);
@@example(
  ServeEvent,
  #{
    type: "build.started",
    job: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    version: "0.2.0",
  }
);
@@example(
  ServeEvent,
  #{
    type: "build.finished",
    job: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    version: "0.2.0",
  }
);
@@example(
  ServeEvent,
  #{
    type: "build.attached",
    version: "0.2.0",
    build_commit: "5555555555555555555555555555555555555555",
  }
);
@@example(
  ServeEvent,
  #{
    type: "build.cancelled",
    job: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    version: "0.9.0",
  }
);
@@example(
  ServeEvent,
  #{
    type: "build.failed",
    job: "01KDG0A1B2C3D4E5F6G7H8J9K0",
    version: "0.2.0",
    reason: "output.missing",
  }
);
@@example(
  ServeEvent,
  #{ type: "release.composed", version: "0.2.0", tag: "release/v0.2.0" }
);
@@example(
  ServeEvent,
  #{ type: "flow.stage_changed", from: "concept", to: "develop" }
);
@@example(ServeEvent, #{ type: "resync" });
@@example(ServeEvent, #{ type: "feed.degraded" });
