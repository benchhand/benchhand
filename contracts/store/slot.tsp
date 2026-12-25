// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A slot record, .benchhand/recovered/<plan-ulid>/<attempt-ulid>.json (design-v8.7 §5, Write plans step 2; bead
// bhn-gp6tx.3) [FI-2]. A write writes it before it renames a path into the slot folder <attempt-ulid>/ beside it,
// and nothing benchhand runs deletes it: only `benchhand recovered clear` does. A one-path write's slots and a
// multi-file write plan's (bead bhn-gp6tx.2) share it, so `benchhand recovered list` reads both.

import "@typespec/json-schema";
import "./one-path-plan.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/slot/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `store/slot.schema.json` version `0.4.0` is additive (bead `bhn-bn3w.9.28`, M6.10b): `plan_kind` also takes `exploration.round`, the write plan of `record.write_exploration` that adds or updates a round with the files it touches beside it. Every 0.3.0 record stays valid. Migration note: none, because a 0.3.0 record stays valid.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `store/slot.schema.json` version `0.3.0` is additive (bead `bhn-gp6tx.10`): `plan_kind` also takes `save`, a named save's worktree plan for `.gitignore` and `.benchhand/version/**`, which its pending-save record holds and §12 step 4 runs in the resume direction (design-v8.7 §§5, 12). Migration note: none, because a reader of `0.2.0` records reads them unchanged.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/slot.schema.json` (version `0.2.0`) is provisional. Its root, `SlotRecord`, is the record `.benchhand/recovered/<plan-ulid>/<attempt-ulid>.json` that a write writes before it renames a path into that slot: the path, the plan's kind and direction, the start sha256 and mode, the commit that holds start or `none`, and the time, under the format `benchhand.slot/1` (design-v8.7 §5, Write plans step 2; bead `bhn-gp6tx.3`). Migration note: none, because the contract is new. Version `0.2.0` is additive (bead `bhn-gp6tx.2`): `plan_kind` also takes `restore`, `decision.rename` and `flow.loop_back`, the operations of a multi-file write plan, whose slots share the record, and `direction` `abort` is then a plan's abort. Migration note: none, because a reader of `0.1.0` records reads them unchanged.
        """,
    }
  ]
)
namespace Store.Slot;

/** Provisional: the record of one slot, written before the rename that fills it. path is the displaced file's path relative to the project folder; plan_kind and direction name the plan and the way it ran: single for a one-path write, which only resumes, or the operation of a multi-file write plan, whose abort displaces too; start is the sha256 the plan expected at the path, and start_mode the permission bits the start file had; start_held_by is the commit that holds start at the path, D for a plan's resume and T for its abort, or none when no commit does, as for a one-path write; at is when the record was written, in UTC to the second. A record with no slot folder names only benchhand's own file, from a kill before the rename. A reader goes by format first, and refuses any other with store.format_unknown [C-40]. The object is closed (design-v8.7 §5, Write plans) */
@summary("SlotRecord")
@id("https://benchhand.dev/contracts/store/slot.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
model SlotRecord {
  format: "benchhand.slot/1";
  path: Store.OnePathPlan.ProjectFilePath;
  plan_kind: SlotPlanKind;
  direction: "resume" | "abort";
  start: Store.OnePathPlan.FileSha256;

  @minValue(0)
  @maxValue(4095)
  start_mode: int32;

  start_held_by: GitOid | "none";
  at: UtcSecond;
}

/** The write whose plan displaced the file: a one-path write, a multi-file plan's restore, decision retitle or flow loop back, or a named save's worktree plan */
union SlotPlanKind {
  "single",
  "restore",
  "decision.rename",
  "flow.loop_back",
  "exploration.round",
  "save",
}

/** A git object id, in lowercase hex: 40 characters for SHA-1, 64 for SHA-256 */
@pattern("^([0-9a-f]{40}|[0-9a-f]{64})$")
scalar GitOid extends string;

/** A date-time in UTC to the second, RFC 3339-shaped: an uppercase T and the offset Z */
@pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)Z$")
scalar UtcSecond extends string;

@@example(
  SlotRecord,
  #{
    format: "benchhand.slot/1",
    path: "benchhand.toml",
    plan_kind: "single",
    direction: "resume",
    start: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    start_mode: 420,
    start_held_by: "none",
    at: "2026-12-22T10:15:00Z",
  }
);
@@example(
  SlotRecord,
  #{
    format: "benchhand.slot/1",
    path: "parts/base.toml",
    plan_kind: "restore",
    direction: "abort",
    start: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    start_mode: 420,
    start_held_by: "1111111111111111111111111111111111111111",
    at: "2026-12-22T10:15:00Z",
  }
);
