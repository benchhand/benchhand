// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// release.compose: the handover zip of an approved release, written to exports/ and named by its release tag (design-v8.7
// §5 Release, steps 3 and 4; §10; §12 Bounded system git; bead bhn-hdcaj.6, M4.6).

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "../store/manifest.tsp";
import "../store/release-tag.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/release/compose/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `release/compose.schema.json` moves from 0.2.0 to 0.3.0, breaking (bead `bhn-yotcr`): 0.2.0's sealed `ReleaseComposeStopped` refuses the new property, and 0.3.0's refuses a 0.2.0 reply. `ReleaseComposeStopped` replaces the boolean `published` with the required enum `publication`: `published` when the release tag that holds this approval is in place, so the release is issued and the next open or a rerun finishes it; `not_published` when the read of that ref proves it isn't, so the approval stays pending and a rerun composes it; `unknown` when libgit2 couldn't read it. `unknown` means the tag may already be in place: rerun the same `release.compose` once reads work again, which finishes the release if its tag is in place and issues it if not. Migration note: a consumer that read `published` reads `publication`, and never takes `unknown` for "nothing is issued".
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `release/compose.schema.json` moves from 0.1.0 to 0.2.0, additive (design-v8.7 §3, What `published` means; §14 M5.5; bead `bhn-dvcjf.5`). The payload is now `ReleaseComposeResult`, one of two shapes. `ReleaseComposePayload`, on `ok`, is 0.1.0's payload, unchanged. `ReleaseComposeStopped`, on the `error` of a write that an ENOSPC, an EIO or a failed sync stopped (`store.write_failed`, `store.sync_failed` or `release.exports_unusable`), holds only `published`: true when the release tag that holds this approval is in place, so the release is issued and the next open or a rerun deletes its pending approval, and false when it isn't, so the approval stays pending and a rerun composes it. A refusal carries no payload, as before. Migration note: a consumer reads `published` on such an `error`, where the finding codes alone don't say whether the release is issued.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `release/compose.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Release, steps 3 and 4; bead `bhn-hdcaj.6`, M4.6). Its root, `ReleaseComposeArguments`, is the arguments of `release.compose`, only `version`, and carries its write tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`). The payload, `ReleaseComposePayload`, names the issued release: `version`, `release_tag`, the ref `refs/tags/release/<pfx><semver>`, `tag_object`, its object id, `zip`, the archive's path `exports/<name>` in the project folder, `zip_sha256`, and `signed`, whether git signed the tag. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Release.Compose;

const releaseComposeTool: Tool.Descriptor.ToolDescriptor = #{
  name: "release.compose",
  title: "Compose and tag an approved release",
  description: "Composes the handover zip of a release that release.approve stored, writes it to exports/<project>-<pfx><semver>-<sha8>.zip and creates the release tag refs/tags/release/<pfx><semver>, whose message holds the approval and the zip's sha256. Every entry is read from the kept build and the version's tree and checked against the approved plan; a missing or different one gives release.missing_output naming it, and nothing is tagged. A version with no stored approval gives release.not_approved. The tag is signed with git tag -s when git and user.signingkey are there, else it is unsigned with the warning release.unsigned; a signing that fails gives release.sign_failed and leaves the approval for a rerun. A rerun after a crash composes the same zip and finishes. Runs under the project lock, at any flow stage.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of release.compose (design-v8.7 §5 Release, step 3). version names a saved version of the open project whose release is approved, without its tag prefix or with it. The payload is ReleaseComposeResult */
@summary("benchhand release.compose arguments, provisional")
@id("https://benchhand.dev/contracts/release/compose.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", releaseComposeTool)
@extension("x-tool-payload", ReleaseComposeResult)
model ReleaseComposeArguments {
  /** The saved version, by its name or its tag's */
  @minLength(1)
  @maxLength(300)
  version: string;
}

/** What release.compose returns: ReleaseComposePayload on ok, the issued release, and ReleaseComposeStopped on the error of a write that stopped, which says whether the release tag is in place */
union ReleaseComposeResult {
  ReleaseComposePayload,
  ReleaseComposeStopped,
}

/** A compose that an ENOSPC, an EIO or a failed sync stopped, with the core's finding on the envelope */
model ReleaseComposeStopped {
  /** Whether the release tag that holds this approval is in place: published, the release is issued and the next open or a rerun finishes it; not_published, the read of that ref proves it isn't, the approval stays pending and a rerun composes it; unknown, libgit2 couldn't read it, so the tag may be in place and rerunning release.compose settles either way */
  publication: ReleaseComposePublication;
}

/** Whether the commit point of a stopped write is in place: published, not_published as its read proves, or unknown when libgit2 couldn't read it */
union ReleaseComposePublication {
  "published",
  "not_published",
  "unknown",
}

/** What release.compose returns on ok: the release tag and its object, the zip's path in the project folder and its sha256, and whether git signed the tag */
model ReleaseComposePayload {
  version: Store.Manifest.ManifestSemver;

  /** refs/tags/release/<pfx><semver> */
  @minLength(1)
  @maxLength(400)
  release_tag: string;

  /** The id of the release tag object */
  tag_object: Store.Manifest.CommitId;

  /** exports/<project>-<pfx><semver>-<sha8>.zip, relative to the project folder */
  @minLength(1)
  @maxLength(420)
  zip: string;

  zip_sha256: Provider.Protocol.Sha256;

  /** Whether git signed the release tag */
  signed: boolean;
}

@@example(ReleaseComposeArguments, #{ version: "0.1.0" });
@@example(ReleaseComposeStopped, #{ publication: "not_published" });
@@example(ReleaseComposeStopped, #{ publication: "published" });
@@example(ReleaseComposeStopped, #{ publication: "unknown" });
