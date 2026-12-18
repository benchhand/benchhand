// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The record.read tool (bead bhn-1co8s), the baseline tool of spec 014's record resources (FR-033, FR-052;
// ADR-0018, readable content). It returns one file of the project's design/ record by its path.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/read/")
namespace Records.Read;

const recordReadTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.read",
  title: "Read a record file",
  description: "Returns the text of one file of the project's record, named by its project-relative path under design/, such as design/product.yaml. Refuses a path outside design/. Gives an error, and no text, for a design/ that is itself a link, for a path that a link leads out of design/, and for a file that is missing, isn't a regular file, isn't UTF-8 text or is past the record's size bound. Returns the text as written and doesn't check it against its contract; record.validate does. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

// A project-relative path of a file in the record: design/ and one or more segments, each neither . nor .. and
// holding no \ or NUL.
@extension("x-inline", true)
@pattern("^design(/([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+))+$")
scalar record_path extends string;

/** Provisional: the arguments of record.read (bead bhn-1co8s; spec 014, FR-033). The root carries the recordReadTool descriptor, and the payload is RecordReadPayload. That the path, with links followed, stays inside design/ is a tool rule: a design/ that is itself a link, or a path that a link leads out of design/, is an error with record.path_outside, and is never read */
@summary("benchhand record.read arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/record/read.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", recordReadTool)
@extension("x-tool-payload", RecordReadPayload)
model RecordReadInput {
  /** The file to read, such as design/product.yaml */
  path: record_path;
}

/** What record.read returns: the file's path as the call named it and its text as written */
model RecordReadPayload {
  /** The path the call named */
  path: record_path;

  /** The file's text, decoded as UTF-8, with its line endings as written. On the MCP surface a text past the result bound (20,000 bytes by default, spec 008 FR-037) can't be shown: result.retrieve can't split one string, so such a file reads only on the command line for now */
  text: string;
}

@@example(RecordReadInput, #{ path: "design/product.yaml" });
@@example(RecordReadInput, #{ path: "design/parts/LMP-0001/part.yaml" });
@@example(
  RecordReadPayload,
  #{
    path: "design/product.yaml",
    text: "schema_version: 1\ntitle: Desk lamp\n",
  }
);
