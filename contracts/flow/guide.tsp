// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The input and the payload of flow.guide (spec 008, FR-014 to FR-018, FR-020, FR-032; data-model.md, "Guide
// request and guide payload"; lead decisions 001-Q2 / 008-Q1 and bhn-c1dt). Spec 008 owns the request, the
// payload and the descriptor. open_gates references spec 001's GateState and fragment Flow.Flow's
// FlowGuideFragment; neither is redefined here. GuideRequest carries the flowGuideTool descriptor (data-model.md,
// "The two tool descriptors"): spec 001 FR-052's values, with a description that states no record precondition,
// because the guide answers without an open project (FR-020; lead 001-Q2 / 008-Q1).

import "@typespec/json-schema";
import "../record/common.tsp";
import "../project/flow.tsp";
import "../tool/descriptor.tsp";
import "./flow.tsp";
import "./gate-state.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}flow/guide/")
@extension(
  "x-history",
  #[
    #{
      version: "0.8.0",
      note: """
        `flow/guide.schema.json` 0.8.0 adds topics (bead `bhn-ve3j8`). `GuideRequest` gains `topic`, a lower-case name of at most 64 characters: every stage of the shipped flow, whose topic is its lead guide, and the cross-cutting topics, such as `requirements`, `fits` and `paging`. A request with a topic gets the new `GuideTopicPayload`, the topic's Markdown `text`, whatever it names besides `overview`; the service refuses a name that is no topic with `guide.topic_unknown`. `topic` holds no enum, because the topics are data in the guide files, as `role` holds none. `GuideOverviewPayload` gains the required `topics`, each a `GuideTopicEntry` with its `topic` and a `summary` of when to read it, so the map lists the topics and `benchhand prime --list` prints them from the same call, an optional `stage`, the shipped stage whose topic `benchhand prime` prints after the map, and an optional `flow_stage`, the stage of a project's own flow.toml that the shipped flow doesn't hold, where `stage` names the shipped stage whose guide stands in, as on `GuideProjectPayload`. A consumer that validates an overview reply against 0.7.0's closed `GuideOverviewPayload` refuses the new `topics`, so the minor version goes up. Migration note: a consumer of the overview accepts `topics`.
        """,
    },
    #{
      version: "0.7.0",
      note: """
        `flow/guide.schema.json` 0.7.0 answers the rc.11 design walkthrough (beads `bhn-6p7we`, `bhn-ymorx` and `bhn-4nv94`). `GuideProjectPayload` gains `transitions`, for live guidance the stages `flow.advance` may move to from the stage the project is at, in flow order, so an agent never guesses a `to`. `GuideRequest` gains `compact` and `overview`. With `compact` the payload leaves out `steps` and `tools`, which the agent has read already, and says so with `compact: true`; `steps` and `tools` are therefore optional, present on every reply without `compact`. With `overview` the payload is the new `GuideOverviewPayload`: one `overview`, the agent map of the stages, their transitions, the tool families and where the examples are, made from the shipped flow and the tool registry; `overview` wins over every other argument, which it ignores. A consumer that reads `steps` or `tools` unconditionally breaks only on a reply to a request that set `compact`, so the change is breaking for 0.x in that one case and the minor version goes up. Migration note: a consumer that sets `compact` reads `steps` and `tools` as optional.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `flow/guide.schema.json` 0.6.0 gives `GuideProjectPayload` an optional `phase`, the `project/flow` `FlowStagePhase` of the stage the project is at, as the flow in force gives it (design-v8.8-m6 §M6.2, O31 (b); bead `bhn-bn3w.9.7`). It is filled for live guidance with the conditions, and absent for reference guidance and when the flow doesn't load. The field is optional, so the change is additive. Migration note: none.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `flow/guide.schema.json` 0.5.0 gives `GuideProjectPayload` three optional fields, filled for live guidance by the advisory flow engine (design-v8.7 §5 Flow graph; M3.8; bead `bhn-ni4ib.38`). `conditions` lists each condition of each transition out of the current stage as a `GuideCondition`: the stage it leads `to`, its `pointer` in the flow it came from, its `cel`, `message` and `next`, its `result`, `pass`, `fail` or `unknown`, and for `unknown` a `reason`. `fidelity` is the form-check fidelity the `fidelity` rule list gives the stage, `F0` to `F3`. `flow_stage` names the stage of a project's own flow.toml that the shipped flow doesn't hold, for live guidance, where `stage` names the shipped stage whose guidance stands in. `flow.advance` returns the same `GuideCondition` for the transition it took. Every condition only warns: a `fail` or `unknown` one comes with a `flow.condition_unmet` warning, never a refusal. The fields are optional, so the change is additive. Migration note: none.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `flow/guide.schema.json` moves from 0.3.1 to 0.4.0.
        """,
    },
    #{
      version: "0.3.1",
      note: """
        `flow/guide.schema.json` 0.3.1 changes descriptions only (bead `bhn-tu5g8`, fix round 1), with no shape change. The `flowGuideTool` description and the payload's `stage` and `tools` now say what each means for live guidance and for reference guidance: `stage` is the project's current stage, or the stage asked for when `reference` is true, and `tools` are those relevant now, or those the stage's fragment lists. `unit`, on the request and the payload, is validated against the record and echoed; for reference guidance it narrows nothing, because the steps and tools depend only on the stage and the role. No accepted instance changed, so only the patch version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `flow/guide.schema.json` 0.3.0 adds an optional `stage` to `GuideRequest` and an optional `reference` to `GuideProjectPayload` (spec 008, FR-014; bead `bhn-tu5g8`, the producer of spec 014 T015's `guide://stage/<stage>`). `stage` is a `record/common` `stage`. A stage other than the project's current one, or any stage with no project open, gets reference guidance: the goal, the role's steps and the tools its fragment lists, with `reference` set to `true`, an empty `open_gates` and no next actions. The current stage gets the live guide, and `reference` is absent. Both additions are optional, so the minor version goes up. Migration note: none, because a call without `stage` gets the same result as before.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `flow/guide.schema.json` (version `0.2.0`) is provisional. Its root, `GuideRequest`, holds the arguments of `flow.guide` (spec 008, FR-015 and FR-016; lead decision 001-Q2 / 008-Q1). `role` is an agent profile such as `cad-part-designer`, and `unit` is one item of the record, such as a part number. Both are optional and non-empty, and the object is closed. `role` holds no pattern, because the flow's role names are data in `flow.yaml`, and a copy of the `FlowGuides` key pattern would be a second source. The service refuses a role that the flow doesn't name and a unit that the record doesn't hold. `GuideTool` is one tool of the guide payload: `tool`, `tool/descriptor`'s `ToolName`, and `note`, the non-empty note from `guides/tools.md` (FR-032). `GuidePayload`, the payload of `flow.guide`, is a `oneOf` of two closed objects (lead decision bhn-c1dt). `GuideProjectPayload` is the guide with a project open. It holds `stage`, `goal`, `role`, `fragment`, `steps`, `tools`, `open_gates` and an optional `unit`. `stage` is a `record/common` `stage`. `fragment` is `flow/flow`'s `FlowGuideFragment`. `open_gates` is a list of `flow/gate-state`'s `GateState`. `goal`, `role`, `steps` and `unit` are non-empty. `GuideNoProjectPayload` is the guide with no open project (FR-020). It holds `goal`, `role`, `fragment`, `steps` and `tools`. It has no `stage`, `unit` or `open_gates`. Both variants refer to `FlowGuideFragment` by `$ref`. `GuideProjectPayload` refers to `GateState` the same way. Neither variant redefines them. 0.1.0 changed in place, because no release holds it. Spec 008 owns the contract. Migration note: none, because the contract is new.\n
        `flow/guide.schema.json` 0.2.0 adds the `flowGuideTool` descriptor on its root, as the `x-tool` extension, with `x-tool-payload` naming `GuidePayload` (spec 008, B7; data-model.md, "The two tool descriptors"; spec 011, research R2). The values are spec 001 FR-052's: access `read`, stage-gate class `none`, mode `sync`, no key field, phase 3, no flag, and read-only, not destructive, idempotent, closed-world annotations. The description drops "Needs a valid record", because the guide answers without an open project (FR-020; lead decision 001-Q2 / 008-Q1). The generator lifts both extensions into `registry.json`, so the published schema changes only in its version, and the breaking-change check finds no breaking change: `x-*` keywords are annotations. The registry gains the tool, an additive change, so the minor version goes up. A placeholder body satisfies the registry's body check (spec 011, FR-070) but is never listed or dispatched: no surface offers `flow.guide`, and a call to it is refused as an unknown tool until its body binding (bead `bhn-itwi`) lands. Migration note: none, because the shape didn't change.
        """,
    }
  ]
)
namespace Flow.Guide;

