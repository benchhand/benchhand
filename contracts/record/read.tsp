// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The record.read tool (bead bhn-1co8s), the baseline tool of spec 014's record resources (FR-033, FR-052;
// ADR-0018, readable content). It returns one file of the project folder by its project-relative path, on the v8
// layout of design-v8.7 §1 (bead bhn-yxm1r.7).

import "@typespec/json-schema";
import "./common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/read/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.1",
      note: """
        `record/read.schema.json` 0.5.1 is a description change (bead `bhn-gwdn1`): the tool's description names `record.list`, which lists the files of the record with their sha256, as the first call of a host that has no tool of its own to list the project folder. No instance changes. Migration note: none.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `record/read.schema.json` 0.5.0 adds the optional `decision_sha256` to the payload, given for a file under `decisions/` that reads as a decision: the digest of its content that `record.approve_decision` binds (design-v8.7 §5 Decisions; bead `bhn-gp6tx.13`). The new property is optional, so every 0.4.0 payload stays valid, and at 0.x the minor version goes up. Migration note: a reader that compared the whole payload sees the new field.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `record/read.schema.json` 0.4.0 adds `sha256` to `RecordReadPayload`: the sha256 of the file's bytes, the text as UTF-8, which `record.edit` takes as the `start` of an edit (design-v8.7 §5, One-path writes; bead `bhn-gp6tx.17`). A 0.3.0 payload lacks the required `sha256`, so at 0.x the minor version goes up. Migration note: a reader of the payload takes the new key; a call is unchanged.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `record/read.schema.json` 0.3.0 moves `record.read` to the v8 project folder (design-v8.7 §1; bead `bhn-yxm1r.7`). The path is any project-relative path: one or more segments, none of them `.` or `..`, with no `\\`, no NUL and no leading `/`, and with any first segment, `design` included. The tool rule follows: a path that a link leads out of the project folder, or a path into `.git/` or into `.benchhand/` other than `.benchhand/version/`, named or resolved, is the envelope's error with `record.path_outside`. The examples name `benchhand.toml` and `parts/LMP-0001/part.toml`. The pattern accepts every path 0.2.0 accepted, so the minor version goes up. Migration note: none, because a 0.2.0 call and payload stay valid.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/read.schema.json` (version `0.2.0`) is provisional. Its root, `RecordReadInput`, is the arguments of `record.read`, the baseline tool of spec 014's record resources (FR-033 and FR-052; ADR-0018; bead `bhn-1co8s`): a required `path` and no other key. The path is project-relative and lies lexically under `design/`: one or more segments after it, none of them `.` or `..`, with no `\\` and no NUL. The root carries the read tool `recordReadTool`: `sync`, stage-gate class `none`, phase 3, no flag, and read-only annotations. Its `$defs` hold the payload, `RecordReadPayload`, which requires `path`, the path the call named, and `text`, the file's text as written, and refuses any other key. That the path, with links followed, stays inside `design/` is a tool rule: a `design/` that is itself a link, or a path a link leads out of, is the envelope's error with `record.path_outside`, never a payload. On the MCP surface a `text` past the result bound can't be shown, because `result.retrieve` can't split one string. Migration note: none, because no message of this shape existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/read.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.Read;

const recordReadTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.read",
  title: "Read a record file",
  description: "Returns the text of one file of the open project, named by its path relative to the project folder, such as benchhand.toml or parts/LMP-0001/part.toml. Call record.list first to learn which files the record holds, or list the project folder with your own tools, and read benchhand.toml first. Gives an error, and no text, for a path that a link leads out of the project folder, for a path into .git/ or into .benchhand/ other than .benchhand/version/, and for a file that is missing, isn't a regular file, isn't UTF-8 text or is past the size bound. Returns the text as written, with the sha256 of its bytes, which record.edit takes as start, and doesn't check it against its contract. Changes nothing. It reads only a file that exists: create a new file with your own editor.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

// A project-relative path of a file in the project folder: one or more segments, each neither . nor .. and holding
// no \ or NUL, with no leading /.
@extension("x-inline", true)
@pattern("^([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+)(/([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+))*$")
scalar record_path extends string;

/** Provisional: the arguments of record.read (bead bhn-1co8s; spec 014, FR-033; bead bhn-yxm1r.7). The root carries the recordReadTool descriptor, and the payload is RecordReadPayload. That the path, with links followed, stays inside the project folder and out of .git/ and of .benchhand/ other than .benchhand/version/ is a tool rule: a path that breaks it is an error with record.path_outside, and is never read */
@summary("benchhand record.read arguments, provisional")
@id("https://benchhand.dev/contracts/record/read.schema.json")
@extension("x-version", "0.5.1")
@extension("x-status", "provisional")
@extension("x-tool", recordReadTool)
@extension("x-tool-payload", RecordReadPayload)
model RecordReadInput {
  /** The file to read, such as parts/LMP-0001/part.toml */
  path: record_path;
}

/** What record.read returns: the file's path as the call named it, its text as written and the sha256 of its bytes, the start a write of the file names. A decision file under decisions/ that reads as a decision also gives decision_sha256, the digest of its content that record.approve_decision binds (design-v8.7 §5 Decisions; bead bhn-gp6tx.13) */
model RecordReadPayload {
  /** The path the call named */
  path: record_path;

  /** The file's text, decoded as UTF-8, with its line endings as written. On the MCP surface a text past the result bound (20,000 bytes by default, spec 008 FR-037) can't be shown: result.retrieve can't split one string, so such a file reads only on the command line for now */
  text: string;

  /** The sha256 of the file's bytes, the text as UTF-8: an edit with record.edit starts from it */
  sha256: Records.Common.sha256;

  /** For a decision: the sha256 of the RFC 8785 bytes of its entity without status and approval */
  decision_sha256?: Records.Common.sha256;
}

@@example(RecordReadInput, #{ path: "benchhand.toml" });
@@example(RecordReadInput, #{ path: "parts/LMP-0001/part.toml" });
@@example(
  RecordReadPayload,
  #{
    path: "benchhand.toml",
    text: "[project]\ntitle = \"Lamp arm\"\nunits = \"mm\"\n",
    sha256: "5c94ebc299e93fb48808a0f875f9d33610e28e8e4adf1a6a5000a11a9bf6fae9",
  }
);
