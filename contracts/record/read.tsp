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
@baseUri("${ID_PREFIX}record/read/")
@extension(
  "x-history",
  #[
    #{
      version: "0.6.0",
      note: """
        `record/read.schema.json` 0.6.0 reads a file in pages (bead `bhn-j971k`). `RecordReadInput` takes the optional `offset` and `length`, counted in bytes of the file's UTF-8 text, each at most 4 MiB, the size bound of a project file; with neither, the call reads the whole file, as before. `RecordReadPayload` gains the required `total_size`, the file's size in bytes, `offset` and `length`, the range of bytes that `text` holds, and the optional `next_offset`, where the next page starts, absent at the end of the file. `sha256` stays the digest of the whole file's bytes on every page, so a caller that sees it change between pages knows the file changed and reads it again from the start. That a page never splits a character and never holds more than `length` bytes, that an offset inside a character or past the end, or a `length` too short for the character at `offset`, is an error with `record.read_range`, and that on the MCP surface a page past the result bound is cut to its first part that fits, with the warning `record.read_paged` and a `record.read` next action at `next_offset`, are tool rules. Before, a text past the result bound couldn't be read on the MCP surface at all, because `result.retrieve` doesn't split one string. A 0.5.1 payload lacks the required `total_size`, `offset` and `length`, so at 0.x the minor version goes up. Migration note: a reader of the payload takes the new keys and follows `next_offset` until it is absent; a 0.5.1 call stays valid.
        """,
    },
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
  description: "Returns the text of one file of the open project, named by its path relative to the project folder, such as benchhand.toml or parts/LMP-0001/part.toml. Call record.list first to learn which files the record holds, or list the project folder with your own tools, and read benchhand.toml first. Gives an error, and no text, for a path that a link leads out of the project folder, for a path into .git/ or into .benchhand/ other than .benchhand/version/, and for a file that is missing, isn't a regular file, isn't UTF-8 text or is past the size bound. Returns the text as written, with the sha256 of the whole file's bytes, which record.edit takes as start, and doesn't check it against its contract. Reads a large file in pages: offset and length count bytes of the UTF-8 text, and a page never splits a character, so it may hold a few bytes less than length but never more: a length too short for the character at offset is an error with record.read_range, which names the length that holds it. Every reply gives total_size, the range it holds as offset and length, and next_offset, where the next page starts, absent at the end. A read whose text is past the result bound returns its first page with the warning record.read_paged: call record.read again with offset set to next_offset until next_offset is absent, and join the texts. Each page gives the whole file's sha256: when it differs between pages, the file changed meanwhile, so read it again from offset 0. A page is not the whole file: to edit with record.edit, join every page into the whole text first. Changes nothing. It reads only a file that exists: create a new file with your own editor.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

// The size bound of a project file, 4 MiB: the one limit that every byte count below takes its maximum from. The
// reader's own cap (benchhand_core.project.read.TOML_CAP_BYTES) is taken from the generated maximum of total_size, so
// no copy of it can drift from the wire.
const projectFileBytes = 4194304;

// A position in a file, in bytes: at most the size bound of a project file.
@extension("x-inline", true)
@minValue(0)
@maxValue(projectFileBytes)
scalar read_offset extends integer;

// A count of bytes of a page, at least one and at most the size bound of a project file.
@extension("x-inline", true)
@minValue(1)
@maxValue(projectFileBytes)
scalar read_length extends integer;

// A project-relative path of a file in the project folder: one or more segments, each neither . nor .. and holding
// no \ or NUL, with no leading /.
@extension("x-inline", true)
@pattern("^([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+)(/([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+))*$")
scalar record_path extends string;

/** Provisional: the arguments of record.read (bead bhn-1co8s; spec 014, FR-033; bead bhn-yxm1r.7). The root carries the recordReadTool descriptor, and the payload is RecordReadPayload. That the path, with links followed, stays inside the project folder and out of .git/ and of .benchhand/ other than .benchhand/version/ is a tool rule: a path that breaks it is an error with record.path_outside, and is never read */
@summary("benchhand record.read arguments, provisional")
@id("${ID_PREFIX}record/read.schema.json")
@extension("x-version", "0.6.0")
@extension("x-status", "provisional")
@extension("x-tool", recordReadTool)
@extension("x-tool-payload", RecordReadPayload)
model RecordReadInput {
  /** The file to read, such as parts/LMP-0001/part.toml */
  path: record_path;

  /** Where the page starts, in bytes of the file's UTF-8 text from its start; 0 when left out. It must start a character: pass a next_offset a page gave */
  offset?: read_offset;

  /** The most bytes the page holds; the whole rest of the file when left out. A page ends before a character it would split, so it may hold fewer, never more: a length under the bytes of the character at offset is record.read_range, which names the length that holds it. On the MCP surface it holds no more than fits the result bound */
  length?: read_length;
}

/** What record.read returns: the file's path as the call named it, the text of the page read as written, the range of bytes it holds with the file's total size and the next page's offset, and the sha256 of the whole file's bytes, the start a write of the file names. A decision file under decisions/ that reads as a decision also gives decision_sha256, the digest of its content that record.approve_decision binds (design-v8.7 §5 Decisions; bead bhn-gp6tx.13) */
model RecordReadPayload {
  /** The path the call named */
  path: record_path;

  /** The page's text, the bytes from offset to offset + length decoded as UTF-8, with its line endings as written: the whole file when the call named no range and it fits the result bound (20,000 bytes by default, spec 008 FR-037) */
  text: string;

  /** The sha256 of the whole file's bytes, the same on every page: an edit with record.edit starts from it, with the whole file's text joined from every page, never one page's; a change between pages means the file changed */
  sha256: Records.Common.sha256;

  /** The size of the whole file in bytes */
  total_size: read_offset;

  /** Where the page starts in the file, in bytes */
  offset: read_offset;

  /** How many bytes of the file the page holds: the length of text as UTF-8 */
  length: read_offset;

  /** Where the next page starts, offset + length; absent when the page ends the file */
  next_offset?: read_offset;

  /** For a decision: the sha256 of the RFC 8785 bytes of its entity without status and approval */
  decision_sha256?: Records.Common.sha256;
}

@@example(RecordReadInput, #{ path: "benchhand.toml" });
@@example(RecordReadInput, #{ path: "parts/LMP-0001/part.toml" });
@@example(
  RecordReadInput,
  #{ path: "parts/LMP-0001/part.toml", offset: 17000, length: 16000 }
);
@@example(
  RecordReadPayload,
  #{
    path: "benchhand.toml",
    text: "[project]\ntitle = \"Lamp arm\"\nunits = \"mm\"\n",
    sha256: "5c94ebc299e93fb48808a0f875f9d33610e28e8e4adf1a6a5000a11a9bf6fae9",
    total_size: 42,
    offset: 0,
    length: 42,
  }
);
@@example(
  RecordReadPayload,
  #{
    path: "parts/LMP-0001/part.toml",
    text: "pn = \"LMP-0001\"\ntitle = \"Arm\"\n",
    sha256: "9f2b6a6c0e8d4e1b7a3c5d9e2f4a6b8c0d1e3f5a7b9c1d3e5f7a9b1c3d5e7f90",
    total_size: 61440,
    offset: 0,
    length: 30,
    next_offset: 30,
  }
);
