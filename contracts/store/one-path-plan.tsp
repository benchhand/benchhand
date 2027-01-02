// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A one-path write's plan, .benchhand/tmp/write-<ulid>/plan.json (design-v8.7 §5, One-path writes; bead
// bhn-gp6tx.3). The write writes it, with the goal's bytes beside it, before it touches the path, and the next open
// reads it to finish or roll back a write that a kill interrupted.

import "@typespec/json-schema";
import "./result.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/one-path-plan/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `store/one-path-plan.schema.json` 0.5.0 lets `reply` be a `Store.Result.AdvanceReply` as well: `flow.advance` puts the reply it gives in its `plan.json` before it installs `benchhand.toml`, and the recovery after a kill stores it as the call's result once the install happened, so a retry of the `op_id` returns the move's reply rather than `flow.no_transition` (bead `bhn-sfrdp`). Every 0.4.0 plan stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.4.0 plan stays valid.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `store/one-path-plan.schema.json` 0.4.0 lets `reply` be a `Store.Result.ExplorationReply` besides a `DecisionReply`: an exploration write of `record.write_exploration` puts the reply it gives in its `plan.json` before the install, and the recovery after a kill stores it as the call's result once the install happened, as for a decision (bead `bhn-bn3w.9.28`, M6.10b) [C-17]. Every 0.3.0 plan stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.3.0 plan stays valid.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `store/one-path-plan.schema.json` 0.3.0 adds the optional `reply`, a `Store.Result.DecisionReply`: a decision write puts the reply it gives in its `plan.json` before the install, and the recovery after a kill stores that reply as the call's result once the install happened, judged by what the write left in `.benchhand/tmp/write-<ulid>/`: an `installed` marker, a staged goal, which says nothing was installed, or a kept goal of a link install; never by the bytes at the path, which an editor may have changed since (design-v8.7 §5 Decisions, step 5; bead `bhn-gp6tx.13`) [C-17]. The new property is optional, so every 0.2.0 plan stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.2.0 plan stays valid.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/one-path-plan.schema.json` 0.2.0 adds the optional `limit`, the most bytes of the path each read of the write takes, which the write was given (design-v8.7 §5, One-path writes; bead `bhn-gp6tx.17`). The next open's recovery reads the path and the slots no further than it, as the write did: a file past it is never start or goal. A plan with no `limit` is read whole, as 0.1.0 had it. It also adds the optional `existing`, true for a write that only replaces a file that exists: neither its install nor any put-back of its displaced bytes, on the next open included, makes a folder of the path that is gone. A plan with no `existing` may make them, as 0.1.0 had it. The new properties are optional, so every 0.1.0 plan stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.1.0 plan stays valid.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/one-path-plan.schema.json` (version `0.1.0`) is provisional and new. Its root, `OnePathPlan`, is a one-path write's `plan.json` in `.benchhand/tmp/write-<ulid>/`, beside the goal's bytes (design-v8.7 §5, One-path writes; bead `bhn-gp6tx.3`). It names the path relative to the project folder, the sha256 of the bytes the caller read there or `absent`, the goal's sha256, the call's `op_id` and an id the write allocated, under the format `benchhand.plan/1`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.OnePathPlan;

/** Provisional: a one-path write's plan, plan.json in .benchhand/tmp/write-<ulid>/, beside the goal's bytes in goal. path is the file the write replaces, relative to the project folder. start is the sha256 of the bytes the caller read there, or absent for a file the write creates; goal is the sha256 of the bytes it installs. op_id is the call's id, and allocated an id the write allocated, such as a new decision's number, when it allocated one, and reply the reply a decision, exploration or flow.advance write gives [C-17]. limit is the most bytes of the path each read of the write takes, when the write was given one: the next open reads the path and the plan's slots no further, and a file past it is never start or goal. existing is true for a write that only replaces a file that exists: no step of it, nor of the next open's recovery, makes a folder of the path that is gone. A reader goes by format first, and refuses any other with store.format_unknown before it reads anything else [C-40]. The object is closed (design-v8.7 §5, One-path writes) */
@summary("OnePathPlan")
@id("${ID_PREFIX}store/one-path-plan.schema.json")
@extension("x-version", "0.5.0")
@extension("x-status", "provisional")
model OnePathPlan {
  format: "benchhand.plan/1";
  kind: "single";
  path: ProjectFilePath;
  start: FileSha256 | "absent";
  goal: FileSha256;
  op_id: OpUlid;
  allocated?: string;
  limit?: ReadLimit;
  existing?: boolean;

  /** A decision, exploration or flow.advance write's reply, written before the install, which the recovery after a kill stores as the call's result once the install happened [C-17] */
  reply?:
    | Store.Result.DecisionReply
    | Store.Result.ExplorationReply
    | Store.Result.AdvanceReply;
}

/** The most bytes of a file one read takes, at least one */
@minValue(1)
@maxValue(9007199254740991)
scalar ReadLimit extends integer;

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
