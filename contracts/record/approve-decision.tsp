// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// record.approve_decision: the user's approval of a decision, bound to its content and to the status they chose
// (design-v8.7 §5 Decisions, step 6; O18; bead bhn-gp6tx.13) [C-13].

import "@typespec/json-schema";
import "../project/decision.tsp";
import "../store/one-path-plan.tsp";
import "../store/result.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}record/approve-decision/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `record/approve-decision.schema.json` 0.3.0 makes `op_id` optional on `record.approve_decision` (bead `bhn-9rd01`). A call that leaves it out gets a ULID the server makes, and the envelope's `op_id` (`envelope/envelope` 0.10.0) reports the one the write ran on, so a caller that wants to retry has it; a call that gives one works as before. Every caller had to make a ULID, which cost an agent a hand-written generator in each script. The change loosens a required argument, so it is additive. On a server, `record.approve_decision` also refuses a `decision_sha256` that no `record.read` reply delivered to the session whole, with the decision's text, with `decision.unread` (bead `bhn-dkzc5`): the tool text already said the digest is the one `record.read` returned, and a write's own reply gave the same digest, so an agent could approve what it had just written with no read and no user between. The arguments are unchanged by that. Its `idempotentHint` is now false: a call that leaves `op_id` out and is sent again runs as a new write, so only a caller that gives its own `op_id` before the first attempt can retry safely. Migration note: none.
        """,
    },
    #{
      version: "0.2.1",
      note: """
        `record/approve-decision.schema.json` 0.2.1 changes a description only (bead `bhn-t7y8r`): `channel` now says which value to record when the user answered outside benchhand, such as in a third-party inbox or a message tool. No shape changes. Migration note: none.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/approve-decision.schema.json` 0.2.0 makes `by` optional on `record.approve_decision` (bead `bhn-41rth`). A call that omits it takes the name from the `[user]` table's `name` in the user's `benchhand.toml`, else git's `user.name` for the project's repository, and the decision's `[approval]` records which in `by_source` (`project/decision` 0.3.0); an explicit `by` wins and is recorded as `call`. With neither name set the call is refused with `decision.approval_missing`, naming both places. The change loosens a required argument, so it is additive. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `record/approve-decision.schema.json` (version `0.1.0`) is provisional and new. It holds the arguments of `record.approve_decision` and carries its write tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`): `op_id`, `id`, `decision_sha256`, `status` (`accepted` or `rejected`), `by` and `quote` (nonblank, at most 200 and 4000 characters) and `channel` (`chat` or `app`). The payload is `Store.Result.DecisionReply` (design-v8.7 §5 Decisions, step 6; O18; bead `bhn-gp6tx.13`) [C-13]. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Records.ApproveDecision;

const recordApproveDecisionTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.approve_decision",
  title: "Record the user's approval of a decision",
  description: "Sets a decision's status to accepted or rejected with the user's approval: who gave it (by, which a call may omit: it then takes the user's configured name, else git's user.name), where (channel, chat or app) and their words (quote). Call it only with the user's own answer, after they read the decision. decision_sha256 is the digest record.read returned with the decision's whole text, in this session: a digest no such reply delivered, such as the one a write's reply gives, or one whose text the result bound withheld, is refused with decision.unread and writes nothing, so read the decision and show it to the user first; a decision edited since gives decision.stale and writes nothing, so the user reads it again. Writes the status and an [approval] table with the time in UTC into the decision's front matter. An edit after the approval, or a status that differs from the approved one, makes the decision read as proposed again. A retry with the same op_id of an approval that finished returns the first reply and writes nothing, even after the session's reads are gone.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of record.approve_decision (design-v8.7 §5 Decisions, step 6; O18; bead bhn-gp6tx.13). op_id is the call's id: a retry with it returns the first reply. id names the decision, decision_sha256 the digest of the content the user approved, as record.read returned it, and status the status they chose. by, channel and quote are the user's approval, as release.approve takes it (by may be omitted, see by): a blank by or quote, or a channel other than chat or app, is refused. The payload is RecordApproveDecisionPayload */
@summary("benchhand record.approve_decision arguments, provisional")
@id("${ID_PREFIX}record/approve-decision.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", recordApproveDecisionTool)
@extension("x-tool-payload", RecordApproveDecisionPayload)
model RecordApproveDecisionArguments {
  /** The call's id, a ULID, optional. A retry with the op_id of a write that finished returns its stored first reply and writes nothing; a refusal stores none. To retry safely after a lost reply, give your own op_id before the first attempt: a call that leaves it out gets a new one, which only the result's op_id reports, so the same call sent again runs as a new write */
  op_id?: Store.OnePathPlan.OpUlid;

  /** The decision approved */
  id: Project.Decision.ProjectDecisionId;

  /** The digest of the decision's content that the user approved, as record.read returned it */
  @pattern("^[0-9a-f]{64}$")
  decision_sha256: string;

  /** The status the user chose */
  status: Project.Decision.ProjectApprovedStatus;

  /** Who approved it, at most 200 characters. Optional: An explicit by always wins. When a call omits it, the tool fills it from the `name` of the `[user]` table of the user's benchhand.toml, else from git's user.name for the project's repository, and records which in the approval's by_source (config or git). With neither set the call is refused, naming both places to set one. */
  by?: Project.Decision.ProjectApprovalBy;

  /** Where they approved it. `app` only when they answered in benchhand's own app form; `chat` for an answer in words anywhere else, in this conversation or in another tool such as an inbox, a message thread or a ticket, with their words as the quote */
  channel: Project.Decision.ProjectApprovalChannel;

  /** The user's own words, at most 4000 characters */
  quote: Project.Decision.ProjectApprovalQuote;
}

/** What record.approve_decision returns: the decision as it wrote it (Store.Result.DecisionReply) */
model RecordApproveDecisionPayload {
  ...Store.Result.DecisionReply;
}

@@example(
  RecordApproveDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WZ",
    id: "DR-003",
    decision_sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    status: "accepted",
    by: "Sjors",
    channel: "chat",
    quote: "Yes, go with the shoulder pins",
  }
);
@@example(
  RecordApproveDecisionPayload,
  #{
    decision: "DR-003",
    path: "decisions/DR-003-press-fit-pivot-pins-with-a-shoulder.md",
    title: "Press-fit pivot pins, with a shoulder",
    status: "accepted",
    created: false,
    rewritten: #[],
    sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    decision_sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  }
);