const flowGuideTool: Tool.Descriptor.ToolDescriptor = #{
  name: "flow.guide",
  title: "Guide for the current stage",
  description: "Returns the guidance of a stage, which is the project's current one unless a stage is asked for. For the current stage it gives the stage and its goal, the steps for a role, the tools relevant now, the open gates with what each needs, the stages flow.advance may move to, and the next action. For another stage, or with no project open, it gives reference guidance, marked reference: the stage's goal, the steps for a role and the tools its guide lists, with no open gates and no next action. compact leaves out the steps and the tools once you have read them. overview returns the agent map instead: the stages in order, their transitions, what each tool family is for, where the examples are and the topics. topic returns one topic to read before a task, such as requirements, fits or a stage's id. A role must be an agent profile that the flow names, and a unit an item of the record. Without an open project and with no stage, returns the steps to open or start one.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of flow.guide. The object is closed. role holds no pattern, because the flow's role names are data in flow.yaml, and a copy of the FlowGuides key pattern would be a second source */
@summary("benchhand guide request, provisional")
@id("${ID_PREFIX}flow/guide.schema.json")
@extension("x-version", "0.8.0")
@extension("x-status", "provisional")
@extension("x-tool", flowGuideTool)
@extension("x-tool-payload", GuidePayload)
model GuideRequest {
  /** An agent profile, such as cad-part-designer. The service refuses a role that the flow doesn't name */
  @minLength(1)
  role?: string;

  /** One item of the record, such as a part number or a concept variant. The service refuses a unit that the record doesn't hold, and echoes the unit it validated. For reference guidance the unit narrows nothing: the steps and tools depend only on the stage and the role */
  @minLength(1)
  unit?: string;

  /** A stage to get the guidance of, such as layout. A stage other than the project's current one, or any stage with no project open, gets reference guidance: the steps and tools, marked reference, with no open gates and no next actions */
  stage?: Records.Common.stage;

  /** Leave out the steps and the tools, which you have read already: the payload keeps the stage, its goal, the gates, the transitions, the conditions and the next actions, and carries compact. With no project open and no stage, the steps and tools come back whole: compact changes nothing there */
  compact?: true;

  /** Return the agent map instead of a stage's guidance: the stages in order and their transitions, one line for each tool family and what it is for, where the examples are, and the topics. It wins over every other argument, which it ignores */
  overview?: true;

  /** A topic to read before one kind of task: a stage's id, whose topic is its lead guide, or a cross-cutting topic such as requirements, parts, drawings, fits, fea, motion, plates, companion or paging. The overview lists every topic. It wins over every argument but overview, which it ignores. The service refuses a name that is no topic */
  @minLength(1)
  @maxLength(64)
  @pattern("^[a-z][a-z0-9_-]*$")
  topic?: string;
}

