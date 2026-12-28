// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The message of a release's annotated tag object refs/tags/release/<pfx><semver>, a JSON document: the stored
// approval and the issued zip's name and sha256 (design-v8.7 §§3, 5 Release, step 4; V7-7; bead bhn-hdcaj.6, M4.6).
// The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "./approval.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/release-tag/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/release-tag.schema.json` (version `0.1.0`) is provisional and new. Its root, `ReleaseTagMessage`, is the JSON message of a release's annotated tag object `refs/tags/release/<pfx><semver>`, which targets the build commit (design-v8.7 §§3, 5 Release, step 4; V7-7; bead `bhn-hdcaj.6`, M4.6): `format` (`benchhand.release-tag/1`, the format dispatch key [C-40]), `approval`, the stored `approval.json` of `store/approval`, and `zip`, the issued archive's `name` in `exports/` and its `sha256`. It is written as one line of RFC 8785 bytes; a signed tag carries git's signature after that line. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.ReleaseTag;

/** Provisional: the JSON message of a release tag object (design-v8.7 §5 Release, step 4). approval is the stored approval.json the release was composed from, and zip names the issued archive and its sha256: the two claims of a release. The object is closed */
@summary("ReleaseTagMessage")
@id("https://benchhand.dev/contracts/store/release-tag.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model ReleaseTagMessage {
  format: "benchhand.release-tag/1";
  approval: Store.Approval.ReleaseApproval;
  zip: ReleaseZip;
}

/** The issued archive: its file name in exports/, <project>-<pfx><semver>-<sha8>.zip, and the sha256 of its bytes */
model ReleaseZip {
  @minLength(5)
  @maxLength(400)
  @pattern("^[^/\\\\\\u0000-\\u001f\\u007f]+\\.zip$")
  name: string;

  sha256: Provider.Protocol.Sha256;
}

@@example(
  ReleaseTagMessage,
  #{
    format: "benchhand.release-tag/1",
    approval: #{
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
      waivers: #[],
      drift_accepted: "waived",
    },
    zip: #{
      name: "lamp-fdm-0.1.0-9f86d081.zip",
      sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    },
  }
);
