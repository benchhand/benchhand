// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// release.approve: the user's approval of a release, bound to the gate view by its digest, with a reason for each
// waiver (design-v8.7 §5 Release, step 2; O11; bead bhn-hdcaj.5, M4.5).

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "../store/manifest.tsp";
import "../project/decision.tsp";
import "../store/approval.tsp";
import "../tool/descriptor.tsp";
import "./prepare.tsp";
import "./view.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}release/approve/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `release/approve.schema.json` 0.2.0 makes `by` optional on `release.approve` and adds the optional `approver` (bead `bhn-41rth`). A call that omits `by` takes the name from the `[user]` table's `name` in the user's `benchhand.toml`, else git's `user.name` for the project's repository, and the stored approval records which in `by_source` (`store/approval` 0.2.0); an explicit `by` wins and is recorded as `call`. A call that omits `by` must also echo, as `approver`, the name and source `release.prepare` returned and the user confirmed: it is refused with `release.approver_unconfirmed`, and nothing is written, when it doesn't or when the name now in force differs, for example after git's `user.name` changed between the two calls. With neither name set the call is refused with `release.approval_missing`, naming both places. The change loosens a required argument and adds an optional one, so it is additive for a new reader. An older `release.approve` still requires `by`, so a caller that relies on the omission needs this release. Migration note: a release approved by this version stores `by_source` in `approval.json` and `manifest.json`, and a reader of an earlier release refuses it; see the downgrade notes in `store/approval` 0.2.0 and `docs/release/upgrade-notes.md`.
        """,
    },
    #{
      version: "0.1.1",
      note: """
        `release/approve.schema.json` 0.1.1 changes only the description of `release.approve` (bead `bhn-06otg`): on the MCP surface it approves only a `view_sha256` whose gate view this project and session were served whole, every part retrieved with `result.retrieve` and none with an `envelope.part_unshowable` stand-in, and refuses any other with `release.view_unserved`, writing nothing. The arguments, the payload and the stored records don't change. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `release/approve.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Release, step 2; O11; bead `bhn-hdcaj.5`, M4.5). Its root, `ReleaseApproveArguments`, is the arguments of `release.approve` and carries its write tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`): `version`, `view_sha256`, the digest `release.prepare` returned, `by` and `quote` (nonblank, at most 200 and 4,000 characters), `channel` (`chat` or `app`), and `waivers`, each a `release/view` `ReleaseWaiver` with its (check, subject) and reason, at most 10,000. The payload, `ReleaseApprovePayload`, names the pending release: `pending_ref`, `pending_commit`, the sha256 of the stored `manifest.json` bytes, and the stored approval, `store/approval`'s `ReleaseApproval`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Release.Approve;

const releaseApproveTool: Tool.Descriptor.ToolDescriptor = #{
  name: "release.approve",
  title: "Record the user's approval of a release",
  description: "Records the user's approval of a release: who gave it (by, which a call may omit: it then takes the user's configured name, else git's user.name, and release.prepare shows which, and the call then echoes it as approver), where (channel, chat or app) and their words (quote), with a reason for each waiver, each naming a (check, subject) that release.prepare listed as waivable. Call it only with the user's own answer, after they read the gate view. view_sha256 is the digest release.prepare returned; a view that changed since gives release.stale with the fresh digest, and nothing is written. Over MCP, a view_sha256 whose view this session wasn't served whole, every part of release.prepare's result retrieved and none of them lossy, gives release.view_unserved, and nothing is written. A waiver that names a pair that fails gives waiver.on_fail; a waivable pair no waiver names, or any failed pair, gives release.blocked. Under the project lock it stores approval.json and the exact manifest.json bytes in one commit named by <P>/release-pending/<version>; composing the zip comes next (release.compose). Runs at any flow stage.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of release.approve (design-v8.7 §5 Release, step 2). version names the saved version, view_sha256 the digest of the gate view the user approved, as release.prepare returned it. by, channel and quote are the user's approval: a blank by or quote, or a channel other than chat or app, is refused; by may be omitted (see by). waivers name each waivable (check, subject) with the person's reason. The payload is ReleaseApprovePayload */
@summary("benchhand release.approve arguments, provisional")
@id("${ID_PREFIX}release/approve.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", releaseApproveTool)
@extension("x-tool-payload", ReleaseApprovePayload)
model ReleaseApproveArguments {
  /** The saved version, by its name or its tag's */
  @minLength(1)
  @maxLength(300)
  version: string;

  /** The digest of the gate view the user approved, as release.prepare returned it */
  view_sha256: Provider.Protocol.Sha256;

  /** Who approved it, at most 200 characters. Optional: An explicit by always wins. When a call omits it, the tool fills it from the `name` of the `[user]` table of the user's benchhand.toml, else from git's user.name for the project's repository, and records which in the approval's by_source (config or git). With neither set the call is refused, naming both places to set one. */
  by?: Project.Decision.ProjectApprovalBy;

  /** The approver release.prepare returned and the user confirmed: its name and source. Required when the call omits by, and then it must equal the name and source release.approve would record now, else the call is refused with release.approver_unconfirmed and nothing is written. Ignored when by is given */
  approver?: Release.Prepare.ReleaseApprover;

  /** Where they approved it: chat or app */
  channel: Project.Decision.ProjectApprovalChannel;

  /** The user's own words, at most 4000 characters */
  quote: Project.Decision.ProjectApprovalQuote;

  /** A waiver for each waivable (check, subject) of the view, with the person's reason */
  @maxItems(10000)
  waivers?: Release.View.ReleaseWaiver[] = #[];
}

/** What release.approve returns: the pending release it stored, its ref and commit, the sha256 of the manifest.json bytes it holds, and the stored approval */
model ReleaseApprovePayload {
  version: Store.Manifest.ManifestSemver;

  /** <P>/release-pending/<version> */
  @minLength(1)
  pending_ref: string;

  /** The commit that holds approval.json and manifest.json */
  pending_commit: Store.Manifest.CommitId;

  /** The sha256 of the stored manifest.json bytes */
  manifest_sha256: Provider.Protocol.Sha256;

  approval: Store.Approval.ReleaseApproval;
}

@@example(
  ReleaseApproveArguments,
  #{
    version: "0.1.0",
    view_sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    by: "Sjors",
    channel: "chat",
    quote: "Release 0.1.0 with those waivers",
    waivers: #[
      #{
        check: "drift_accepted",
        subject: "project",
        reason: "First release of this design; no earlier build to drift from",
      }
    ],
  }
);
