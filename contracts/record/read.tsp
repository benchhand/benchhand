// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The record.read tool (bead bhn-1co8s), the baseline tool of spec 014's record resources (FR-033, FR-052;
// ADR-0018, readable content). It returns one file of the project folder by its project-relative path, on the v8
// layout of design-v8.7 §1 (bead bhn-yxm1r.7).

import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/read/")
namespace Records.Read;

const recordReadTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.read",
  title: "Read a record file",
  description: "Returns the text of one file of the open project, named by its path relative to the project folder, such as benchhand.toml or parts/LMP-0001/part.toml. Gives an error, and no text, for a path that a link leads out of the project folder, for a path into .git/ or into .benchhand/ other than .benchhand/version/, and for a file that is missing, isn't a regular file, isn't UTF-8 text or is past the size bound. Returns the text as written and doesn't check it against its contract. Changes nothing. It reads only a file that exists: create a new file with your own editor.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

// A project-relative path of a file in the project folder: one or more segments, each neither . nor .. and holding
// no \ or NUL, with no leading /.
@extension("x-inline", true)
@pattern("^([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+)(/([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+))*$")
scalar record_path extends string;

/** Provisional: the arguments of record.read (bead bhn-1co8s; spec 014, FR-033; bead bhn-yxm1r.7). The root carries the recordReadTool descriptor, and the payload is RecordReadPayload. That the path, with links followed, stays inside the project folder and out of .git/ and of .benchhand/ other than .benchhand/version/ is a tool rule: a path that breaks it is an error with record.path_outside, and is never read */
@summary("benchhand record.read arguments, provisional")
@id("https://benchhand.dev/contracts/record/read.schema.json")
@extension("x-version", "0.4.0")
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

  /** The sha256 of the file's bytes, in lowercase hex */
  @pattern("^[0-9a-f]{64}$")
  sha256: string;

  /** For a decision: the sha256 of the RFC 8785 bytes of its entity without status and approval */
  @pattern("^[0-9a-f]{64}$")
  decision_sha256?: string;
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
