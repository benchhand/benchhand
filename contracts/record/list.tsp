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
@baseUri("${ID_PREFIX}record/list/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `record/list.schema.json` 0.3.0 lists in pages (bead `bhn-1xgs0`). `RecordListInput` takes the optional `cursor`, the path of the last file of the page before, and `limit`, the most files of the page, 1 to 2,000; with neither, the call lists from the first file to the last, as before. `RecordListPayload` gains the required `total`, the number of files of the inventory, counted before the page's files are reported, and the optional `next_cursor`, the exclusive scan boundary, the path of the last entry the page scanned, absent when the page ends the listing. It may name a file the page left out, which a warning names. `files` is the page, and `complete` keeps its meaning, that `files` holds every file a save would capture, so it is true only for a page that is the whole listing: no `cursor`, no `next_cursor` and no file left out of it, of a complete inventory. A page of a longer listing never says `complete: true`. The new required `inventory_complete` carries what `complete` said at 0.2.0 for the inventory itself, on every page: true only when no file or folder was left out, no bound was reached and no write is unfinished. The next page starts at the first file whose path is after the cursor in path order, so a file added or removed between pages moves no other file into a gap or a repeat, and a cursor need not name a file that is still listed. That on the MCP surface a page past the result bound is cut to its first part that fits, with the warning `record.list_paged` and a `record.list` next action at `next_cursor`, is a tool rule. Before, a listing past the result bound, about 300 files, could only be cut to unreadable stand-ins. A 0.2.0 payload lacks the required `total`, so at 0.x the minor version goes up. Migration note: a reader of the payload takes the new keys, follows `next_cursor` until it is absent, and reads `inventory_complete` for the health of the listing; a 0.2.0 call stays valid.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/list.schema.json` 0.2.0 adds the required `complete` to `RecordListPayload` (bead `bhn-gwdn1`, review r1 of PR #1575): true only when `files` holds every file a `version.save` of the project would capture now, and false when a source file or folder is left out, named by a warning (`record.path_refused`, `record.too_large` or `record.unreadable`), when a bound of the call is reached (`record.list_capped`), or when an interrupted write leaves the folder mid-plan. The files are those a save captures, by the save's own walk and rules: the source rules of the live `benchhand.toml`, of `<W>/head`'s and of the commit `HEAD` names, with the repository's ignore rules applied to glob matches, a named path kept whatever they say, each sketch a round names, and no nested repository. A 0.1.0 payload lacks the required `complete`, so at 0.x the minor version goes up. Migration note: a reader of the payload takes the new key, and treats `files` as partial while it is false; a call is unchanged.
        """,
    },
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

// A count of files of a page, at least one and at most 2,000, the most files a listing holds.
@extension("x-inline", true)
@minValue(1)
@maxValue(2000)
scalar list_limit extends integer;

// A count of files of the whole listing, at most 2,000.
@extension("x-inline", true)
@minValue(0)
@maxValue(2000)
scalar list_count extends integer;

const recordListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.list",
  title: "List the record files",
  description: "Lists every file of the open project's record, in path order, each with its path relative to the project folder and the sha256 of its bytes, which record.edit takes as start. The record is the project's source files, such as benchhand.toml, requirements.toml, assembly files, parts/LMP-0001/part.toml, decisions and explorations, the files a save keeps; it leaves out .git/, .benchhand/, exports/ and editor or system junk. A binary asset is listed with its digest, though record.read gives text only. The files are the ones version.save would capture now, by the save's own rules: those of the live benchhand.toml, of the last draft and of the commit HEAD names, with git's ignore rules applied to the files only a glob makes source. A link, a file that isn't a regular file, a file past its size limit (4 MiB for a project file, 100 MiB for other source), and a file or folder the system won't read is left out, with a warning that names it. A project with more than 2,000 such files lists the first 2,000 in path order, with the warning record.list_capped, and paging reaches no file past them. inventory_complete is true only when no file was left out, no bound was reached and no write is unfinished in the worktree: a named save, a record.edit or a write plan that a kill left, or that still runs, may hold a file aside, and the warning record.write_pending or write.interrupted names it, which the next open finishes. complete is true only when files holds every file of the record: the reply is the whole listing, with no cursor and no next_cursor, and inventory_complete is true. While complete is false, files is partial, and a page of a longer listing is never complete; read on while next_cursor is present. Reads a long listing in pages: limit counts files, and cursor is the path of the last file of the page before. Every reply gives total, the number of files of the inventory, and next_cursor, the exclusive scan boundary, absent at the end. A listing past the result bound returns the most files that fit, with the warning record.list_paged: call record.list again with cursor set to next_cursor until it is absent, and join the files. The order is path order on every page. Call it first, then read each relevant file with record.read, benchhand.toml first. Changes nothing and takes no lock.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of record.list, the optional cursor and limit of a page (beads bhn-gwdn1, bhn-1xgs0). The root carries the recordListTool descriptor, and the payload is RecordListPayload */
@summary("benchhand record.list arguments, provisional")
@id("${ID_PREFIX}record/list.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", recordListTool)
@extension("x-tool-payload", RecordListPayload)
model RecordListInput {
  /** The path of the last file of the page before, a next_cursor it gave: the page starts at the first file after it in path order. The first page when left out */
  cursor?: list_path;

  /** The most files the page holds; the rest of the listing when left out. On the MCP surface a page holds no more than fits the result bound */
  limit?: list_limit;
}

/** What record.list returns: a page of the files of the project's record in path order, at most 2,000, each with the sha256 of its bytes, the total of the listing, the next page's cursor and whether the listing holds every file */
model RecordListPayload {
  @maxItems(2000)
  files: RecordListedFile[];

  /** How many files the inventory holds, on every page: the page's files are some of them. It counts a file the page left out at the stamp, and holds at most 2,000, so a file past that bound can't be reached by paging */
  total: list_count;

  /** The exclusive scan boundary, the path of the last entry the page scanned and the cursor of the next page; absent when the page ends the listing. It may be a file the page left out, which a warning names */
  next_cursor?: list_path;

  /** True only when files holds every file a version.save would capture now: the reply is the whole listing, no page of a longer one, with no cursor, no next_cursor and no file left out, and inventory_complete is true */
  complete: boolean;

  /** True only when the inventory, whole, holds every file a version.save would capture now, on every page: false when a warning names a file or folder left out, a bound of the call was reached, or an interrupted write leaves the folder mid-plan */
  inventory_complete: boolean;
}

/** One file of the record: its path relative to the project folder and the sha256 of its bytes, the start a record.edit of it names */
model RecordListedFile {
  /** The project-relative path, which record.read takes */
  path: list_path;

  /** The sha256 of the file's bytes */
  sha256: Records.Common.sha256;
}

@@example(RecordListInput, #{});
@@example(RecordListInput, #{ cursor: "parts/LMP-0001/part.toml", limit: 200 });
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
    total: 3,
    complete: true,
    inventory_complete: true,
  }
);
@@example(
  RecordListPayload,
  #{
    files: #[
      #{
        path: "benchhand.toml",
        sha256: "5c94ebc299e93fb48808a0f875f9d33610e28e8e4adf1a6a5000a11a9bf6fae9",
      }
    ],
    total: 3,
    next_cursor: "benchhand.toml",
    complete: false,
    inventory_complete: true,
  }
);
@@example(
  RecordListPayload,
  #{
    files: #[
      #{
        path: "benchhand.toml",
        sha256: "5c94ebc299e93fb48808a0f875f9d33610e28e8e4adf1a6a5000a11a9bf6fae9",
      }
    ],
    total: 1,
    complete: false,
    inventory_complete: false,
  }
);