/** A tool of the guide, with its note */
model GuideTool {
  tool: Tool.Descriptor.ToolName;

  /** The note from guides/tools.md */
  @minLength(1)
  note: string;
}

/** The payload of flow.guide: the agent map for overview, else a topic's text for topic, else a GuideProjectPayload with a project open, else a GuideNoProjectPayload (lead decision bhn-c1dt) */
@oneOf
union GuidePayload {
  project: GuideProjectPayload,
  noProject: GuideNoProjectPayload,
  overview: GuideOverviewPayload,
  topic: GuideTopicPayload,
}

/** The agent map a request with overview gets: one short index of the flow and the tools, made from the shipped flow and the tool registry, so it can't go stale (bead bhn-4nv94). The object is closed */
model GuideOverviewPayload {
  /** The map's Markdown: the stages in order with the stages flow.advance may move to from each, one line for each tool family with its tools, where the examples are, how to show the user a version in the viewer, and how to page a large read */
  @minLength(1)
  overview: string;

  /** The shipped stage whose topic is the open project's guide: the stage the project is at, or, with flow_stage, the shipped stage whose guide stands in. Absent with no project open */
  stage?: Records.Common.stage;

  /** For a project whose own flow.toml is at a stage the shipped flow doesn't hold, such as prototype: that stage's id. stage then names the shipped stage whose guide stands in. Absent otherwise */
  flow_stage?: global.Project.Flow.FlowName;

  /** Every topic, in the order the map lists them: the stages in flow order, then the cross-cutting topics */
  @minItems(1)
  topics: GuideTopicEntry[];
}

