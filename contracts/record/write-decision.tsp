// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Spec 012's design-decision tool (FR-050), owned by the Phase 3 typed record operations spec (bead bhn-qnui).

import "@typespec/json-schema";
import "./common.tsp";
import "./decision.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/write-decision/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `record/write-decision.schema.json` (version `0.2.0`) is provisional. It holds the arguments of `record.write_decision`, the design-decision tool of spec 012 (FR-013 and FR-050; bead `bhn-qnui`), and carries the write tool `recordWriteDecisionTool`: `sync`, stage-gate class `none`, phase 3. Its root, `RecordWriteDecisionArguments`, has the optional `decision_id`, `title`, `status` (`proposed`, `accepted`, `rejected` or `superseded`), `superseded_by`, `slug` and `body`, and refuses any other key. Without `decision_id` the call writes a new decision and requires `title` and a `status` other than `superseded`, and refuses `slug` and `superseded_by`. With it the call updates that decision and requires at least one of the other five. The payload, `RecordWriteDecisionPayload`, is the decision read back from disk: `decision`, `path`, `title`, `status`, the optional `superseded_by`, `created` and `rewritten`. `record/common.schema.json` gains a `$defs` entry for `decision`, which the new contract references; the shape it validates is as before. Migration note: none, because no message of these shapes existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/write-decision.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.WriteDecision;

const recordWriteDecisionTool: Tool.Descriptor.ToolDescriptor = #{
  name: "record.write_decision",
  title: "Write or update a design decision",
  description: "Writes a new design decision as the next DR-###, or updates the decision decision_id names: a retitle, a status change, a supersede, a slug rename or a new body. With confirm, the new decision confirms a selection candidate (spec 013, FR-046, FR-049, FR-051): it is written together with design/manufacturing/selection.yaml as confirmed, in one commit, after the reviewed report digest is checked against a fresh assessment under the project lock. A retitle or slug rename moves the decision's file and rewrites every link to its old file name in the record's documents and the decision index, and the decision keeps its id. A superseded decision names the existing decisions that replace it. Reads the decision back from disk and returns it. Refuses, and writes nothing, for an unknown id, a decision file edited by hand into a shape the decision contract refuses, a replacement that names no readable decision or the decision itself, a confirmation whose report_sha256 isn't the current report's (selection.confirm_stale) or whose candidate isn't final under the part (selection.confirm_ineligible), and a file that changed meanwhile. Writes design decisions only; flow.transition writes gate decisions.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of record.write_decision (spec 012, FR-005, FR-013 and FR-050). Without decision_id the call writes a new design decision, which needs a title and a status of proposed, accepted or rejected, takes today's date and the next number, and takes no slug or superseded_by. With decision_id it updates that decision, and needs at least one of title, status, superseded_by, slug and body. A new slug is the file name's, lowercase words joined by -; a title without a slug takes the slug of the new title. The status superseded needs superseded_by, and any other status drops it. With confirm, the call writes a new decision whose status is accepted, and takes no decision_id, slug or superseded_by. The payload is RecordWriteDecisionPayload */
@summary("benchhand record.write_decision arguments, provisional")
@id("https://benchhand.dev/contracts/record/write-decision.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", recordWriteDecisionTool)
@extension("x-tool-payload", RecordWriteDecisionPayload)
@extension("if", #{ required: #["decision_id"] })
@extension(
  "then",
  #{
    anyOf: #[
      #{ required: #["title"] },
      #{ required: #["status"] },
      #{ required: #["superseded_by"] },
      #{ required: #["slug"] },
      #{ required: #["body"] }
    ],
    not: #{ required: #["confirm"] },
  }
)
@extension(
  "else",
  #{
    required: #["title", "status"],
    properties: #{ status: #{ `enum`: #["proposed", "accepted", "rejected"] } },
    not: #{
      anyOf: #[#{ required: #["slug"] }, #{ required: #["superseded_by"] }],
    },
    `if`: #{ required: #["confirm"] },
    then: #{ properties: #{ status: #{ `const`: "accepted" } } },
  }
)
model RecordWriteDecisionArguments {
  /** The decision to update. Absent writes a new one */
  decision_id?: Records.Common.decision;

  title?: Records.Decision.title;
  status?: DesignDecisionStatus;

  /** The decisions that replace this one, which status superseded needs */
  superseded_by?: Records.Decision.decisions;

  /** The file name's slug, lowercase letters and digits joined by - */
  @pattern("^[a-z0-9]+(-[a-z0-9]+)*$")
  @maxLength(100)
  slug?: string;

  /** The decision's Markdown body, which replaces the one it has */
  body?: string;

  /** Confirms a selection candidate with this new decision */
  confirm?: SelectionConfirmation;
}

/** The selection a new decision confirms (spec 013, FR-049): the digest of the selection.assess report the user reviewed, the part and the candidate chosen under it */
model SelectionConfirmation {
  /** The report_sha256 of the reviewed selection.assess report */
  report_sha256: Records.Common.sha256;

  part: Records.Common.pn;
  candidate: Records.Common.semantic_id;
}

union DesignDecisionStatus {
  "proposed",
  "accepted",
  "rejected",
  "superseded",
}

/** The decision as read back from disk after the write (spec 012, FR-012). rewritten lists the other project files whose links to the old file name changed, sorted */
model RecordWriteDecisionPayload {
  decision: Records.Common.decision;

  /** The decision file's project path, after any rename */
  path: Records.Common.project_path;

  title: Records.Decision.title;
  status: DesignDecisionStatus;
  superseded_by?: Records.Decision.decisions;

  /** True for a new decision, false for an update */
  created: boolean;

  rewritten: Records.Common.project_path[];
}

@@example(
  RecordWriteDecisionArguments,
  #{ title: "Use press-fit pivot pins", status: "accepted" }
);
@@example(
  RecordWriteDecisionArguments,
  #{ decision_id: "DR-003", title: "Press-fit pivot pins, with a shoulder" }
);
@@example(
  RecordWriteDecisionArguments,
  #{ decision_id: "DR-002", status: "superseded", superseded_by: #["DR-004"] }
);
@@example(
  RecordWriteDecisionPayload,
  #{
    decision: "DR-003",
    path: "design/decisions/DR-003-press-fit-pivot-pins-with-a-shoulder.md",
    title: "Press-fit pivot pins, with a shoulder",
    status: "accepted",
    created: false,
    rewritten: #["design/decisions/index.md"],
  }
);
