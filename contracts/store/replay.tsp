// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The arguments and the payload of write.replay, which `benchhand replay --resume` and `benchhand replay --abort` run
// (design-v8.7 §5 Write plans, Replay; §14 M2.2a; bead bhn-y0fx9). An admin tool, like recovered.list and
// recovered.clear: v8.7 names `--resume` and `--abort` as the user's choice and never as an MCP tool, so an agent
// working through the server can't pick a direction for the user.

import "@typespec/json-schema";
import "../tool/descriptor.tsp";
import "./recovered.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/replay/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/replay.schema.json` (version `0.1.0`) is provisional and new. It holds the admin tool `write.replay`, which `benchhand replay --resume` and `benchhand replay --abort` run, and its payload `WriteReplayed` (design-v8.7 §5 Write plans; bead `bhn-y0fx9`). `WriteReplayInput` takes the project `folder` and the `direction`, `resume` or `abort`. The payload names the `direction`, whether the plan `finished`, which is true once its intent is gone, and `to`, the commit `<W>/head` names then, null while the plan stays interrupted: the schema takes `to` as a commit when `finished` is true and as null when it is false. The descriptor's `cli_command` is `benchhand replay --resume|--abort`, which the refusal on another surface names, and it is destructive, since a replay can replace or remove a file, though it keeps the displaced bytes. A conflict that stopped the plan, and every refusal, are the envelope's findings. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Replay;

const writeReplayTool: Tool.Descriptor.ToolDescriptor = #{
  name: "write.replay",
  title: "Finish an interrupted write plan",
  description: "Finishes the write plan that a kill or a conflict left interrupted in this worktree, in the direction the caller chooses, under the project lock: resume installs each file the plan has left and moves the head to the plan's target; abort puts every file back as the plan found it and leaves the head at the plan's start. Every file it displaces goes to a slot under .benchhand/recovered/, which recovered.list names. A file an editor changed since is write.conflict and keeps its bytes: the plan's intent stays, and a later call goes on from there. With no interrupted plan it is write.not_interrupted. Once the plan stored its reply, only a replay in that reply's direction finishes it: after a resume's reply, abort is write.result_recorded and changes nothing, and after an abort's reply, which an abort killed before its intent went leaves, so is resume. Resume after git switched to another branch is write.checkout_changed and moves nothing, and abort still runs. A project folder that became another worktree's while the call waited for the project lock is project.stale_open, and nothing moves. A named save that was interrupted is settled first, as every benchhand write settles it, whichever the direction, and its findings come with the reply; the direction applies to the write plan only. A ref whose sync to disk fails is store.sync_failed, with no success reported, and a later call syncs it again before it goes on. The payload names the direction and the commit the head names; the envelope is ok once the plan finished, and an error with the findings while it stays interrupted.",
  access: "admin",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  cli_command: "benchhand replay --resume|--abort",
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: what a replay of an interrupted write plan did, the payload of write.replay. direction is the one the caller chose. finished is true once the plan's intent is gone. to is the commit <W>/head names then, the plan's target after resume and its start after abort, and null while the plan stays interrupted, as after a write.conflict: a commit exactly when finished is true. The envelope's findings hold the conflicts and the slots it names */
@summary("benchhand write replay, provisional")
@id("https://benchhand.dev/contracts/store/replay.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("if", #{ properties: #{ finished: #{ `const`: true } } })
@extension("then", #{ properties: #{ to: #{ type: "string" } } })
@extension("else", #{ properties: #{ to: #{ type: "null" } } })
model WriteReplayed {
  direction: "resume" | "abort";
  finished: boolean;

  @pattern("^[0-9a-f]{40}$")
  to: string | null;
}

/** The arguments of write.replay, which benchhand replay runs: folder is the project folder, the working directory or --project DIR, resolved; direction is resume or abort, which benchhand replay takes as --resume or --abort */
@extension("x-tool", writeReplayTool)
@extension("x-tool-payload", WriteReplayed)
model WriteReplayInput {
  folder: Store.Recovered.ProjectFolder;
  direction: "resume" | "abort";
}

@@example(
  WriteReplayInput,
  #{ folder: "/home/ada/hw/lamp", direction: "resume" }
);
@@example(
  WriteReplayInput,
  #{ folder: "/home/ada/hw/lamp", direction: "abort" }
);
@@example(
  WriteReplayed,
  #{
    direction: "resume",
    finished: true,
    to: "2222222222222222222222222222222222222222",
  }
);
@@example(WriteReplayed, #{ direction: "abort", finished: false, to: null });
