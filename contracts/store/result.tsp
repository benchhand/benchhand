// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The result blob that <P>/results/by-id/wt-<wtid>/<op_id> names: the stored reply of a finished write plan, so a
// retry with the same op_id returns it and a replay after it only resumes (design-v8.7 §§3, 5 Restore; bead
// bhn-gp6tx.2) [C-18, FI-8]. A named save's result (M2.8) joins this record with its own reply. A decision written without a
// plan, a create, an update or an approval, stores its tool's reply (design-v8.7 §5 Decisions, step 5; bead
// bhn-gp6tx.13) [INV-1, C-17]. A flow.advance stores its tool's reply, so a retry of its op_id returns it (bead
// bhn-9rd01).

import "@typespec/json-schema";
import "../project/decision.tsp";
import "../project/exploration.tsp";
import "../project/flow.tsp";
import "../common/finding.tsp";
import "../flow/guide.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}store/result/")
@extension(
  "x-history",
  #[
    #{
      version: "0.6.0",
      note: """
        `store/result.schema.json` 0.6.0 lets `reply` be an `UndeterminedAdvanceReply`, `outcome` `undetermined` with `from`, `stage` and `kept`, under `kind` `flow`: a `flow.advance` that a kill interrupted as it linked the new `benchhand.toml` to its path, on a file system with no no-replace rename, after which the path was saved over or removed, so whether the move was installed can't be told. It keeps the `op_id` from being used again, and a retry is refused with `flow.outcome_unknown` naming the kept files, where it would have run the move again (PR #1867 review r1). Every 0.5.0 result stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.5.0 result stays valid.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `store/result.schema.json` 0.5.0 stores the reply of `flow.advance` (bead `bhn-9rd01`): `reply` may be an `AdvanceReply`, with `from`, `stage`, `conditions` and `warnings`, the payload and the `flow.condition_unmet` warnings the move returned, then the `project.stage_unrecorded` warning of a start `.benchhand/flow-stage.json` couldn't record (bead `bhn-8p0z5`), under `kind` `flow`. A retry of the advance's `op_id` returns it before the current stage is read, so a retry after the move succeeded gets the first reply rather than `flow.no_transition`. Every 0.4.0 result stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.4.0 result stays valid.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `store/result.schema.json` 0.4.0 stores the reply of `record.write_exploration` (bead `bhn-bn3w.9.28`, M6.10b) [C-17]. `kind` also takes `exploration`, and `reply` may be an `ExplorationReply`, with `exploration`, `path`, the optional `round`, `created`, `written` and `sha256`, or an `UndeterminedExplorationReply`, the record of an exploration write whose install a kill hid, with `outcome`, `exploration`, `path` and `kept`. `PlanReply` gains the optional `exploration`, the reply of a round written by a write plan, on resume. Every 0.3.0 result stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.3.0 result stays valid.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `store/result.schema.json` 0.3.0 gives `PlanReply` an optional `stage`, the stage a `flow.loop_back` plan left `[flow] stage` at in the direction it finished, and lets its `decision` be the `proposed` decision a loop back added (design-v8.7 §5 Flow graph, Loop back; bead `bhn-ni4ib.38`). A retry of the loop back's `op_id` returns both from the result, without reading a commit that a later draft leaves unreachable. The field is optional, so the change is additive. Migration note: none; every 0.2.0 record reads as before.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/result.schema.json` 0.2.0 lets `reply` be a `DecisionReply` besides a `PlanReply`: the reply of a decision that `record.write_decision` created or updated, or `record.approve_decision` approved, through the one-path write, with `decision`, `path`, `title`, `status`, `created`, `rewritten`, `sha256` and `decision_sha256`. Its `plan_id` is then the one-path write's `.benchhand/tmp/write-<plan_id>/`, and `kind` is `decision` (design-v8.7 §5 Decisions, step 5; bead `bhn-gp6tx.13`) [C-17]. A `DecisionReply`'s `title` is at most 500 characters. `PlanReply` gains the optional `decision`, the `DecisionReply` of a decision retitle in the direction its plan finished, so a retry returns it without reading a commit that a later draft left unreachable. `reply` can also be an `UndeterminedReply`, `outcome` `undetermined` with `decision`, `path` and `kept`: a decision write that a kill interrupted as it linked the new file to its path, on a file system with no no-replace rename, after which the path was saved over or removed, so whether the write was installed can't be told. It keeps the `op_id`, and a create's number, from being used again, and a retry is refused with `decision.outcome_unknown` naming the kept files. Migration note: none; every 0.1.0 record reads as before.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/result.schema.json` (version `0.1.0`) is provisional and new. Its root, `ResultRecord`, is the blob that `<P>/results/by-id/wt-<wtid>/<op_id>` names, with `<wtid>` the worktree id (rc.8 named it `<P>/results/<name>/<op_id>`, after the worktree's folder; ADR-0032), the stored reply of a finished write plan, so a retry with the same `op_id` returns it and a replay after it only resumes (design-v8.7 §§3, 5 Restore; bead `bhn-gp6tx.2`) [C-18, FI-8]. It holds `format`, `op_id`, `kind`, `plan_id`, the plan that wrote it, so a replay of another plan never takes it for its own, `at`, and `reply`: the `direction`, the commit `to`, the `recovered` slots and `recovered_omitted`, how many more the record leaves out to stay within its read cap. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Result;

/** Provisional: the stored reply of a finished operation. kind is the operation: a restore, a decision write, a flow loop back or a flow advance. plan_id is the plan that wrote it, so a replay of another plan never takes it for its own: a write plan's, or the one-path write's .benchhand/tmp/write-<plan_id>/. at is when the result was written, in UTC to the second. reply is a write plan's PlanReply, the DecisionReply of a decision that a one-path write created, updated or approved, the AdvanceReply of a flow.advance, or the UndeterminedReply of a decision write, or the UndeterminedAdvanceReply of a flow.advance, whose outcome a kill hid. The object is closed */
@summary("ResultRecord")
@id("${ID_PREFIX}store/result.schema.json")
@extension("x-version", "0.6.0")
@extension("x-status", "provisional")
model ResultRecord {
  format: "benchhand.result/1";

  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  op_id: string;

  kind: "restore" | "decision" | "flow" | "exploration";

  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  plan_id: string;

  at: ResultTimestamp;
  reply:
    | PlanReply
    | DecisionReply
    | UndeterminedReply
    | ExplorationReply
    | UndeterminedExplorationReply
    | AdvanceReply
    | UndeterminedAdvanceReply;
}

/** The reply of flow.advance, as the tool returned it (bead bhn-9rd01): from, the stage it started at, stage, the stage it moved to, conditions, each condition of the transition it took, evaluated before the move, and warnings, the flow.condition_unmet warning of each that failed or was unknown, then the project.stage_unrecorded warning of a move whose start .benchhand/flow-stage.json couldn't record. A retry of its op_id returns it, after a kill between the install and the result too, whose recovery stores the reply the move put in its plan.json */
model AdvanceReply {
  from: global.Project.Flow.FlowName;
  stage: global.Project.Flow.FlowName;
  conditions: global.Flow.Guide.GuideCondition[];
  warnings: global.Common.Finding.Finding[];
}

/** A flow.advance that a kill interrupted as it linked the new benchhand.toml to its path, on a file system with no no-replace rename, after which the path was saved over or removed, so whether the move was installed can't be told: from and stage are the move's, and kept the names under .benchhand/recovered/ that keep its bytes, the new file's kept name and the slot of the file it replaced, sorted. A retry of its op_id is refused with flow.outcome_unknown, never run again */
model UndeterminedAdvanceReply {
  outcome: "undetermined";
  from: global.Project.Flow.FlowName;
  stage: global.Project.Flow.FlowName;
  kept: ResultFilePath[];
}

/** A decision write that a kill interrupted as it linked the new file to path, on a file system with no no-replace rename, after which path was saved over or removed, so whether the write was installed can't be told: decision is the decision it wrote, whose number a create never gives again, path its file, and kept the names under .benchhand/recovered/ that keep its bytes, the new file's kept name and the slot of the file it replaced, sorted. A retry of its op_id is refused, never run again */
model UndeterminedReply {
  outcome: "undetermined";
  decision: Project.Decision.ProjectDecisionId;
  path: ResultFilePath;
  kept: ResultFilePath[];
}

/** The reply of a write plan that finished: the direction it finished in, to, the commit that <W>/head names once it is done (the plan's to on resume, its from on abort), recovered, each slot whose bytes differed from its start when the plan completed, which an editor wrote through a descriptor it opened before the displacement, and recovered_omitted, how many more such slots the record leaves out to stay within its 64 KiB read cap; recovered list names every slot. decision is a decision retitle's reply, or the decision a flow loop back added; stage is a flow loop back's stage once it finished */
model PlanReply {
  direction: "resume" | "abort";

  @pattern("^[0-9a-f]{40}$")
  to: string;

  recovered: RecoveredSlot[];

  @minValue(0)
  recovered_omitted: int32;

  /** A decision retitle's reply in the direction the plan finished: the decision as the plan left it, so a retry returns it without reading the commits. For a flow loop back, the proposed decision it added, on resume only */
  decision?: DecisionReply;

  /** A flow loop back's stage in the direction the plan finished: the stage it moved to on resume, the one it started from on abort. Absent for another plan, and for a benchhand.toml with no [flow] stage, which means the first stage */
  stage?: global.Project.Flow.FlowName;

  /** A round that record.write_exploration wrote by this plan, as the plan installed it, on resume only */
  exploration?: ExplorationReply;
}

/** The reply of record.write_decision or record.approve_decision, as the tool returned it (design-v8.7 §5 Decisions): the decision's id, its file, its title and status as written, created for a new decision, rewritten, the other project files whose links to the decision's old file name changed, sorted, sha256, the sha256 of the file's bytes, the start of the next write, and decision_sha256, the digest of its content that an approval binds: the sha256 of the RFC 8785 bytes of its entity without status and approval */
model DecisionReply {
  decision: Project.Decision.ProjectDecisionId;
  path: ResultFilePath;

  @maxLength(500)
  title: Project.Decision.ProjectNonblankText;

  status: Project.Decision.ProjectDecisionStatus;
  created: boolean;
  rewritten: ResultFilePath[];

  @pattern("^[0-9a-f]{64}$")
  sha256: string;

  @pattern("^[0-9a-f]{64}$")
  decision_sha256: string;
}

/** The reply of record.write_exploration (bead bhn-bn3w.9.28): the exploration's id, path, the file the call wrote, exploration.toml or the round file, round, that round's number, created for a new exploration or round, written, every file the call wrote, sorted, and sha256, the sha256 of path's bytes, the start of the next update of it */
model ExplorationReply {
  exploration: Project.Exploration.ProjectExplorationId;
  path: ResultFilePath;

  @minValue(1)
  @maxValue(99)
  round?: int32;

  created: boolean;

  @minItems(1)
  @maxItems(26)
  written: ResultFilePath[];

  @pattern("^[0-9a-f]{64}$")
  sha256: string;
}

/** An exploration write that a kill interrupted as it linked the new file to path, on a file system with no no-replace rename, after which path was saved over or removed, so whether the write was installed can't be told: exploration is the exploration it wrote, whose number a create never gives again, path its file, and kept the names under .benchhand/recovered/ that keep its bytes. A retry of its op_id is refused, never run again */
model UndeterminedExplorationReply {
  outcome: "undetermined";
  exploration: Project.Exploration.ProjectExplorationId;
  path: ResultFilePath;
  kept: ResultFilePath[];
}

/** A slot the reply names as write.recovered: the project path it was displaced from and the slot file, relative to the project folder */
model RecoveredSlot {
  path: ResultFilePath;
  slot: ResultFilePath;
}

/** A file's path relative to the project folder: / separators, not absolute, no empty, . or .. segment, no trailing /, and no control character (U+0000 to U+001F, U+007F) */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ResultFilePath extends string;

/** A date-time in UTC to the second, RFC 3339-shaped: an uppercase T and the offset Z */
@pattern("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:([0-5][0-9]|60)Z$")
scalar ResultTimestamp extends string;

@@example(
  ResultRecord,
  #{
    format: "benchhand.result/1",
    op_id: "01JH0000000000000000000001",
    kind: "restore",
    plan_id: "01JH0000000000000000000002",
    at: "2026-12-22T10:00:00Z",
    reply: #{
      direction: "resume",
      to: "2222222222222222222222222222222222222222",
      recovered: #[],
      recovered_omitted: 0,
    },
  }
);
@@example(
  ResultRecord,
  #{
    format: "benchhand.result/1",
    op_id: "01JH0000000000000000000003",
    kind: "decision",
    plan_id: "01JH0000000000000000000004",
    at: "2026-12-22T10:00:00Z",
    reply: #{
      decision: "DR-004",
      path: "decisions/DR-004-hinge-pin.md",
      title: "Hinge pin",
      status: "proposed",
      created: true,
      rewritten: #[],
      sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
      decision_sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    },
  }
);
@@example(
  ResultRecord,
  #{
    format: "benchhand.result/1",
    op_id: "01JH0000000000000000000005",
    kind: "decision",
    plan_id: "01JH0000000000000000000006",
    at: "2026-12-22T10:00:00Z",
    reply: #{
      outcome: "undetermined",
      decision: "DR-004",
      path: "decisions/DR-004-hinge-pin.md",
      kept: #[
        ".benchhand/recovered/01JH0000000000000000000006/kept-01JH0000000000000000000007/decisions/DR-004-hinge-pin.md"
      ],
    },
  }
);
