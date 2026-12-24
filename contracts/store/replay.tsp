// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The arguments and the payload of write.replay, which `benchhand replay --resume` and `benchhand replay --abort` run
// (design-v8.7 §5 Write plans, Replay; §14 M2.2a; bead bhn-y0fx9). A write tool: the owner decided on 2026-12-24 that
// an agent may replay an interrupted write plan in either direction, so the tool is on the MCP surface too. The
// direction is always given, with no default; the description tells the agent to resume unless the user asked to
// go back or a resume was refused.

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
      version: "0.2.0",
      note: """
        `store/replay.schema.json` version `0.2.0` puts `write.replay` on the MCP surface (the owner's decision of 2026-12-24; bead `bhn-y0fx9`): its access is `write`, not `admin`, so an agent may finish an interrupted write plan in either direction, and the descriptor drops `cli_command`, which only an admin tool's refusal on another surface names. `direction` stays required, with no default. `folder` is now optional: `benchhand replay` passes it, and an agent leaves it out, so the call works on the session's open project; on MCP a folder other than that project's is `project.session_bound`, and the session's folder holding another project or worktree than the one the session opened is `project.stale_open`, and with no open project the call is `flow.migration.no_project`, as for the version tools. The description tells the agent to resume by default, and to abort only when the user asked to go back or a resume was refused. The payload is unchanged. Migration note: a caller that sent `folder` sends it as before.
        """,
    },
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
  description: "Finishes the write plan that a kill or a conflict left interrupted in this worktree, the one write.interrupted names, in the direction you give, under the project lock. direction is required: resume installs each file the plan has left and moves the head to the plan's target, as the interrupted call meant to; abort puts every file back as the plan found it and leaves the head at the plan's start. Resume by default. Use abort only when the user asked to go back on the interrupted write, or when resume is refused, as write.checkout_changed or a write.conflict you can't clear. Leave folder out: the call works on the open project, and a folder other than the open project's is project.session_bound; benchhand replay passes it. Every file it displaces goes to a slot under .benchhand/recovered/, which benchhand recovered list names. A file an editor changed since is write.conflict and keeps its bytes: the plan's intent stays, and a later call goes on from there once the user moved the file aside or made it equal the start or the goal. With no interrupted plan it is write.not_interrupted. Once the plan stored its reply, only a replay in that reply's direction finishes it: after a resume's reply, abort is write.result_recorded and changes nothing, and after an abort's reply, which an abort killed before its intent went leaves, so is resume, so an abort the user recorded is never reversed. Resume after git switched to another branch is write.checkout_changed and moves nothing, and abort still runs. A project folder that became another worktree's while the call waited for the project lock, or that holds another project or worktree than the one this session opened, is project.stale_open, and nothing moves. A named save that was interrupted is settled first, as every benchhand write settles it, whichever the direction, and its findings come with the reply; the direction applies to the write plan only. A ref whose sync to disk fails is store.sync_failed, with no success reported, and a later call syncs it again before it goes on. The payload names the direction and the commit the head names; the envelope is ok once the plan finished, and an error with the findings while it stays interrupted.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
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
@extension("x-version", "0.2.0")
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

/** The arguments of write.replay: direction, required with no default, and folder, which benchhand replay passes and an agent leaves out */
@extension("x-tool", writeReplayTool)
@extension("x-tool-payload", WriteReplayed)
model WriteReplayInput {
  /** The project folder, which benchhand replay passes: the working directory or --project DIR, resolved. Leave it out on MCP, where the call works on the open project */
  folder?: Store.Recovered.ProjectFolder;

  /** resume finishes the plan at its target, and abort goes back to its start; resume unless the user asked to go back or resume was refused */
  direction: "resume" | "abort";
}

@@example(WriteReplayInput, #{ direction: "resume" });
@@example(WriteReplayInput, #{ direction: "abort" });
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
@@example(
  WriteReplayed,
  #{
    direction: "abort",
    finished: true,
    to: "1111111111111111111111111111111111111111",
  }
);
@@example(WriteReplayed, #{ direction: "abort", finished: false, to: null });
