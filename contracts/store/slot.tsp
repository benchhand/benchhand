// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A write plan's slot record, .benchhand/recovered/<plan-ulid>/<attempt-ulid>.json, written and synced before the
// path is renamed into the slot folder of the same name (design-v8.7 §5 Write plans, step 2; bead bhn-gp6tx.2)
// [FI-2]. benchhand recovered list reads these records, so it works after the plan, its intent and its tmp/ are
// gone. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/slot/")
namespace Store.Slot;

/** Provisional: one displacement of a write plan. path is the project path displaced, plan_kind the plan's operation, direction the replay that displaced it, start the blob the path held as that direction's start, and start_mode its permission bits. start_held_by is the commit that holds start at this path, D for a restore's resume and T for its abort, or none when no commit does. at is when the record was written, in UTC to the second. The object is closed */
@summary("SlotRecord")
@id("https://benchhand.dev/contracts/store/slot.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model SlotRecord {
  format: "benchhand.slot/1";
  path: SlotFilePath;
  plan_kind: SlotPlanKind;
  direction: "resume" | "abort";

  @pattern("^[0-9a-f]{40}$")
  start: string;

  start_mode: SlotMode | null;
  start_held_by: HeldBy;
  at: SlotTimestamp;
}

/** The operation whose plan displaced the file: a restore, a decision retitle or a flow loop back */
union SlotPlanKind {
  "restore",
  "decision.rename",
  "flow.loop_back",
}

/** The commit id that holds start at the path, or none */
union HeldBy {
  CommitId,
  "none",
}

/** A git object id: 40 lowercase hex digits */
@pattern("^[0-9a-f]{40}$")
scalar CommitId extends string;

/** A file's path relative to the project folder: / separators, not absolute, no empty, . or .. segment, no trailing /, and no control character (U+0000 to U+001F, U+007F) */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar SlotFilePath extends string;

/** A file's permission bits, 0 to 0o7777 */
@minValue(0)
@maxValue(4095)
scalar SlotMode extends int32;

/** A date-time in UTC to the second, RFC 3339-shaped: an uppercase T and the offset Z */
@pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)Z$")
scalar SlotTimestamp extends string;

@@example(
  SlotRecord,
  #{
    format: "benchhand.slot/1",
    path: "parts/base.toml",
    plan_kind: "restore",
    direction: "resume",
    start: "4444444444444444444444444444444444444444",
    start_mode: 420,
    start_held_by: "1111111111111111111111111111111111111111",
    at: "2026-12-22T10:00:00Z",
  }
);
