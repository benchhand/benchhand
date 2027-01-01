// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// approval.json: the stored release approval, which the commit <P>/release-pending/<semver> holds beside the exact
// manifest.json bytes (design-v8.7 §§3, 5 Release, step 2; VC-RC8; bead bhn-hdcaj.5, M4.5). The format field is the
// record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../project/decision.tsp";
import "../provider/protocol.tsp";
import "../release/view.tsp";
import "./manifest.tsp";
import "./result.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/approval/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/approval.schema.json` 0.2.0 adds the optional `by_source` to `approval`: where `by` came from, `call`, `config` or `git` (`project/decision`'s `ProjectApprovalBySource`), as `release.approve` fills `by` when a call omits it (bead `bhn-41rth`). It is optional, so a stored approval written before this version still validates, and a reader of this version accepts an earlier record. The objects are closed, so a reader of an earlier version doesn't ignore it, in `approval.json` or in the `manifest.json` and release tag message that repeat the approval: a pending release approved by this version can't be composed there (`release.compose` gives `release.record_unreadable`), and a release tag this version wrote is reported damaged (`release.tag_damaged`) by `version.verify`. Migration note: none for an upgrade; after a downgrade, withdraw and approve again each pending release, and expect the damaged-tag report for each release composed by this version. `docs/release/upgrade-notes.md` has the three consequences together.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/approval.schema.json` (version `0.1.0`) is provisional and new. Its root, `ReleaseApproval`, is `approval.json`, which the commit `<P>/release-pending/<semver>` holds beside the exact `manifest.json` bytes (design-v8.7 §§3, 5 Release, step 2; VC-RC8; bead `bhn-hdcaj.5`, M4.5): `format` (`benchhand.approval/1`, the format dispatch key [C-40]), `version`, `version_commit`, `build_commit`, `view_sha256`, the digest of the gate view the user approved, `payload`, every zip entry but `manifest.json` with its sha256 and size, `approval` (`by`, `channel`, `quote` and `at`, in UTC to the second), `waivers`, each with its (check, subject) and reason, and `drift_accepted`, how the release reads `drift_accepted`: `pass`, `not_applicable` or `waived`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Approval;

/** Provisional: a stored release approval, approval.json (design-v8.7 §5 Release, step 2). view_sha256 binds it to the gate view the user read; payload is that view's; waivers are the person's reasons for each waived (check, subject). The object is closed */
@summary("ReleaseApproval")
@id("${ID_PREFIX}store/approval.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model ReleaseApproval {
  format: "benchhand.approval/1";
  version: Store.Manifest.ManifestSemver;
  version_commit: Store.Manifest.CommitId;
  build_commit: Store.Manifest.CommitId;
  view_sha256: Provider.Protocol.Sha256;

  @maxItems(100000)
  payload: Release.View.PayloadEntry[];

  approval: ReleaseApprovalGiven;

  @maxItems(10000)
  waivers: Release.View.ReleaseWaiver[];

  drift_accepted: DriftReading;
}

/** Who approved the release, where, their words, and when, in UTC to the second */
model ReleaseApprovalGiven {
  by: Project.Decision.ProjectApprovalBy;

  /** Where by came from: the call, the user's configured name, or git's user.name. Absent in an approval stored before the field existed */
  by_source?: Project.Decision.ProjectApprovalBySource;

  channel: Project.Decision.ProjectApprovalChannel;
  quote: Project.Decision.ProjectApprovalQuote;
  at: Store.Result.ResultTimestamp;
}

/** How the approved release reads drift_accepted: pass, not_applicable, or waived */
union DriftReading {
  "pass",
  "not_applicable",
  "waived",
}

@@example(
  ReleaseApproval,
  #{
    format: "benchhand.approval/1",
    version: "0.1.0",
    version_commit: "1111111111111111111111111111111111111111",
    build_commit: "2222222222222222222222222222222222222222",
    view_sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    payload: #[
      #{
        path: "env/lock.txt",
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        size: 1024,
      }
    ],
    approval: #{
      by: "Sjors",
      channel: "chat",
      quote: "Release 0.1.0 with those waivers",
      at: "2026-12-24T10:00:00Z",
    },
    waivers: #[
      #{
        check: "drift_accepted",
        subject: "project",
        reason: "First release of this design; no earlier build to drift from",
      }
    ],
    drift_accepted: "waived",
  }
);