/** One topic as the overview lists it. The object is closed */
model GuideTopicEntry {
  /** The topic's name, which flow.guide takes as topic */
  @minLength(1)
  @maxLength(64)
  @pattern("^[a-z][a-z0-9_-]*$")
  topic: string;

  /** When to read it: the stage's goal, or the task it comes before */
  @minLength(1)
  summary: string;
}

/** The text of one topic, which a request with topic gets (bead bhn-ve3j8): guide fragments with their made parts filled in from the contracts and the check table, so it can't go stale. The object is closed */
model GuideTopicPayload {
  /** The topic asked for */
  @minLength(1)
  @maxLength(64)
  @pattern("^[a-z][a-z0-9_-]*$")
  topic: string;

  /** The topic's Markdown */
  @minLength(1)
  text: string;
}

/** The guide with a project open: where the project is, the steps for a role, the tools relevant now and the open gates. The object is closed */
model GuideProjectPayload {
  /** The stage the guidance is for: the project's current stage for live guidance, or the shipped stage whose guidance stands in for flow_stage; the stage asked for when `reference` is true */
  stage: Records.Common.stage;

  /** The stage's goal: the first paragraph of the lead fragment */
  @minLength(1)
  goal: string;

  /** For live guidance of a project whose own flow.toml is at a stage the shipped flow doesn't hold, such as prototype: that stage's id. stage then names the shipped stage whose guidance stands in, and the conditions are those out of this stage. A request for any shipped stage gets reference guidance. Absent otherwise */
  flow_stage?: global.Project.Flow.FlowName;

  /** For live guidance, the phase of the stage the project is at (flow_stage when present, else stage), as the flow in force gives it. Absent for reference guidance and when the flow doesn't load */
  phase?: global.Project.Flow.FlowStagePhase;

  /** The role asked for, or lead */
  @minLength(1)
  role: string;

  /** The fragment rendered, which shows when the lead's fragment stood in */
  fragment: global.Flow.Flow.FlowGuideFragment;

  /** True when the stage is not the project's current one, or no project is open: the guidance is for reference and carries no live gate advice. Absent for the current stage */
  reference?: true;

  /** The unit asked for, validated against the record and echoed. For reference guidance it narrows nothing: the steps and tools depend only on the stage and the role */
  @minLength(1)
  unit?: string;

  /** The fragment's Markdown. Absent only when the request set compact */
  @minLength(1)
  steps?: string;

  /** The tools, each with its note: those relevant now to the project for live guidance, those the stage's fragment lists for reference guidance. Absent only when the request set compact */
  tools?: GuideTool[];

  /** True when the request set compact: steps and tools are left out. Absent otherwise */
  compact?: true;

  /** For live guidance, the stages flow.advance may move to from the stage the project is at, in flow order: the to of each transition out of it. Absent for reference guidance and when the flow doesn't load */
  transitions?: global.Project.Flow.FlowName[];

  /** The open gates and what each needs, from spec 001's gate-state reader, which ignores pending decisions and applies pending VOIDs (FR-017, FR-061) */
  open_gates: global.Flow.GateState.GateState[];

  /** Each condition of each transition out of the current stage, as this call evaluated it. Absent for reference guidance */
  conditions?: GuideCondition[];

  /** The form-check fidelity that the fidelity rule list gives the current stage. Absent for reference guidance */
  fidelity?: "F0" | "F1" | "F2" | "F3";
}

