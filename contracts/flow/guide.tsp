// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The input and the payload of flow.guide (spec 008, FR-014 to FR-018, FR-020, FR-032; data-model.md, "Guide
// request and guide payload"; lead decisions 001-Q2 / 008-Q1 and bhn-c1dt). Spec 008 owns the request, the
// payload and the descriptor. open_gates references spec 001's GateState and fragment Flow.Flow's
// FlowGuideFragment; neither is redefined here. The flowGuideTool descriptor joins in a later version.

import "@typespec/json-schema";
import "../record/common.tsp";
import "../tool/descriptor.tsp";
import "./flow.tsp";
import "./gate-state.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/flow/guide/")
namespace Flow.Guide;

/** Provisional: the arguments of flow.guide. The object is closed. role holds no pattern, because the flow's role names are data in flow.yaml, and a copy of the FlowGuides key pattern would be a second source */
@summary("benchhand guide request, provisional")
@id("https://benchhand.github.io/benchhand/contracts/flow/guide.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model GuideRequest {
  /** An agent profile, such as cad-part-designer. The service refuses a role that the flow doesn't name */
  @minLength(1)
  role?: string;

  /** One item of the record, such as a part number or a concept variant. The service refuses a unit that the record doesn't hold */
  @minLength(1)
  unit?: string;
}

/** A tool relevant now, with its note */
model GuideTool {
  tool: Tool.Descriptor.ToolName;

  /** The note from guides/tools.md */
  @minLength(1)
  note: string;
}

/** The payload of flow.guide: a GuideProjectPayload with a project open, else a GuideNoProjectPayload (lead decision bhn-c1dt) */
@oneOf
union GuidePayload {
  project: GuideProjectPayload,
  noProject: GuideNoProjectPayload,
}

/** The guide with a project open: where the project is, the steps for a role, the tools relevant now and the open gates. The object is closed */
model GuideProjectPayload {
  /** The current stage */
  stage: Records.Common.stage;

  /** The stage's goal: the first paragraph of the lead fragment */
  @minLength(1)
  goal: string;

  /** The role asked for, or lead */
  @minLength(1)
  role: string;

  /** The fragment rendered, which shows when the lead's fragment stood in */
  fragment: global.Flow.Flow.FlowGuideFragment;

  /** The unit asked for */
  @minLength(1)
  unit?: string;

  /** The fragment's Markdown */
  @minLength(1)
  steps: string;

  /** The tools relevant now, each with its note */
  tools: GuideTool[];

  /** The open gates and what each needs, from spec 001's gate-state reader, which ignores pending decisions and applies pending VOIDs (FR-017, FR-061) */
  open_gates: global.Flow.GateState.GateState[];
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
