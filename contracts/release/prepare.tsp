// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// release.prepare: the gate view of a version and its kept build, and its digest (design-v8.7 §5 Release, step 1;
// bead bhn-hdcaj.5, M4.5).

import "@typespec/json-schema";
import "../project/decision.tsp";
import "../provider/protocol.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";
import "./view.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}release/prepare/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `release/prepare.schema.json` 0.2.0 adds the optional `approver` to the payload (bead `bhn-41rth`): the name `release.approve` records when its call omits `by`, and where it came from, `config` (the `[user]` table's `name` in the user's `benchhand.toml`) or `git` (git's `user.name` for the project's repository), so the agent shows the user that name and confirms it instead of asking. It is outside `view`, so `view_sha256` doesn't change with it, and it is absent when neither name is set. The change is additive. Migration note: none.
        """,
    },
    #{
      version: "0.1.1",
      note: """
        `release/prepare.schema.json` 0.1.1 changes only the description of `release.prepare` (bead `bhn-06otg`): a gate view over the result bound comes in parts, since `release/view` 0.1.1 marks its lists `x-bounded`, and the caller calls `result.retrieve` until no part is left and shows the whole view before it asks for an approval. `view_sha256` binds the whole view, as before. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `release/prepare.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Release, step 1; bead `bhn-hdcaj.5`, M4.5). Its root, `ReleasePrepareArguments`, is the arguments of `release.prepare`, only `version`, and carries its read tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`). The payload, `ReleasePreparePayload`, is the gate view, `release/view`'s `ReleaseView`, and `view_sha256`, the sha256 of the view's RFC 8785 bytes, which `release.approve` takes. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Release.Prepare;

const releasePrepareTool: Tool.Descriptor.ToolDescriptor = #{
  name: "release.prepare",
  title: "Prepare a release: the gate view",
  description: "Reads a saved version and its kept build and returns the release gate view: each release check (save_checks, build_checks, outputs_present, requirements_met per must requirement, drift_accepted and machine_resolved) with the pairs it covers; waivable, each (check, subject) that is warn or unknown and needs a waiver naming it; failed, each pair that fails, which no waiver covers; and the payload, every zip entry but manifest.json with its sha256 and size. Returns view_sha256, the digest release.approve takes, which binds the whole view, and approver, the name release.approve records when its call omits by and where it came from (the user's configured name, else git's user.name): show it to the user and confirm it with them instead of asking who they are; it is absent when neither is set, and then ask for the name and pass it as by. A view over the result bound comes in parts: call result.retrieve with the handle in the next actions until no part is left, and join each list's slices in order. Show the whole view to the user and ask for their approval and a reason for each waiver. Runs at any flow stage, takes no lock and writes nothing. A version with no kept build gives release.not_built; a zip entry the build planned no role for gives release.unplanned_entry.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of release.prepare (design-v8.7 §5 Release, step 1). version names a saved version of the open project, without its tag prefix or with it. The payload is ReleasePreparePayload */
@summary("benchhand release.prepare arguments, provisional")
@id("${ID_PREFIX}release/prepare.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", releasePrepareTool)
@extension("x-tool-payload", ReleasePreparePayload)
model ReleasePrepareArguments {
  /** The saved version, by its name or its tag's */
  @minLength(1)
  @maxLength(300)
  version: string;
}

/** What release.prepare returns: the gate view, view_sha256, the sha256 of its RFC 8785 bytes, and the approver release.approve would record for a call that omits by */
model ReleasePreparePayload {
  view_sha256: Provider.Protocol.Sha256;
  view: Release.View.ReleaseView;

  /** Who release.approve records as the approver when its call gives no by. Outside view, so view_sha256 doesn't cover it. Absent when neither the user's configured name nor git's user.name is set */
  approver?: ReleaseApprover;
}

/** The name a release approval takes when its call omits by, and where it came from */
model ReleaseApprover {
  /** The name, at most 200 characters */
  name: Project.Decision.ProjectApprovalBy;

  /** config: the [user] table's name in the user's benchhand.toml. git: git's user.name for the project's repository */
  source: ReleaseApproverSource;
}

/** Where the approver's name came from: the user's configuration or git */
union ReleaseApproverSource {
  "config",
  "git",
}

@@example(ReleasePrepareArguments, #{ version: "0.1.0" });
