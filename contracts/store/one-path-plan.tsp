// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A one-path write's plan, .benchhand/tmp/write-<ulid>/plan.json (design-v8.7 §5, One-path writes; bead
// bhn-gp6tx.3). The write writes it, with the goal's bytes beside it, before it touches the path, and the next open
// reads it to finish or roll back a write that a kill interrupted.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/one-path-plan/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/one-path-plan.schema.json` (version `0.1.0`) is provisional and new. Its root, `OnePathPlan`, is a one-path write's `plan.json` in `.benchhand/tmp/write-<ulid>/`, beside the goal's bytes (design-v8.7 §5, One-path writes; bead `bhn-gp6tx.3`). It names the path relative to the project folder, the sha256 of the bytes the caller read there or `absent`, the goal's sha256, the call's `op_id` and an id the write allocated, under the format `benchhand.plan/1`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.OnePathPlan;

/** Provisional: a one-path write's plan, plan.json in .benchhand/tmp/write-<ulid>/, beside the goal's bytes in goal. path is the file the write replaces, relative to the project folder. start is the sha256 of the bytes the caller read there, or absent for a file the write creates; goal is the sha256 of the bytes it installs. op_id is the call's id, and allocated an id the write allocated, such as a new decision's number, when it allocated one [C-17]. A reader goes by format first, and refuses any other with store.format_unknown before it reads anything else [C-40]. The object is closed (design-v8.7 §5, One-path writes) */
@summary("OnePathPlan")
@id("https://benchhand.dev/contracts/store/one-path-plan.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model OnePathPlan {
  format: "benchhand.plan/1";
  kind: "single";
  path: ProjectFilePath;
  start: FileSha256 | "absent";
  goal: FileSha256;
  op_id: OpUlid;
  allocated?: string;
}

/** A file's path relative to the project folder, with / separators: not absolute, normalised (no empty, . or .. segment, and no trailing /), and no control character (U+0000 to U+001F, U+007F) */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ProjectFilePath extends string;

/** The sha256 of a file's bytes, in lowercase hex */
@pattern("^[0-9a-f]{64}$")
scalar FileSha256 extends string;

/** A ULID as benchhand makes one: 26 characters of Crockford's base32, the first at most 7 */
@pattern("^[0-7][0-9A-HJKMNP-TV-Z]{25}$")
scalar OpUlid extends string;

@@example(
  OnePathPlan,
  #{
    format: "benchhand.plan/1",
    kind: "single",
    path: "benchhand.toml",
    start: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    goal: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX",
  }
);
@@example(
  OnePathPlan,
  #{
    format: "benchhand.plan/1",
    kind: "single",
    path: "decisions/DR-004-hinge-pin.md",
    start: "absent",
    goal: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX",
    allocated: "DR-004",
  }
);
