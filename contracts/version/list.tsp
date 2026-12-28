// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version.list tool (design-v8.7 §§3, 4; bead bhn-gp6tx.12, M2.11): the saved versions of the open project, as
// their tags and manifests hold them.

import "@typespec/json-schema";
import "../jobs/job.tsp";
import "../store/intent.tsp";
import "../store/manifest.tsp";
import "../store/pending-save.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/version/list/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `version/list.schema.json` moves from 0.1.1 to 0.2.0, a breaking change, announced by the minor version while the contract is 0.x (review of bead `bhn-dvcjf.3`, M5.3). Each `ListedVersion` gains a required `tag_object`, the tag object its tag names, which `version.delete` takes to bind its call to that one object. Migration note: nothing stored changes; a client that validates the payload takes 0.2.0's schema.
        """,
    },
    #{
      version: "0.1.1",
      note: """
        `version/list.schema.json` moves from 0.1.0 to 0.1.1, a description change (review of bead `bhn-gp6tx.12`): a project with more saved versions than the 10,000 `versions` holds lists its newest 10,000, oldest first, with the warning `version.list_capped` naming how many it left out, so the result stays within its schema. Migration note: none, because no instance changes.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `version/list.schema.json` (version `0.1.0`) is provisional and new. Its root, `VersionListInput`, is the arguments of `version.list` (design-v8.7 §§3, 4; bead `bhn-gp6tx.12`, M2.11), only an empty object. The root carries the read tool `versionListTool`: `sync`, stage-gate class `none`, phase 3, `v8_layout`, no flag, and read-only annotations. Its `$defs` hold the payload, `VersionListPayload`: `versions`, at most 10,000, each a `ListedVersion` with its `version`, `tag`, `version_commit`, the `previous` version it follows or null, the `message`, the `author`, `created_at` and the `bump` its save chose, in semver order, and `previous`, the mainline version the next save follows, or null before the first. A tag that names the project and isn't what a save writes is left out and named by a warning. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Version.List;

const versionListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.list",
  title: "List the saved versions",
  description: "Lists the saved versions of the open project, oldest first: each version's name, tag and commit, the version it follows, its message, who asked for it, when it was saved and the bump its save chose, with the reasons. Also names the version the next save follows. A project with more than 10,000 saved versions lists its newest 10,000, with the warning version.list_capped naming how many it left out. A tag that names this project and isn't what a save writes is left out, with a warning naming it. Reads the tags and manifests only, takes no lock, and writes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of version.list, only an empty object (design-v8.7 §§3, 4; bead bhn-gp6tx.12). The root carries the versionListTool descriptor, and the payload is VersionListPayload */
@summary("benchhand version.list arguments, provisional")
@id("https://benchhand.dev/contracts/version/list.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", versionListTool)
@extension("x-tool-payload", VersionListPayload)
model VersionListInput {}

/** What version.list returns: the project's saved versions in semver order, at most its newest 10,000, and previous, the mainline version the next save follows, or null before the first */
model VersionListPayload {
  @maxItems(10000)
  versions: ListedVersion[];

  previous: Store.Manifest.ManifestSemver | null;
}

/** One saved version: its name, its tag, the tag object its tag names, which version.delete takes, the version commit, the version it follows on its line, or null for the line's first, and its manifest's message, author, created_at and bump, absent on the line's first version */
model ListedVersion {
  version: Store.Manifest.ManifestSemver;
  tag: Store.PendingSave.TagName;
  tag_object: Store.Intent.ObjectId;
  version_commit: Store.Intent.ObjectId;
  previous: Store.Manifest.ManifestSemver | null;

  @minLength(1)
  message: string;

  author: Store.Manifest.ManifestAuthor;
  created_at: Jobs.Job.UtcTimestamp;
  bump?: Store.Manifest.ManifestBump;
}

@@example(VersionListInput, #{});
@@example(
  VersionListPayload,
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
      },
      #{
        version: "0.1.1",
        tag: "v0.1.1",
        tag_object: "3333333333333333333333333333333333333333",
        version_commit: "4444444444444444444444444444444444444444",
        previous: "0.1.0",
        message: "Raise the knuckle radius to 9.5 mm",
        author: "agent",
        created_at: "2026-12-23T10:05:00Z",
        bump: #{
          suggested: "patch",
          chosen: "patch",
          reasons: #[
            #{
              code: "semver.parameter_changed",
              bump: "patch",
              subject: "LMP-0004/knuckle_r",
            }
          ],
        },
      }
    ],
    previous: "0.1.1",
  }
);
