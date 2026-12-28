// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// release.withdraw: clear a pending release that the user doesn't want composed (design-v8.7 §5 Delete; bead
// bhn-dvcjf.3, M5.3).

import "@typespec/json-schema";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/release/withdraw/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `release/withdraw.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Delete; bead `bhn-dvcjf.3`, M5.3). Its root, `ReleaseWithdrawArguments`, is the arguments of `release.withdraw`: `version`, and `pending_commit`, the commit of the pending approval the caller means, as `release.approve` gave it, which binds the call to that one approval; it carries its write tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`, destructive, since it drops the stored approval). The payload, `ReleaseWithdrawPayload`, names the `version`, the deleted `pending_ref` `<P>/release-pending/<semver>` and the `pending_commit` it named, which held `approval.json` and `manifest.json`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Release.Withdraw;

const releaseWithdrawTool: Tool.Descriptor.ToolDescriptor = #{
  name: "release.withdraw",
  title: "Withdraw a pending release",
  description: "Clears a release that release.approve stored and release.compose hasn't issued: it deletes the pending ref refs/benchhand/<project-id>/release-pending/<semver>, so the stored approval no longer composes. A zip already composed from it stays untagged in exports/. The version can then be approved again, or deleted with version.delete. pending_commit binds the call to one approval, the commit release.approve gave: a pending ref that names another commit, such as an approval stored since, gives release.pending_moved and stays pending, so a retry never withdraws a newer approval. A version with no pending release gives release.not_pending, which is also what a retry finds after the first call withdrew it, and a released one gives release.released; each changes nothing. Runs under the project lock, at any flow stage.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of release.withdraw (design-v8.7 §5 Delete). version names a saved version of the open project whose release is pending, without its tag prefix or with it; pending_commit is the commit of the approval to withdraw, as release.approve gave it. The payload is ReleaseWithdrawPayload */
@summary("benchhand release.withdraw arguments, provisional")
@id("https://benchhand.dev/contracts/release/withdraw.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", releaseWithdrawTool)
@extension("x-tool-payload", ReleaseWithdrawPayload)
model ReleaseWithdrawArguments {
  /** The saved version, by its name or its tag's */
  @minLength(1)
  @maxLength(300)
  version: string;

  /** The commit of the pending approval, as release.approve gave it */
  pending_commit: Store.Manifest.CommitId;
}

/** What release.withdraw returns: the version, the pending ref it deleted and the commit that ref named */
model ReleaseWithdrawPayload {
  version: Store.Manifest.ManifestSemver;

  /** refs/benchhand/<project-id>/release-pending/<semver> */
  @minLength(1)
  @maxLength(400)
  pending_ref: string;

  pending_commit: Store.Manifest.CommitId;
}

@@example(
  ReleaseWithdrawArguments,
  #{
    version: "0.1.0",
    pending_commit: "4444444444444444444444444444444444444444",
  }
);
@@example(
  ReleaseWithdrawPayload,
  #{
    version: "0.1.0",
    pending_ref: "refs/benchhand/01JH0000000000000000000001/release-pending/0.1.0",
    pending_commit: "4444444444444444444444444444444444444444",
  }
);
