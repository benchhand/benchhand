// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The record.edit tool (design-v8.7 §5, One-path writes; bead bhn-gp6tx.17, M2.11a). It replaces the text of one
// project file that exists, from the bytes the caller read, after the new text is checked against the file's
// contract. The agent's own editor creates a new file [C-29].

import "@typespec/json-schema";
import "./common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}record/edit/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.1",
      note: """
        `record/edit.schema.json` 0.3.1 changes no shape (bead `bhn-j971k`). The descriptor of `record.edit` and the docs of `start` and `text` said to use the digest returned with the text the edit starts from. Since `record.read` pages a large file and gives the whole file's `sha256` on every page, that would let an agent send an edited first page as the full replacement and remove the pages it never read. They now say to read and join every page before building `text`, which replaces the whole file. Migration note: none.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `record/edit.schema.json` 0.3.0 documents two refusals in the description of the `record.edit` tool (bead `bhn-9us1z`): an edit of `benchhand.toml` that changes `[git] tag_prefix` is refused with `git.tag_prefix_invalid` for a prefix that makes a tag name git refuses, and with `git.tag_prefix_conflict` for a prefix that shares a version prefix with a tag that is no version of this project, as a save refuses it, so the caller sees both before it edits. The input and the payload are unchanged. Migration note: none; an edit that sets such a prefix was accepted and its project's next save was refused.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/edit.schema.json` 0.2.0 lowers the bound of `text` from 4,194,304 to 150,000 characters (bead `bhn-04j49`; the limits re-measure of bead `bhn-3muc.1`, section 1.5). At the defaults the chain refuses a call over 1,048,576 bytes (`chain.max_arguments_bytes`, `chain.validation.arguments_too_large`) and the server refuses a request over 2,097,152 bytes (`server.max_request_bytes`), so a text between about 1 MiB and 4 MiB passed the schema and was refused before the tool ran. The bound is the one that holds for every schema-valid call: sent as UTF-8 JSON that escapes only what JSON requires, a character takes at most 6 bytes (a control character's `\\u` escape), so the longest `text` and the longest `path`, with the call's keys, fit the default argument bound. A caller that escapes non-ASCII characters as `\\u` pairs can still pass the schema and be refused by the chain, which names its bound. The tool's own rule, at most 4 MiB as UTF-8, stands. Migration note: a caller that sent a text of more than 150,000 characters now fails the schema; it edits a larger file with its own editor.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `record/edit.schema.json` (version `0.1.0`) is provisional and new. Its root, `RecordEditInput`, is the arguments of `record.edit` (design-v8.7 §5, One-path writes; bead `bhn-gp6tx.17`): a required `path`, a project-relative path of at most 4,096 characters that takes what `record/read`'s does, inline, `start`, the sha256 that `record.read` returned, and `text`, the file's new text in full, of at most 4,194,304 characters. The root carries the write tool `recordEditTool`: `sync`, stage-gate class `none`, phase 3, `v8_layout`, no flag, and annotations that are neither read-only nor destructive, and idempotent. Its `$defs` hold the payload, `RecordEditPayload`: the `path` the call named and the `sha256` of the bytes the file holds now. That the path names a project file with a contract other than a decision, that the file exists and holds the bytes `start` names, that the text is at most 4 MiB as UTF-8, and that the new text meets the file's contract, with the rest of the assembly for an assembly file and with the files its `[build.inputs]` name for `benchhand.toml`, are tool rules: a call that breaks one is the envelope's error, and nothing is written. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Records.Edit;

// A project-relative path of a file in the project folder, as record/read's record_path takes it: one or more
// segments, each neither . nor .. and holding no \ or NUL, with no leading /. Inline, so each tool's input names
// its path as a string. A path of more than 4,096 characters names no file a project holds.
@extension("x-inline", true)
@maxLength(4096)
@pattern("^([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+)(/([^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.[^/\\\\\\u0000.][^/\\\\\\u0000]*|\\.\\.[^/\\\\\\u0000]+))*$")
scalar edit_path extends string;

const recordEditTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.edit",
  title: "Edit a record file",
  description: "Replaces the text of one project file that exists, named by its path relative to the project folder, such as benchhand.toml, requirements.toml or parts/LMP-0001/part.toml. start is the sha256 of the whole file that record.read returned, and text replaces the whole file: read every page of the file first (a file past the result bound comes in pages, each with the same sha256), join them into the whole text, and build text from that. Never build text from one page: the bytes of the pages you didn't read are removed from the file. The new text is checked against the file's contract first, with the rest of the assembly for an assembly file and with the files its [build.inputs] name for benchhand.toml, and an edit that leaves the file invalid, or a value no saved version can hold, is refused with the findings and writes nothing. Takes the project lock, refuses while a restore or another multi-file write is interrupted, and writes through the one-path write: when the file no longer holds the bytes start names, as after an editor's save, the call gives write.conflict and those bytes stay where they are; the bytes the edit replaces are kept under .benchhand/recovered/. A retry whose text is already there succeeds. It edits only a file that exists: create a new file with your own editor. A decision goes through record.write_decision, and a file with no contract, such as spec.md or a part's model.py, through your own editor. An edit of benchhand.toml can't change its [project] id. An edit that changes [git] tag_prefix is refused, with benchhand.toml left as it is, for a prefix that makes a tag name git refuses (git.tag_prefix_invalid, such as one that starts with a dot or holds ..) and for a prefix that shares a version prefix with a tag that is no version of this project (git.tag_prefix_conflict, such as v2 while another project holds v20.1.0), as a save would refuse it.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of record.edit (design-v8.7 §5, One-path writes; bead bhn-gp6tx.17). The root carries the recordEditTool descriptor, and the payload is RecordEditPayload. That the path names a project file with a contract, other than a decision, and that the file exists and holds the bytes start names, are tool rules: a call that breaks one is an error, and nothing is written */
@summary("benchhand record.edit arguments, provisional")
@id("${ID_PREFIX}record/edit.schema.json")
@extension("x-version", "0.3.1")
@extension("x-status", "provisional")
@extension("x-tool", recordEditTool)
@extension("x-tool-payload", RecordEditPayload)
model RecordEditInput {
  /** The file to edit, such as parts/LMP-0001/part.toml */
  path: edit_path;

  /** The sha256 of the whole file's bytes the edit starts from, as record.read returned it on every page: read and join all the pages before you build text */
  start: Records.Common.sha256;

  /** The file's new text, in full, built from every page of the file and never from one page: at most 150,000 characters, so that any call with it fits the chain's default argument bound of 1 MiB (chain.max_arguments_bytes), which bounds the whole call in bytes, when sent as UTF-8 JSON that escapes only what JSON requires, at most 6 bytes a character; the tool's own rule, at most 4 MiB as UTF-8, a project file's bound, stands */
  @maxLength(150000)
  text: string;
}

/** What record.edit returns: the path the call named and the sha256 of the bytes it holds now, which the next edit starts from */
model RecordEditPayload {
  /** The path the call named */
  path: edit_path;

  /** The sha256 of the file's bytes, the new text as UTF-8 */
  sha256: Records.Common.sha256;
}

@@example(
  RecordEditInput,
  #{
    path: "requirements.toml",
    start: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    text: "[REQ-001]\ntext = \"The lamp stands on a desk.\"\npriority = \"must\"\n",
  }
);
@@example(
  RecordEditPayload,
  #{
    path: "requirements.toml",
    sha256: "4907998f7c521722161c954a1602b8f7491dc0045ff866a025a319e520733257",
  }
);
