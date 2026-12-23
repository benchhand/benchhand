// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The arguments and the payload of recovered.list and recovered.clear, which `benchhand recovered list` and
// `benchhand recovered clear` run (design-v8.7 §5 Write plans, Completion; bead bhn-gp6tx.2) [FI-2]. Both are admin
// tools: no MCP tool lists or clears the slots, so an agent working through the server can't clear them.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";
import "./one-path-plan.tsp";
import "./slot.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/recovered/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.1",
      note: """
        `store/recovered.schema.json` version `0.1.1` changes only what the values and the tools say (design-v8.7 §12; bead `bhn-gp6tx.10`, M2.9): a slot that holds a folder or anything else that isn't a regular file, which a checkout put at a path between a write's read and its move and the write couldn't put back, has `only_copy` true, and `recovered.list` and `recovered.clear` name it with `recovered.slot_skipped`, which `clear` leaves. The shape is unchanged. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/recovered.schema.json` (version `0.1.0`) is provisional and new. It holds the admin tools `recovered.list` and `recovered.clear` and their payload `RecoveredSlots`, a `SlotReport` per slot under `.benchhand/recovered/`, a one-path write's or a write plan's, whose `start` is the sha256 its slot record names, with `total_bytes` (design-v8.7 §5 Write plans, Completion; bead `bhn-gp6tx.2`) [FI-2]. A report's `only_copy` is true when the slot's bytes differ from its start or no commit in the repository holds start at its path. A `KeptGoalReport` names a goal name a link install kept, `kept-<ulid>/<path>`, with its `path`, null for a legacy `goal-<ulid>/<base name>` whose plan no longer names it, and its `state`, `installed` when the path holds that file and `staged` when it doesn't. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Recovered;

const recoveredListTool: Tool.Descriptor.ToolDescriptor = #{
  name: "recovered.list",
  title: "List the recovered files",
  description: "Reports every slot under the project's .benchhand/recovered/, from the slot records, so it works after the write plan and its intent are gone: each slot's path, direction, start, start_held_by, size, record time, whether its bytes equal the start, and whether it is the only copy of its bytes; and each goal name a link install kept, with its path, size and whether it is installed or only staged. A goal folder that holds anything but its one kept file is skipped with recovered.goal_skipped, and a slot that holds a folder or anything else that isn't a file is listed as the only copy, with recovered.slot_skipped. Writes nothing.",
  access: "admin",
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

const recoveredClearTool: Tool.Descriptor.ToolDescriptor = #{
  name: "recovered.clear",
  title: "Clear recovered files",
  description: "Deletes the slots of one write plan, or with all every plan's, with their slot and check records and the goal names a link install of the plan kept, which its reply lists like the slots, under the project lock. A goal folder that holds anything but its one kept file is skipped with recovered.goal_skipped and left, and so is a slot that holds a folder or anything else that isn't a file, with recovered.slot_skipped. Refused while a write plan is interrupted in this worktree, and while a one-path write that a kill interrupted still needs the slots it would delete. Deletes nothing else.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the slots under the project's .benchhand/recovered/, the payload of recovered.list and recovered.clear. slots holds one report per slot, in plan and attempt order: for recovered.list every slot, for recovered.clear each slot it deleted. total_bytes is the sum of their sizes. goals_kept holds each goal name a link install kept beside the slots, in plan order, listed or deleted the same way; their sizes are not in total_bytes, since such a name is often the installed file's second one */
@summary("benchhand recovered slots, provisional")
@id("https://benchhand.dev/contracts/store/recovered.schema.json")
@extension("x-version", "0.1.1")
@extension("x-status", "provisional")
model RecoveredSlots {
  slots: SlotReport[];

  @minValue(0)
  total_bytes: integer;

  goals_kept: KeptGoalReport[];
}

/** The arguments of recovered.list, which benchhand recovered list runs: folder is the project folder, the working directory or --project DIR, resolved */
@extension("x-tool", recoveredListTool)
@extension("x-tool-payload", RecoveredSlots)
model RecoveredListInput {
  folder: ProjectFolder;
}

/** The arguments of recovered.clear, which benchhand recovered clear runs: folder is the project folder, as for recovered.list; plan_id names the one plan whose slots go, and all, true, takes every plan's. The body refuses a call that gives both or neither with recovered.target_missing */
@extension("x-tool", recoveredClearTool)
@extension("x-tool-payload", RecoveredSlots)
model RecoveredClearInput {
  folder: ProjectFolder;
  plan_id?: PlanUlid;
  all?: boolean;
}

/** One slot. plan_id and attempt name it, as .benchhand/recovered/<plan_id>/<attempt>/, and slot is its file, relative to the project folder. path, plan_kind, direction, start and start_held_by come from its slot record, a one-path write's or a write plan's, at is when that record was written. size is the slot file's size and equals_start whether its bytes are start, both null when the slot holds no file, because its rename never happened. only_copy is true when its bytes differ from start or no commit holds start: equal bytes alone don't prove that a draft or version holds them; and when the slot holds a folder or anything else that isn't a file, which nothing benchhand hashed holds */
model SlotReport {
  plan_id: PlanUlid;
  attempt: PlanUlid;
  path: ReportFilePath;
  slot: ReportFilePath;
  plan_kind: Store.Slot.SlotPlanKind;
  direction: "resume" | "abort";
  start: Store.OnePathPlan.FileSha256;
  start_held_by: Store.Slot.GitOid | "none";

  @pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)Z$")
  at: string;

  size: SlotSize | null;
  equals_start: boolean | null;
  only_copy: boolean;
}

/** A goal name that a link install kept, on a file system with no no-replace rename: plan_id names the plan, path the project path the goal was installed at, file the kept name, as .benchhand/recovered/<plan_id>/kept-<ulid>/<path>, relative to the project folder, and size its size. A one-path write before bead bhn-gp6tx.2 kept it as goal-<ulid>/<base name>: its path is the one the plan's records name, and null once none does. state is installed when path holds this very file, so file is its second name and an editor's later writes to path land in it too, and staged when it doesn't: the link to path was never made, as when a kill came first, or path was saved over since, so file can hold the only copy of those bytes. With path null, state is installed when the file has another name */
model KeptGoalReport {
  plan_id: PlanUlid;
  path: ReportFilePath | null;
  file: ReportFilePath;
  size: SlotSize;
  state: "installed" | "staged";
}

/** An absolute path: a / or a drive letter with its separator first, and no control character (U+0000 to U+001F, U+007F) */
@pattern("^(/|[A-Za-z]:[\\\\/])[^\\u0000-\\u001f\\u007f]*$")
scalar ProjectFolder extends string;

/** A ULID, 26 characters of Crockford's base 32 */
@pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
scalar PlanUlid extends string;

/** A slot file's size in bytes */
@minValue(0)
scalar SlotSize extends integer;

/** A file's path relative to the project folder: / separators, not absolute, no empty, . or .. segment, no trailing /, and no control character (U+0000 to U+001F, U+007F) */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ReportFilePath extends string;

@@example(
  RecoveredSlots,
  #{
    slots: #[
      #{
        plan_id: "01JH0000000000000000000002",
        attempt: "01JH0000000000000000000003",
        path: "parts/base.toml",
        slot: ".benchhand/recovered/01JH0000000000000000000002/01JH0000000000000000000003/base.toml",
        plan_kind: "restore",
        direction: "resume",
        start: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
        start_held_by: "1111111111111111111111111111111111111111",
        at: "2026-12-22T10:00:00Z",
        size: 12,
        equals_start: true,
        only_copy: false,
      }
    ],
    total_bytes: 12,
    goals_kept: #[
      #{
        plan_id: "01JH0000000000000000000002",
        path: "parts/lid.toml",
        file: ".benchhand/recovered/01JH0000000000000000000002/kept-01JH0000000000000000000004/parts/lid.toml",
        size: 20,
        state: "installed",
      }
    ],
  }
);

@@example(RecoveredListInput, #{ folder: "/home/ada/hw/lamp" });
@@example(
  RecoveredClearInput,
  #{ folder: "/home/ada/hw/lamp", plan_id: "01JH0000000000000000000002" }
);
@@example(RecoveredClearInput, #{ folder: "/home/ada/hw/lamp", all: true });
