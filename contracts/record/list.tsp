// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The record.list tool (bead bhn-gwdn1, from bhn-ph5oq F7). record.read takes one path, so a host that has only
// MCP tools had no way to learn which files the record holds. record.list names each file of the open project's
// record with the sha256 of its bytes, the same start a record.edit takes.

import "@typespec/json-schema";
import "./common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/list/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `record/list.schema.json` (version `0.1.0`) is provisional and new. Its root, `RecordListInput`, is the arguments of `record.list` (bead `bhn-gwdn1`, from `bhn-ph5oq` F7), only an empty object. The root carries the read tool `recordListTool`: `sync`, stage-gate class `none`, phase 3, `v8_layout`, no flag, and read-only annotations. Its `$defs` hold the payload, `RecordListPayload`: `files`, at most 2,000, each a `RecordListedFile` with its project-relative `path`, which takes what `record/read`'s does, and the `sha256` of its bytes, which `record.edit` takes as `start`, in path order. That a file of any kind is listed with the digest of its bytes, text or not, that a file that can't be digested, such as a link, a file that isn't a regular file, one past 100 MiB or one the system won't read, is named by a warning and left out, and that a project with more files than the payload holds lists the first 2,000 with `record.list_capped`, are tool rules. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Records.List;

// A project-relative path of a file in the project folder, as record/read's record_path takes it: one or more
// segments, each neither . nor .. and holding no \ or NUL, with no leading /. Inline, so the payload names a path as
// a string. A path of more than 4,096 characters names no file a project holds.
@extension("x-inline", true)
@maxLength(4096)
@pattern("^([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+)(/([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+))*$")
scalar list_path extends string;

const recordListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.list",
  title: "List the record files",
  description: "Lists every file of the open project's record, in path order, each with its path relative to the project folder and the sha256 of its bytes, which record.edit takes as start. The record is the project's source files, such as benchhand.toml, requirements.toml, assembly files, parts/LMP-0001/part.toml, decisions and explorations, the files a save keeps; it leaves out .git/, .benchhand/, exports/ and editor or system junk. A binary asset is listed with its digest, though record.read gives text only. A link, a file that isn't a regular file, a file past 100 MiB, or a file the system won't read is left out, with a warning that names it. A project with more than 2,000 such files lists the first 2,000 in path order, with the warning record.list_capped naming how many it left out. Call it first, then read each relevant file with record.read, benchhand.toml first. Changes nothing and takes no lock.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of record.list, only an empty object (bead bhn-gwdn1). The root carries the recordListTool descriptor, and the payload is RecordListPayload */
@summary("benchhand record.list arguments, provisional")
@id("https://benchhand.dev/contracts/record/list.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", recordListTool)
@extension("x-tool-payload", RecordListPayload)
model RecordListInput {}

/** What record.list returns: the files of the project's record in path order, at most 2,000, each with the sha256 of its bytes */
model RecordListPayload {
  @maxItems(2000)
  files: RecordListedFile[];
}

/** One file of the record: its path relative to the project folder and the sha256 of its bytes, the start a record.edit of it names */
model RecordListedFile {
  /** The project-relative path, which record.read takes */
  path: list_path;

  /** The sha256 of the file's bytes */
  sha256: Records.Common.sha256;
}

@@example(RecordListInput, #{});
@@example(
  RecordListPayload,
  #{
    files: #[
      #{
        path: "benchhand.toml",
        sha256: "5c94ebc299e93fb48808a0f875f9d33610e28e8e4adf1a6a5000a11a9bf6fae9",
      },
      #{
        path: "parts/LMP-0001/part.toml",
        sha256: "4907998f7c521722161c954a1602b8f7491dc0045ff866a025a319e520733257",
      },
      #{
        path: "requirements.toml",
        sha256: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      }
    ],
  }
);
