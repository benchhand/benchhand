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
@baseUri("${ID_PREFIX}version/list/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `version/list.schema.json` moves from 0.2.0 to 0.3.0, a breaking change, announced by the minor version while the contract is 0.x (bead `bhn-bpgpx`). In the owner's rc.11 walkthrough six versions made a 33 KB payload, past the MCP result bound, so the call gave nothing readable. `version.list` lists in pages, as `record.list` does: `VersionListInput` takes the optional `cursor`, the version of the last entry of the page before, and `limit`, the most versions of the page, 1 to 10,000; with neither, the call lists every version, as before. `VersionListPayload` gains the required `total`, the versions of the whole listing, and the optional `next_cursor`, the version of the page's last entry, absent when the page ends the listing. The next page starts at the first version after the cursor in semver order, so a version saved or deleted between pages moves no other one into a gap or a repeat. Each entry of `versions` is a `VersionListEntry`, kept small: `ListedVersion`'s fields, with `summary`, the first line of the message, in place of `message`, and a `bump` that counts its reasons in `reasons` in place of listing them; `version.diff` gives each change. That on the MCP surface a page past the result bound is cut to its first part that fits, with the warning `version.list_paged` and a `version.list` next action at `next_cursor`, is a tool rule. `ListedVersion` itself, which `serve/versions` spreads, is unchanged. Migration note: a reader of the payload takes `summary` for `message` and the count for the reasons, and follows `next_cursor` until it is absent; a 0.2.0 call stays valid.
        """,
    },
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
  description: "Lists the saved versions of the open project, oldest first: each version's name, tag and commit, the version it follows, the first line of its message, who asked for it, when it was saved and the bump its save chose, with how many reasons it had (version.diff gives each change). Also names the version the next save follows. Reads a long list in pages: limit counts versions, and cursor is the version of the last entry of the page before. Every reply gives total, the versions of the whole list, and next_cursor, the version of its last entry, absent at the end. A list past the result bound returns the most versions that fit, with the warning version.list_paged: call version.list again with cursor set to next_cursor until it is absent, and join the versions. A project with more than 10,000 saved versions lists its newest 10,000, with the warning version.list_capped naming how many it left out. A tag that names this project and isn't what a save writes is left out, with a warning naming it. Reads the tags and manifests only, takes no lock, and writes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

// A count of versions of a page, at least one and at most 10,000, the most versions a listing holds.
@extension("x-inline", true)
@minValue(1)
@maxValue(10000)
scalar version_list_limit extends integer;

// A count of versions of the whole listing, at most 10,000.
@extension("x-inline", true)
@minValue(0)
@maxValue(10000)
scalar version_list_count extends integer;

/** Provisional: the arguments of version.list, the optional cursor and limit of a page (beads bhn-gp6tx.12, bhn-bpgpx). The root carries the versionListTool descriptor, and the payload is VersionListPayload */
@summary("benchhand version.list arguments, provisional")
@id("${ID_PREFIX}version/list.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", versionListTool)
@extension("x-tool-payload", VersionListPayload)
model VersionListInput {
  /** The version of the last entry of the page before, a next_cursor it gave: the page starts at the first version after it in semver order. The first page when left out */
  cursor?: Store.Manifest.ManifestSemver;

  /** The most versions the page holds; the rest of the listing when left out. On the MCP surface a page holds no more than fits the result bound */
  limit?: version_list_limit;
}

/** What version.list returns: a page of the project's saved versions in semver order, of at most its newest 10,000, the total of the listing, the next page's cursor, and previous, the mainline version the next save follows, or null before the first */
model VersionListPayload {
  @maxItems(10000)
  versions: VersionListEntry[];

  /** How many versions the whole listing holds, on every page: the page's versions are some of them */
  total: version_list_count;

  /** The version of the page's last entry, the cursor of the next page; absent when the page ends the listing */
  next_cursor?: Store.Manifest.ManifestSemver;

  previous: Store.Manifest.ManifestSemver | null;
}

/** One saved version as version.list lists it, kept small: a ListedVersion with summary, the first line of its message, in place of the message, and a bump that counts its reasons (bead bhn-bpgpx) */
model VersionListEntry {
  version: Store.Manifest.ManifestSemver;
  tag: Store.PendingSave.TagName;
  tag_object: Store.Intent.ObjectId;
  version_commit: Store.Intent.ObjectId;
  previous: Store.Manifest.ManifestSemver | null;

  /** The first line of the message, at most 200 characters */
  @minLength(1)
  @maxLength(200)
  @extension("not", #{ pattern: "[\\n\\r]" })
  summary: string;

  author: Store.Manifest.ManifestAuthor;
  created_at: Jobs.Job.UtcTimestamp;
  bump?: ListedBump;
}

/** The bump a save chose, with how many reasons its manifest lists; version.diff gives each */
model ListedBump {
  suggested: Store.Manifest.ManifestBumpLevel;
  chosen: Store.Manifest.ManifestBumpLevel;

  @minValue(0)
  reasons: int32;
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
@@example(VersionListInput, #{ cursor: "0.1.0", limit: 20 });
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
        summary: "The first lamp",
        author: "agent",
        created_at: "2026-12-23T10:00:00Z",
      },
      #{
        version: "0.1.1",
        tag: "v0.1.1",
        tag_object: "3333333333333333333333333333333333333333",
        version_commit: "4444444444444444444444444444444444444444",
        previous: "0.1.0",
        summary: "Raise the knuckle radius to 9.5 mm",
        author: "agent",
        created_at: "2026-12-23T10:05:00Z",
        bump: #{ suggested: "patch", chosen: "patch", reasons: 1 },
      }
    ],
    total: 2,
    previous: "0.1.1",
  }
);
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
        summary: "The first lamp",
        author: "agent",
        created_at: "2026-12-23T10:00:00Z",
      }
    ],
    total: 2,
    next_cursor: "0.1.0",
    previous: "0.1.1",
  }
);
