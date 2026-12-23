// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The message of a version's annotated tag object, a JSON document (design-v8.7 §3, Tag object message; bead
// bhn-gp6tx.9). Its op_id makes a retried save idempotent: step 1 of a named save looks for a tag of the project that
// carries the call's op_id. Its project_path records the folder the save ran in, so a save finds each version's
// manifest after the project folder is renamed (bead bhn-gp6tx.18).

import "@typespec/json-schema";
import "./intent.tsp";
import "./location.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/tag-message/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/tag-message.schema.json` moves from 0.1.0 to 0.2.0 and adds the optional `project_path`: the project folder's path in the worktree where the save ran, as the version's manifest records it in `project` (bead `bhn-gp6tx.18`). A save reads each tag's manifest in the folder its message records, so a project folder renamed inside its repository keeps its version line. The object is closed, so a 0.1.0 reader refuses a 0.2.0 message that carries the field. Migration note: a 0.1.0 message has no `project_path`, and its version's manifest is read in the project's folder now, as before.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/tag-message.schema.json` (version `0.1.0`) is provisional and new. Its root, `VersionTagMessage`, is the JSON message of a version's annotated tag object (design-v8.7 §3; bead `bhn-gp6tx.9`): `op_id`, `author`, `bump` with its `suggested` and `chosen` levels, and `project_id`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.TagMessage;

/** Provisional: the JSON message of a version's annotated tag object. op_id is the save call's id, author who asked for the save, bump the suggested and chosen bumps, null on a line's first version, project_id the project the version belongs to, and project_path the project folder's path in the worktree where the save ran, absent in a message a 0.1.0 writer wrote. The object is closed */
@summary("VersionTagMessage")
@id("https://benchhand.dev/contracts/store/tag-message.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model VersionTagMessage {
  op_id: Store.Intent.Ulid;
  author: Store.Manifest.ManifestAuthor;
  bump: TagBump | null;

  /** The project id, the ULID of benchhand.toml [project] id */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  project_id: string;

  /** The project folder's path in the worktree where the save ran, / separated, or . for its root: where the version commit holds the version's manifest */
  project_path?: Store.Location.WorktreeRelativePath | ".";
}

/** The bump the suggester proposed and the one the version's name took */
model TagBump {
  suggested: Store.Manifest.ManifestBumpLevel;
  chosen: Store.Manifest.ManifestBumpLevel;
}

@@example(
  VersionTagMessage,
  #{
    op_id: "01JH0000000000000000000001",
    author: "agent",
    bump: #{ suggested: "minor", chosen: "minor" },
    project_id: "01JH0000000000000000000002",
    project_path: "hw/lamp",
  }
);

@@example(
  VersionTagMessage,
  #{
    op_id: "01JH0000000000000000000001",
    author: "user",
    bump: null,
    project_id: "01JH0000000000000000000002",
    project_path: ".",
  }
);
