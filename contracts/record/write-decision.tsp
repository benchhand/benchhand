// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// record.write_decision on the v8 layout: create, update and retitle of decisions/DR-nnn-<slug>.md, written only as
// proposed (design-v8.7 §5 Decisions; O18; bead bhn-gp6tx.13) [INV-1, C-17].

import "@typespec/json-schema";
import "../project/decision.tsp";
import "../store/one-path-plan.tsp";
import "../store/result.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}record/write-decision/")
@extension(
  "x-history",
  #[
    #{
      version: "0.7.0",
      note: """
        `record/write-decision.schema.json` 0.7.0 adds the optional `review` argument, the table `project/decision` 0.5.0 adds to a decision's front matter (bead `bhn-khv8h`): the critique records a reviewer's verdict with the saved version it reviewed, the commit that version's tag names, and which review it is, `mechanical` or `manufacturing`. A `review` whose version this project didn't save, or whose commit isn't the one that version's tag names, is refused with `decision.review_unsaved`, writing nothing. An update that names it replaces the decision's `review`, and an update may name it alone. The flow reads a verdict on an older version than the newest, or on another commit than the newest version's, as stale, so only a verdict on the newest version's commit meets the critique's review conditions. Migration note: none; a call that leaves it out writes what it wrote before.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `record/write-decision.schema.json` 0.6.0 adds the optional `findings` and `dispositions` arguments, the lists `project/decision` 0.4.0 adds to a decision's front matter (bead `bhn-q0dy6`): the critique records each reviewer finding's id, and the reconcile each finding's disposition, so `release.prepare` can refuse a release while a finding has none the user accepted. Like `supersedes` and `affects`, each replaces the list the decision has, and an empty list removes it; an update may name either alone. A write that records findings before the flow's critique stage, or dispositions before its reconcile stage, warns with `project.stage_behind` and writes all the same. The change is additive, so the minor version goes up. Both lists are bounded (100 items, an id of at most 40 ASCII characters), so a schema-valid call still fits the chain's default argument bound. It follows 0.5.0, which made `op_id` optional, and builds on it. Migration note: none, because a 0.5.0 call names neither.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `record/write-decision.schema.json` 0.5.0 makes `op_id` optional on `record.write_decision` (bead `bhn-9rd01`). A call that leaves it out gets a ULID the server makes, and the envelope's `op_id` (`envelope/envelope` 0.10.0) reports the one the write ran on, so a caller that wants to retry has it; a call that gives one works as before. Every caller had to make a ULID, which cost an agent a hand-written generator in each script. The change loosens a required argument, so it is additive. Its `idempotentHint` is now false: a call that leaves `op_id` out and is sent again runs as a new write, so only a caller that gives its own `op_id` before the first attempt can retry safely. Migration note: none.
        """,
    },
    #{
      version: "0.4.1",
      note: """
        `record/write-decision.schema.json` 0.4.1 adds four examples, the decisions that the intent, concept, design-freeze and reconcile guides show, which those guides now serve from the contract instead of hand-written copies (bead `bhn-kycoq`). No shape changes. Migration note: none.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `record/write-decision.schema.json` 0.4.0 lowers the bound of `body` from 1,048,576 to 150,000 characters (bead `bhn-04j49`; the limits re-measure of bead `bhn-3muc.1`, section 1.5). At the defaults the chain refuses a call over 1,048,576 bytes (`chain.max_arguments_bytes`, `chain.validation.arguments_too_large`), and a body near the old bound passed the schema and was refused before the tool ran. The bound is the one that holds for every schema-valid call: sent as UTF-8 JSON that escapes only what JSON requires, a character takes at most 6 bytes (a control character's `\\u` escape), so the longest body, title, slug and lists, with the call's other arguments and keys, fit the default argument bound. A caller that escapes non-ASCII characters as `\\u` pairs can still pass the schema and be refused by the chain, which names its bound. Migration note: a caller that sent a body of more than 150,000 characters now fails the schema; it keeps a longer text in a file of the record that the decision names.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `record/write-decision.schema.json` 0.3.0 rebuilds `record.write_decision` on the v8 layout (design-v8.7 §5 Decisions; O18; bead `bhn-gp6tx.13`) [INV-1]. The arguments are `op_id` (required), `decision_id`, `sha256`, `title` (at most 500 characters), `body`, `status`, `supersedes` and `affects` (at most 100 items each, an `affects` item at most 200 characters) and `slug`. A new decision needs `title` and takes no `sha256` or `slug`; an update needs `sha256`, the start it writes from, and at least one other field. `status` is `proposed`, `accepted` or `rejected`, and the tool refuses the last two with `decision.approval_missing`. `superseded`, `superseded_by` and `confirm` are gone. The payload is `Store.Result.DecisionReply`, and the descriptor sets `v8_layout`. Migration note: a 0.2.0 call has no `op_id` and is refused; name one, and write `supersedes` on the new decision instead of `superseded_by` on the old.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `record/write-decision.schema.json` (version `0.2.0`) is provisional. It holds the arguments of `record.write_decision`, the design-decision tool of spec 012 (FR-013 and FR-050; bead `bhn-qnui`), and carries the write tool `recordWriteDecisionTool`: `sync`, stage-gate class `none`, phase 3. Its root, `RecordWriteDecisionArguments`, has the optional `decision_id`, `title`, `status` (`proposed`, `accepted`, `rejected` or `superseded`), `superseded_by`, `slug` and `body`, and refuses any other key. Without `decision_id` the call writes a new decision and requires `title` and a `status` other than `superseded`, and refuses `slug` and `superseded_by`. With it the call updates that decision and requires at least one of the other five. The payload, `RecordWriteDecisionPayload`, is the decision read back from disk: `decision`, `path`, `title`, `status`, the optional `superseded_by`, `created` and `rewritten`. `record/common.schema.json` gains a `$defs` entry for `decision`, which the new contract references; the shape it validates is as before. Migration note: none, because no message of these shapes existed before.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/write-decision.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.WriteDecision;

const recordWriteDecisionTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.write_decision",
  title: "Write or update a decision",
  description: "Writes a new decision as decisions/DR-nnn-<slug>.md, numbered one past the highest DR number in decisions/, or updates the decision decision_id names: its title, body, supersedes, affects, findings, dispositions or review. findings records a review's finding ids and dispositions how each is answered, which release.prepare checks; review names the version a verdict reviewed, the commit its tag names and its reviewer: a version this project didn't save, or another commit, is decision.review_unsaved, and the flow reads a verdict on an older version or another commit as stale. Writes only the status proposed: accepted and rejected need the user's approval through record.approve_decision, so a call that sets either is refused with decision.approval_missing, and an update of an approved decision writes it back as proposed without its approval. An update takes sha256, the sha256 of the file's bytes as record.read or the last write returned them: a file an editor saved since is write.conflict, and its bytes stay. A new title takes its slug unless slug names one, and a new slug renames the file and rewrites every relative Markdown link to it in spec.md and decisions/*.md; the id never changes. A retry with the same op_id returns the first reply and writes nothing. Refuses, writing nothing, an unknown id, a decision whose front matter names another id than its file, a supersedes naming no other decision, and a new decision past DR-999.",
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

/** Provisional: the arguments of record.write_decision (design-v8.7 §5 Decisions; bead bhn-gp6tx.13). op_id is the call's id: a retry with it returns the first reply. Without decision_id the call writes a new decision, which needs a title and takes today's date and the next number, and takes no sha256 or slug. With decision_id it updates that decision from the bytes whose sha256 is sha256, and needs at least one of title, body, status, supersedes, affects, findings, dispositions, review and slug. status may be only proposed: accepted or rejected is a tool refusal, decision.approval_missing. supersedes, affects, findings and dispositions replace the lists the decision has, and an empty list removes one; review replaces the one it has. The payload is RecordWriteDecisionPayload */
@summary("benchhand record.write_decision arguments, provisional")
@id("${ID_PREFIX}record/write-decision.schema.json")
@extension("x-version", "0.7.0")
@extension("x-status", "provisional")
@extension("x-tool", recordWriteDecisionTool)
@extension("x-tool-payload", RecordWriteDecisionPayload)
@extension("if", #{ required: #["decision_id"] })
@extension(
  "then",
  #{
    required: #["sha256"],
    anyOf: #[
      #{ required: #["title"] },
      #{ required: #["body"] },
      #{ required: #["status"] },
      #{ required: #["supersedes"] },
      #{ required: #["affects"] },
      #{ required: #["findings"] },
      #{ required: #["dispositions"] },
      #{ required: #["review"] },
      #{ required: #["slug"] }
    ],
  }
)
@extension(
  "else",
  #{
    required: #["title"],
    not: #{ anyOf: #[#{ required: #["sha256"] }, #{ required: #["slug"] }] },
  }
)
model RecordWriteDecisionArguments {
  /** The call's id, a ULID, optional. A retry with the op_id of a write that finished returns its stored first reply and writes nothing; a refusal stores none. To retry safely after a lost reply, give your own op_id before the first attempt: a call that leaves it out gets a new one, which only the result's op_id reports, so the same call sent again runs as a new write */
  op_id?: Store.OnePathPlan.OpUlid;

  /** The decision to update. Absent writes a new one */
  decision_id?: Project.Decision.ProjectDecisionId;

  /** The sha256 of the decision file's bytes that the update starts from, in lowercase hex */
  sha256?: Store.OnePathPlan.FileSha256;

  /** One line, the title the slug comes from */
  @extension("not", #{ pattern: "[\\n\\r]" })
  @maxLength(500)
  title?: Project.Decision.ProjectNonblankText;

  /** The decision's Markdown body, which replaces the one it has: at most 150,000 characters, so that any call with it fits the chain's default argument bound of 1 MiB (chain.max_arguments_bytes) when sent as UTF-8 JSON that escapes only what JSON requires, at most 6 bytes a character */
  @maxLength(150000)
  body?: string;

  /** proposed; accepted and rejected need record.approve_decision */
  status?: Project.Decision.ProjectDecisionStatus;

  /** The decisions it supersedes */
  @uniqueItems
  @maxItems(100)
  supersedes?: Project.Decision.ProjectDecisionId[];

  /** What it affects: part numbers, requirement ids, or flow */
  @uniqueItems
  @maxItems(100)
  affects?: Project.Decision.ProjectDecisionAffects[];

  /** The reviewer findings it records, by the ids the reviewer gave them, as the critique writes them */
  @uniqueItems
  @maxItems(100)
  findings?: Project.Decision.ProjectFindingId[];

  /** The disposition of each finding it answers, as the reconcile writes them: each counts only once the user accepts this decision through record.approve_decision */
  @maxItems(100)
  dispositions?: Project.Decision.ProjectDisposition[];

  /** A reviewer's verdict: the saved version the reviewer reviewed, the commit its tag names, and which review it is, as the critique writes it. A version this project didn't save, or another commit, is decision.review_unsaved. The flow reads it as stale once a newer version is saved */
  review?: Project.Decision.ProjectDecisionReview;

  /** The file name's slug, lowercase letters and digits joined by - */
  @pattern("^[a-z0-9]+(-[a-z0-9]+)*$")
  @maxLength(100)
  slug?: string;
}

/** What record.write_decision returns: the decision as it wrote it (Store.Result.DecisionReply) */
model RecordWriteDecisionPayload {
  ...Store.Result.DecisionReply;
}

@@example(
  RecordWriteDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX",
    title: "Use press-fit pivot pins",
    affects: #["LMP-0004"],
  }
);
@@example(
  RecordWriteDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WY",
    decision_id: "DR-003",
    sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    title: "Press-fit pivot pins, with a shoulder",
  }
);
@@example(
  RecordWriteDecisionPayload,
  #{
    decision: "DR-003",
    path: "decisions/DR-003-press-fit-pivot-pins-with-a-shoulder.md",
    title: "Press-fit pivot pins, with a shoulder",
    status: "proposed",
    created: false,
    rewritten: #["spec.md"],
    sha256: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
    decision_sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  }
);
@@example(
  RecordWriteDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WY",
    title: "Route for the lamp arm, aluminium links and a printed base",
    body: "Proposed route, from the comparison the user read. The links are CNC aluminium and the base is printed PETG. It waits for the user's answer.",
  }
);
@@example(
  RecordWriteDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WZ",
    title: "Variant B, with the low base",
    body: "Proposed from the round the user read. The user's words, \"Variant B, with the low base\", go here once they have given them. It waits for the user's answer.",
  }
);
@@example(
  RecordWriteDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0WX",
    title: "Freeze version 0.1.0 for release",
    body: "Proposed for release is version 0.1.0, as built. It waits for the user's answer.",
  }
);
@@example(
  RecordWriteDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0X1",
    title: "Finding wall_below_minimum_1, declined",
    body: "Declined. The lower link carries no load in service, so the thin wall stays. The fdm.min_feature result keeps its own status, and the release asks the user for a waiver if it reads unknown.",
    affects: #["LMP-0001"],
  }
);
@@example(
  RecordWriteDecisionArguments,
  #{
    op_id: "01JFZ8Q4K2M7N3P5R6S8T9V0X2",
    title: "Mechanical review of 0.4.0",
    body: "VERDICT: MINOR. The review of the lamp arm at 0.4.0, as the reviewer returned it.",
    affects: #["LMP-0002"],
    findings: #["M0100-01"],
    review: #{
      version: "0.4.0",
      version_commit: "2222222222222222222222222222222222222222",
      reviewer: "mechanical",
    },
  }
);
