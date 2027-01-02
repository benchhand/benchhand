// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model.build tool (spec 016, FR-014 to FR-020, FR-057, FR-064; data-model.md, model/*). Its descriptor
// carries the flag kernel-tools, off until the kernel tools' end-to-end test passes (research R12).

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../jobs/job.tsp";
import "../process/check-result.tsp";
import "../provider/protocol.tsp";
import "../record/common.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}model/build/")
@extension(
  "x-history",
  #[
    #{
      version: "0.9.0",
      note: """
        `model/build.schema.json` 0.9.0 says what the default `supersede` already stops (bead `bhn-nmsvn`): a build of the newest mainline version cancels this server's queued or running builds and topology runs (`analysis.topopt`) of older mainline versions, each named by an info finding, `build.superseded` for a build and `topopt.superseded` for a topology run, and `supersede: false` keeps both running. The descriptor's `description` and `supersede`'s say so; no shape changes. Migration note: a caller that starts a topology run of an older version and then builds a newer one passes `supersede: false` to keep the run.
        """,
    },
    #{
      version: "0.8.0",
      note: """
        `model/build.schema.json` moves from 0.7.0 to 0.8.0 (owner's 277 s clamp export, where a build's request waited for its shared kernel process behind another build's; bead `bhn-1zdp5`). `BuildStageName` gains `request_wait`: one provider request's wait for a slot of its provider, from the send to the moment it went out to the provider, or to its end when it never did, as when the host killed the process it waited on for another request's cancel, or its deadline passed after it took a slot and before its first byte, with the same `detail` as its `request` stage. A request that waited has its `request` stage from the moment it went out to its reply, and one that never went out has none. A request that took a slot at once has no `request_wait` stage, and its `request` stage runs from the send as before, once it went out: one whose deadline passed before its first byte, as while it waited for the write lock, has no stage (bead `bhn-uoykc`). The job's log writes a `request_wait` stage as an `end` line alone, with its seconds. Migration note: a consumer that reads `BuildPayload.stages` may meet the new stage name; one that adds a request's time adds its `request_wait` to its `request`.
        """,
    },
    #{
      version: "0.7.0",
      note: """
        `model/build.schema.json` moves from 0.6.0 to 0.7.0 (owner, 2027-01-02: iterate inside any stage; bead `bhn-fv377`). `BuildInput` gains the optional `supersede`, true when absent: a build of the project's newest mainline version cancels each queued or running build this server started of an older mainline version of the same project, and the pending answer carries the info finding `build.superseded` for each, which says whether this cancel stopped it, another cancel came first, or it was past its commit point. A build `project.open` started on its own (its idempotency key starts with `open-attach:`) neither supersedes nor is superseded, and neither is a build started of a version that was not the newest mainline one then, such as a hotfix, whatever is saved after it. `supersede: false` keeps older builds running, for a comparison. `BuildPayload` gains the optional `superseded_by`, a `BuildSupersededBy` that names the job and version of the build that cancelled this one: only a build whose cancel by that build was the one accepted carries it, and a cancelled build is never credited. Migration note: a consumer that reads `BuildPayload` may ignore `superseded_by`; a caller that wants an older build to run on passes `supersede: false`.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `model/build.schema.json` moves from 0.5.1 to 0.6.0 (bead `bhn-2nzqh`; result cache design, beads `bhn-kagsv` and `bhn-f01qs`). `BuildInput` gains the optional `fresh`: `true` runs every sweep side, interference pair and load case of the build and looks none of them up in the result cache (`store/result-cache-entry`), though it stores what it finds, and the part cache is still used; a release takes only a build with none reused. `BuildStageName` gains `sweep`, one side of one joint's sweep, and `interference`, one batch of pairs. `BuildStage` gains the optional `source`, `reused` alone, and `reused_from`, a `process/check-result` `CheckResultReusedFrom`, which come together: on a `sweep`, `interference` or `fea` row whose output the result cache gave, the version, commit and job that ran it, and such a row's `seconds` must be 0. No build sets either yet. Migration note: a client that sends no `fresh` sees no change; a consumer that reads `BuildPayload` may ignore the new stage names and `reused_from`.
        """,
    },
    #{
      version: "0.5.1",
      note: """
        `model/build.schema.json` moves from 0.5.0 to 0.5.1 (owner's rc.11 walkthrough: a silent stage after `assemble`; bead `bhn-07scr`). The description of `BuildStage.detail` says that a `request` stage of a `kernel/inspect` request names the operation it asked after its hook, such as `kernel-build123d kernel/inspect joint_sweep`, so each check's request is told apart. No field or constraint changes. Migration note: none.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `model/build.schema.json` moves from 0.4.0 to 0.5.0 (owner's rc.11 walkthrough, where the time of a build goes; beads `bhn-u5t3d` and `bhn-2folh`). `BuildPayload` gains the optional `stages`, at most 10,000 `BuildStage` rows, one per timed stage in the order each ended: `stage` names it (the build's top-level `parts`, `process`, `plates`, `assemble`, `checks`, `fea`, `export`, `drawings`, `finish` and `attach`; `kernel`, one kernel's `parts` request; `part`, one part's own seconds as its kernel provider reports them; `provider_start`, a provider process started for a request, its kernel import included; and `request`, one provider request), `detail` what it ran on, a provider, a part number or `<provider> <hook>`, `offset_s` the seconds from the build's start to the stage's, and `seconds` how long it took. The same stages are written to the job's log: a top-level stage a `start` and an `end` line, and one timed elsewhere (`part`, `provider_start`, `request`) its `end` line alone, with its seconds. The descriptor's description says that a `model.build` of a version and inputs a running build of this server already builds follows that job, with the info finding `build.coalesced`, rather than start another. Migration note: a consumer that reads `BuildPayload` may ignore `stages`.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `model/build.schema.json` moves from 0.3.0 to 0.4.0, announced by the minor version while the contract is 0.x (design-v8.7 §5 Attach, §14 M4.3; bead `bhn-hdcaj.3`). `BuildPayload` gains the optional `attach`, a `BuildAttach` that says where a build of every part went once its job ended: `outcome` is `attached` when the build's commit is now `<P>/builds/<version_commit>`, `kept` when a valid build of the version was there already and this one was discarded, and `failed` when the build was recorded under `<P>/build-failed/<version_commit>/<ulid>`, which leaves `builds/` free for a retry. `ref` names that ref, an `if` binding the outcome `failed` to a `build-failed/` ref and `attached` or `kept` to the `builds/` ref, and `build_commit` the commit it names. A build whose attach recorded it as failed fails its job, with this payload in its error envelope. A build of some parts, a cancelled build and an attach that stopped, such as on `build.wrong_version`, carry no `attach`. Migration note: a consumer that reads `BuildPayload` may ignore `attach`; one that wants to know whether the version has a build reads it.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `model/build.schema.json` moves from 0.2.0 to 0.3.0, a breaking change, announced by the minor version while the contract is 0.x (design-v8.7 §5 Build, §14 M3.7; bead `bhn-ni4ib.8`). `model.build` builds a saved version: `BuildInput` gains the required `version`, the name of a saved version of the open project, such as `0.1.0`, which the build resolves to its commit once and materialises into a job directory, `.benchhand/tmp/job-<ulid>/`, never reading the working tree. `BuildPayload` gains the required `version` and `version_commit`, the commit the build read. The descriptor is `v8_layout`, so the server that binds a v8 project lists it, and its description names the job directory, its receipt and `checks.json`. Migration note: a caller names the version to build; a consumer of the payload reads `version` and `version_commit` beside `job_id`, `parts` and `assembly`.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `model/build.schema.json` (version `0.2.0`) is provisional. Its root, `BuildInput`, is the arguments of `model.build` (spec 016, FR-014 to FR-020, FR-064): the optional `parts`, 1 to 5,000 unique part numbers, `kernel`, `cadquery` or `build123d`, and `idempotency_key`, spec 004's `IdempotencyKey`, which the descriptor names as its idempotency key field. It carries the `model.build` descriptor: a write tool of stage-gate class `none`, so it runs at any stage (FR-015), `sync-or-job`, behind the flag `kernel-tools`. Its payload, `BuildPayload`, requires `job_id`, the parent build job, `parts`, one `BuildPartRow` per requested part, and `assembly`, `built`, `reused` or `not_run`. A row's `state` is `built`, `reused`, `failed`, `cancelled` or `not_run`, and an `if` requires `error` exactly when the state is `failed`. `BuildPartError` has a `code`, a `message` of at most 4,000 characters and an optional project-relative `file` and `line`, and `line` needs `file`. A failed or cancelled build carries the same payload in its error envelope. Spec 016 owns it. Migration note: none, because no message of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `model/build.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Models.Build;

const ModelBuildTool: Tool.Descriptor.ToolDescriptor = #{
  name: "model.build",
  title: "Build the record",
  description: "Builds a saved version of the open project, such as 0.1.0, in a job: it resolves the version to its commit once, materialises that commit's source, [build.inputs] included, into a job directory, .benchhand/tmp/job-<ulid>/, and builds each made part from its model.py in its kernel provider, CadQuery or build123d, from the saved bytes, never the working tree. The job directory holds each part's STEP, GLB and build record, receipt.json, the version commit, the staged inputs' sha256, the expected set and each output with its sha256, and checks.json, one result per expected check: a check this build didn't run reads unknown, never pass, and an output it didn't make, such as the report or the viewer, is output.missing. Runs at any stage: building is never checked against `flow.stage`. The call returns the job's handle: jobs.status follows it, and jobs.result gives its payload. A build of every part is then attached: a whole one becomes refs/benchhand/<project-id>/builds/<version-commit>, and one with a part that didn't build or a planned output missing is recorded under build-failed/<version-commit>/<ulid>, so a retry can attach; the payload's attach says which. A version this project hasn't saved is build.version_unknown. A call for a version, parts and kernel that a build of this server already runs, one project.open started included, starts nothing: it answers that job's handle with the info finding build.coalesced. The payload's stages say where the build's time went, and jobs.status reports the stage running as its progress. A build of the newest version cancels this server's running builds and analysis.topopt runs of older versions, each named by an info finding, build.superseded or topopt.superseded, and a cancelled one's payload names it in superseded_by; supersede: false keeps them running.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync-or-job",
  idempotency_key: "idempotency_key",
  phase: 4,
  flag: "kernel-tools",
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of model.build, which builds the record into a staged build (spec 016, FR-014 to FR-020, FR-064). The root carries the ModelBuildTool descriptor, whose idempotency key field is idempotency_key, and the payload is BuildPayload. parts limits the build to those parts, and kernel, when given, must be the kernel of every part's model.py (FR-008) */
@summary("model.build arguments, provisional")
@id("${ID_PREFIX}model/build.schema.json")
@extension("x-version", "0.9.0")
@extension("x-status", "provisional")
@extension("x-tool", ModelBuildTool)
@extension("x-tool-payload", BuildPayload)
model BuildInput {
  /** The saved version to build, such as 0.1.0 */
  version: Store.Manifest.ManifestSemver;

  /** The parts to build, at least one and at most 5,000, each once; absent builds every part of the record */
  @minItems(1)
  @maxItems(5000)
  @uniqueItems
  parts?: Records.Common.pn[];

  /** The kernel every part's model.py must declare; absent takes each part's own (FR-008) */
  kernel?: Provider.Protocol.KernelName;

  /** The caller's idempotency key for this build, by spec 004's IdempotencyKey rules. A re-run under it after failed, cancelled or interrupted starts a fresh build (FR-064) */
  idempotency_key?: Jobs.Job.IdempotencyKey;

  /** true runs every sweep side, interference pair and load case and reuses none from the result cache, though it stores what it finds; the part cache is still used. A release takes only a build that reused no result. Absent, false */
  fresh?: boolean;

  /** Whether a build of the newest mainline version cancels this server's queued or running builds and topology runs (analysis.topopt) of older mainline versions of the project; absent is true. false keeps them running, for a comparison */
  supersede?: boolean;
}

/** The result of a build, the parent job's finalised payload, whether the call waited or not (FR-016, FR-057, FR-064). job_id names the parent job and its staging folder. parts holds one row per requested part, in request order. A failed or cancelled build carries the same payload in its error envelope, and nothing is staged */
model BuildPayload {
  /** The parent build job, which names the staged build's folder */
  job_id: Jobs.Job.JobId;

  /** The saved version the build read */
  version: Store.Manifest.ManifestSemver;

  /** The version's commit, the build's identity: the commit the job materialised its source from */
  version_commit: Store.Manifest.CommitId;

  /** One row per requested part, at most 5,000 */
  @minItems(1)
  @maxItems(5000)
  parts: BuildPartRow[];

  /** The assembly request: built, reused from a stored assembly, or not_run when the build stopped before it */
  assembly: BuildAssemblyState;

  /** Where a build of every part went once its job ended (design-v8.7 §5 Attach); absent for a build of some parts, a cancelled build, or an attach that stopped */
  attach?: BuildAttach;

  /** Each timed stage of the build, in the order each ended, at most 10,000; the job's log holds the same stages, a top-level one as a start and an end line and one timed elsewhere as its end line */
  @maxItems(10000)
  stages?: BuildStage[];

  /** The build of a newer version that cancelled this one (bead bhn-fv377); present only on a build whose cancel was accepted */
  superseded_by?: BuildSupersededBy;
}

/** The build that superseded a cancelled one: its job and the newer version it builds */
model BuildSupersededBy {
  job_id: Jobs.Job.JobId;
  version: Store.Manifest.ManifestSemver;
}

/** One timed stage of a build: its name, what it ran on, when it started after the build did and how long it took, in seconds. A reused stage, source reused, is a sweep, interference or fea row whose output the result cache gave: it names reused_from and its seconds are 0 */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ required: #["source"] },
      then: #{
        properties: #{
          stage: #{ `enum`: #["sweep", "interference", "fea"] },
          seconds: #{ `const`: 0 },
        },
      },
    }
  ]
)
@extension(
  "dependentRequired",
  #{ source: #["reused_from"], reused_from: #["source"] }
)
model BuildStage {
  stage: BuildStageName;

  /** What the stage ran on: a provider, a part number, or a provider and its hook, with the operation of a kernel/inspect request after it, such as kernel-build123d kernel/inspect joint_sweep */
  @minLength(1)
  @maxLength(200)
  detail?: string;

  /** Seconds from the build's start to the stage's */
  @minValue(0)
  offset_s: float64;

  /** How long the stage took, in seconds */
  @minValue(0)
  seconds: float64;

  /** reused on a sweep, interference or fea row whose output the result cache gave instead of a run; it and reused_from come together, and such a row's seconds are 0. Absent, the build ran it */
  source?: "reused";

  /** The version, commit and job that ran a reused row's output; it and source come together */
  reused_from?: Process.CheckResult.CheckResultReusedFrom;
}

/** A build stage: the build's top-level stages, one kernel's parts request (kernel), one part's own time as its kernel provider reports it (part), a provider process started for a request (provider_start), one provider request's wait for a slot of its provider behind another request, another build's too, until it went out (request_wait), one provider request that went out to its provider (request), from the moment it went out when it waited, one side of one joint's sweep (sweep) and one batch of interference pairs (interference), one side of one joint's sweep (sweep) and one batch of interference pairs (interference) */
union BuildStageName {
  "parts",
  "kernel",
  "part",
  "provider_start",
  "request_wait",
  "request",
  "process",
  "plates",
  "assemble",
  "checks",
  "fea",
  "export",
  "drawings",
  "finish",
  "attach",
  "sweep",
  "interference",
}

/** A build's attach: outcome attached when this build's commit is now <P>/builds/<version_commit>, kept when a valid build of the version was there already and this one was discarded, failed when the build was recorded under <P>/build-failed/<version_commit>/<ulid>, so builds/ stays free for a retry. ref is that ref, and build_commit the commit it names: an if binds the outcome failed to a build-failed ref and any other outcome to a builds ref. The object is closed */
@extension(
  "if",
  #{ properties: #{ outcome: #{ `const`: "failed" } }, required: #["outcome"] }
)
@extension(
  "then",
  #{
    properties: #{
      ref: #{
        pattern: "^refs/benchhand/[0-9A-HJKMNP-TV-Z]{26}/build-failed/[0-9a-f]{40}([0-9a-f]{24})?/[0-9A-HJKMNP-TV-Z]{26}$",
      },
    },
  }
)
@extension(
  "else",
  #{
    properties: #{
      ref: #{
        pattern: "^refs/benchhand/[0-9A-HJKMNP-TV-Z]{26}/builds/[0-9a-f]{40}([0-9a-f]{24})?$",
      },
    },
  }
)
model BuildAttach {
  outcome: BuildAttachOutcome;

  /** The ref, such as refs/benchhand/<project-id>/builds/<version_commit> */
  @minLength(1)
  @maxLength(512)
  @pattern("^refs/benchhand/[0-9A-HJKMNP-TV-Z]{26}/(builds/[0-9a-f]{40}([0-9a-f]{24})?|build-failed/[0-9a-f]{40}([0-9a-f]{24})?/[0-9A-HJKMNP-TV-Z]{26})$")
  ref: string;

  build_commit: Store.Manifest.CommitId;
}

/** What became of a build of every part at its attach */
union BuildAttachOutcome {
  "attached",
  "kept",
  "failed",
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

@@example(BuildInput, #{ version: "0.1.0" });
@@example(BuildInput, #{ version: "0.3.0", supersede: false });
@@example(
  BuildInput,
  #{
    version: "0.2.1",
    parts: #["LMP-0003", "LMP-0004"],
    kernel: "build123d",
    idempotency_key: "build:2026-12-18:01",
  }
);
@@example(BuildInput, #{ version: "0.10.0", fresh: true });
@@example(
  BuildPayload,
  #{
    job_id: "build-01JDQ4",
    version: "0.1.0",
    version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
    parts: #[
      #{ pn: "LMP-0001", state: "reused" },
      #{ pn: "LMP-0003", state: "built" }
    ],
    assembly: "built",
    attach: #{
      outcome: "attached",
      ref: "refs/benchhand/01KDG0A1B2C3D4E5F6G7H8J9K0/builds/3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      build_commit: "7d6c5b4a393f2a9c1d8e7b6a5f4e3d2c1b0a9f8e",
    },
  }
);
@@example(
  BuildPayload,
  #{
    job_id: "build-01JDQ5",
    version: "0.1.1",
    version_commit: "8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a393f2a9c1d",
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
@@example(
  BuildPayload,
  #{
    job_id: "build-01JDQ6",
    version: "0.9.0",
    version_commit: "9f8e7d6c5b4a393f2a9c1d8e7b6a5f4e3d2c1b0a",
    parts: #[
      #{ pn: "LMP-0001", state: "built" },
      #{ pn: "LMP-0003", state: "cancelled" }
    ],
    assembly: "not_run",
    superseded_by: #{ job_id: "build-01JDQ7", version: "0.10.0" },
  }
);
@@example(BuildSupersededBy, #{ job_id: "build-01JDQ7", version: "0.10.0" });
@@example(
  BuildPayload,
  #{
    job_id: "01JDQ5A1B2C3D4E5F6G7H8J9K0",
    version: "0.4.0",
    version_commit: "8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a393f2a9c1d",
    parts: #[#{ pn: "LMP-0001", state: "built" }],
    assembly: "built",
    stages: #[
      #{
        stage: "provider_start",
        detail: "kernel-cadquery",
        offset_s: 0.012,
        seconds: 2.104,
      },
      #{ stage: "part", detail: "LMP-0001", offset_s: 0.012, seconds: 3.75 },
      #{
        stage: "request",
        detail: "kernel-cadquery kernel/build",
        offset_s: 2.116,
        seconds: 7.2,
      },
      #{
        stage: "kernel",
        detail: "kernel-cadquery",
        offset_s: 0.012,
        seconds: 9.304,
      },
      #{ stage: "parts", offset_s: 0.01, seconds: 9.31 },
      #{ stage: "process", offset_s: 9.32, seconds: 63.1 }
    ],
  }
);
@@example(
  BuildPayload,
  #{
    job_id: "01JDQ6A1B2C3D4E5F6G7H8J9K0",
    version: "0.10.0",
    version_commit: "8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a393f2a9c1d",
    parts: #[#{ pn: "SCL-0004", state: "built" }],
    assembly: "built",
    stages: #[
      #{ stage: "sweep", detail: "j-arm/low", offset_s: 41.2, seconds: 28.4 },
      #{
        stage: "interference",
        detail: "31 pairs",
        offset_s: 69.6,
        seconds: 1.1,
      },
      #{
        stage: "fea",
        detail: "SCL-0003 tilt_left",
        offset_s: 70.7,
        seconds: 0,
        source: "reused",
        reused_from: #{
          version: "0.9.1",
          version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
          job: "01JDQ4A1B2C3D4E5F6G7H8J9K0",
        },
      }
    ],
  }
);
