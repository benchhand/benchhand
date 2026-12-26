// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The handover zip's manifest.json (design-v8.7 §10; §5 Release, step 2; VC-RC8, O11, O28; bead bhn-hdcaj.5, M4.5).
// release.approve derives its exact bytes from the stored approval and the build tree, and stores them beside
// approval.json before any zip is composed; release.compose copies them byte for byte.

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "../release/view.tsp";
import "./approval.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/release-manifest/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/release-manifest.schema.json` (version `0.1.0`) is provisional and new. Its root, `ReleaseManifest`, is the handover zip's `manifest.json` (design-v8.7 §10; §5 Release, step 2; VC-RC8, O11, O28; bead `bhn-hdcaj.5`, M4.5): `format` (`benchhand.release/1`), `version`, `project_id`, `version_commit`, `build_commit`, `view_sha256`, `manifest`, the version's own `store/manifest` document, `receipt_sha256`, the sha256 of the build's `receipt.json`, `machines`, each machine snapshot's sha256 by process, `release_checks`, each release result of the gate view with `reading`, `pass` or `waived`, `approval`, `waivers`, each with its (check, subject) and reason, `mates_with`, `missing`, the source paths left out, and `entries`, every other zip entry with its path, sha256 and size. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.ReleaseManifest;

/** Provisional: the handover zip's manifest.json (design-v8.7 §10). Derived from the stored approval and the build tree, and stored with the approval before the zip is composed. release_checks are the gate view's results, each with how the approval reads it: pass, or waived where the approval waived its warn and unknown pairs, never measured. The object is closed */
@summary("ReleaseManifest")
@id("https://benchhand.dev/contracts/store/release-manifest.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model ReleaseManifest {
  format: "benchhand.release/1";
  version: Store.Manifest.ManifestSemver;

  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  project_id: string;

  version_commit: Store.Manifest.CommitId;
  build_commit: Store.Manifest.CommitId;
  view_sha256: Provider.Protocol.Sha256;

  /** The version's manifest, .benchhand/version/manifest.json */
  manifest: Store.Manifest.VersionManifest;

  /** The sha256 of the build's receipt.json */
  receipt_sha256: Provider.Protocol.Sha256;

  /** The sha256 of each machine snapshot, by process id */
  machines: Record<Provider.Protocol.Sha256>;

  @maxItems(100000)
  release_checks: ApprovedResult[];

  approval: Store.Approval.ReleaseApprovalGiven;

  @maxItems(10000)
  waivers: Release.View.ReleaseWaiver[];

  @maxItems(10000)
  mates_with: Release.View.MatesWith[];

  @maxItems(100000)
  missing: Release.View.PayloadPath[];

  @maxItems(100000)
  entries: Release.View.PayloadEntry[];
}

/** A release result as the approval reads it: pass when it is pass or not_applicable, waived when the approval waived each of its warn and unknown pairs */
model ApprovedResult {
  ...Release.View.ReleaseResult;
  reading: "pass" | "waived";
}

@@example(
  ReleaseManifest,
  #{
    format: "benchhand.release/1",
    version: "0.1.0",
    project_id: "01JH0000000000000000000000",
    version_commit: "1111111111111111111111111111111111111111",
    build_commit: "2222222222222222222222222222222222222222",
    view_sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    manifest: #{
      format: "benchhand.version/2",
      version: "0.1.0",
      line: "main",
      message: "First version",
      author: "user",
      created_at: "2026-12-22T20:40:00Z",
      project: ".",
      project_id: "01JH0000000000000000000000",
      parser: #{ name: "tomllib", version: "3.12.8" },
      source: #{},
      inputs: #{},
      parts: #{},
      machines: #{},
      entities_sha256: "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
    },
    receipt_sha256: "7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a3c5e7b9d1f3a5c7e9b1d3f5a7c9e",
    machines: #{},
    release_checks: #[
      #{
        check: "requirements_met",
        subject: "REQ-004",
        status: "unknown",
        reason: "requirement.not_measured",
        message: "REQ-004 names no quantity",
        credit: "none",
        covers: #[],
        reading: "waived",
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
        check: "requirements_met",
        subject: "REQ-004",
        reason: "The load was hung on the bench prototype for a day without sag",
      }
    ],
    mates_with: #[],
    missing: #[],
    entries: #[
      #{
        path: "env/lock.txt",
        sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        size: 1024,
      }
    ],
  }
);
