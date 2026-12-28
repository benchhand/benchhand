// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/versions (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): version.list's saved versions, each
// with the first line of its message and its kept build. A listed version is version/list's, never a copy.

import "@typespec/json-schema";
import "../version/list.tsp";
import "./shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/versions/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `serve/versions.schema.json` moves from 0.1.0 to 0.2.0, a breaking change, announced by the minor version while the contract is 0.x (review of bead `bhn-dvcjf.3`, M5.3). Each `ServeVersion` holds every field of `version/list`'s `ListedVersion` 0.2.0, so it gains the required `tag_object`, the tag object its tag names. Migration note: nothing stored changes; a client that validates the body takes 0.2.0's schema.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/versions.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeVersions`, is the body of `GET /api/versions`: `versions`, `version.list`'s saved versions oldest first, at most 10,000, each a `ServeVersion` that holds every field of `version/list`'s `ListedVersion` plus `summary`, the first line of its message, and `build`, its kept build with the counts of its `checks.json`, or null when it has none; and `previous`, the version the next save follows. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Versions;

/** Provisional: the body of GET /api/versions, from version.list and each version's kept build (design-v8.8-m6 §M6.1). It reads the tags, manifests and build refs only, takes no lock, and writes nothing. The object is closed */
@summary("ServeVersions")
@id("https://benchhand.dev/contracts/serve/versions.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/versions")
model ServeVersions {
  /** The saved versions in semver order, oldest first, at most the newest 10,000, as version.list lists them */
  @maxItems(10000)
  versions: ServeVersion[];

  /** The mainline version the next save follows, or null before the first */
  previous: Store.Manifest.ManifestSemver | null;
}

/** One saved version, as version.list lists it, with summary, the first line of its message, and build, its kept build, or null when the version has no kept build. A version with no kept build has no check counts: it is not built, never a build that passed */
model ServeVersion {
  ...Version.List.ListedVersion;

  /** The first line of message */
  @minLength(1)
  @extension("not", #{ pattern: "[\\n\\r]" })
  summary: string;

  build: Serve.Shared.ServeBuild | null;
}

@@example(
  ServeVersions,
  #{
    versions: #[
      #{
        version: "0.1.0",
        tag: "v0.1.0",
        tag_object: "1111111111111111111111111111111111111111",
        version_commit: "2222222222222222222222222222222222222222",
        previous: null,
        message: "The first lamp",
        author: "agent",
        created_at: "2026-12-23T10:00:00Z",
        summary: "The first lamp",
        build: #{
          build_commit: "3333333333333333333333333333333333333333",
          counts: #{
            pass: 40,
            fail: 0,
            warn: 1,
            `unknown`: 2,
            not_applicable: 3,
          },
        },
      },
      #{
        version: "0.2.0",
        tag: "v0.2.0",
        tag_object: "6666666666666666666666666666666666666666",
        version_commit: "4444444444444444444444444444444444444444",
        previous: "0.1.0",
        message: "Thicken the head wall\n\nLMP-0004's wall goes from 1.6 to 2 mm.",
        author: "agent",
        created_at: "2026-12-23T10:05:00Z",
        bump: #{
          suggested: "minor",
          chosen: "minor",
          reasons: #[
            #{
              code: "semver.parameter_changed",
              bump: "minor",
              subject: "LMP-0004/wall",
            }
          ],
        },
        summary: "Thicken the head wall",
        build: null,
      }
    ],
    previous: "0.2.0",
  }
);
@@example(ServeVersions, #{ versions: #[], previous: null });