/** One condition of a transition out of the current stage, as one call evaluated it (design-v8.7 §5 Flow graph). result is pass, fail, or unknown when the condition reads a fact the project doesn't have yet, such as build before a build of the newest version exists, or its evaluation gave no value; reason says why. A fail or unknown condition comes with a flow.condition_unmet warning and never refuses anything. The object is closed */
model GuideCondition {
  /** The stage the transition leads to */
  to: global.Project.Flow.FlowName;

  /** The condition's place in the flow it came from, /transitions/<n>/when/<m>: the project's flow.toml, or the shipped flow when flow.toml has no [[stages]] */
  @pattern("^/transitions/[0-9]+/when/[0-9]+$")
  pointer: string;

  @minLength(1)
  cel: string;

  /** What the condition says while it fails or is unknown */
  @minLength(1)
  message: string;

  /** The action that meets it */
  @minLength(1)
  next: string;

  result: "pass" | "fail" | "unknown";

  /** Why the result is unknown: the absent fact it reads, or that the evaluation gave no value */
  @minLength(1)
  reason?: string;
}

/** The guide with no open project: the steps to open or start one (FR-020). It holds no stage, unit or open gates. The object is closed */
model GuideNoProjectPayload {
  /** The first paragraph of the fragment */
  @minLength(1)
  goal: string;

  /** The role asked for, or lead */
  @minLength(1)
  role: string;

  /** The fragment rendered, such as guides/open-project.md */
  fragment: global.Flow.Flow.FlowGuideFragment;

  /** The fragment's Markdown */
  @minLength(1)
  steps: string;

  /** The tools relevant now, each with its note */
  tools: GuideTool[];
}

@@example(GuideRequest, #{});
@@example(GuideRequest, #{ role: "cad-part-designer", unit: "PN-0001" });
@@example(GuideRequest, #{ stage: Records.Common.stage.layout });
@@example(GuideRequest, #{ compact: true });
@@example(GuideRequest, #{ overview: true });
@@example(GuideRequest, #{ topic: "requirements" });
@@example(
  GuideOverviewPayload,
  #{
    overview: "# benchhand map\n\nStages: ground -> intent.",
    stage: Records.Common.stage.ground,
    topics: #[
      #{ topic: "ground", summary: "Record the use case." },
      #{ topic: "requirements", summary: "before you write requirements.toml" }
    ],
  }
);
@@example(
  GuideTopicEntry,
  #{ topic: "paging", summary: "when a reply comes back in part" }
);
@@example(
  GuideTopicPayload,
  #{
    topic: "requirements",
    text: "# Requirements\n\nBind each requirement a check measures.",
  }
);
@@example(
  GuideTool,
  #{
    tool: "env.doctor",
    note: "Run it first when a provider or FreeCAD is missing.",
  }
);
@@example(
  GuideProjectPayload,
  #{
    stage: Records.Common.stage.layout,
    goal: "Fix the layout of the parts.",
    role: "cad-part-designer",
    fragment: "guides/layout.md#part-designer",
    unit: "PN-0001",
    steps: "1. Place the part.",
    tools: #[
      #{
        tool: "env.doctor",
        note: "Run it first when a provider or FreeCAD is missing.",
      }
    ],
    open_gates: #[#{ gate: "layout_freeze", state: "open" }],
  }
);
@@example(
  GuideNoProjectPayload,
  #{
    goal: "Open or start a project.",
    role: "lead",
    fragment: "guides/open-project.md",
    steps: "1. Open the project.",
    tools: #[],
  }
);
