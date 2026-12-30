// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// flow.toml (design-v8.3 §§2, 5 Flow graph; O3; bead bhn-yxm1r.3): the checks each milestone runs, and the
// flow graph, its stages in order and the transitions between them, whose CEL conditions only warn. A
// flow.toml without [[stages]] takes the shipped flow. That a condition compiles against the activation
// scope, that a transition names known stages and that a rule list's file exists are the flow loader's
// findings (M2.13), not schema rules. This is the one schema of flow.toml; contracts/flow/flow.tsp is the
// retired YAML flow's, which only the gate machinery that M5.7 deletes still reads.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/project/flow/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `project/flow.schema.json` 0.2.0 gives every stage a required `phase`, one of the five phases the companion's band groups the stages under: `brief`, `design`, `develop` (develop and verify), `issue` (issue a revision) and `make` (make and test) (design-v8.8-m6 §M6.2, O31 (b); bead `bhn-bn3w.9.7`). A stage with no phase, or one outside the five, is refused. The shipped flow gives each of its 13 stages one. A required field refuses a `flow.toml` that 0.1.0 accepted, so on this 0.x contract the minor version goes up. Migration note: a project's `flow.toml` with its own `[[stages]]` adds `phase` to each stage; one without `[[stages]]` takes the shipped flow and changes nothing.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/flow.schema.json` (version `0.1.0`) is provisional and new. Its root, `FlowFile`, is `flow.toml` (design-v8.3 §§2 and 5; O3; bead `bhn-yxm1r.3`). The `save`, `build` and `release` tables each hold a `checks` list (a check id or `<process>.*`) and `args` by check id. The flow graph has two parts. The `stages` run in order, and each needs `id`, `title`, `guides` and `outputs`, so a stage with none holds `{}` or `[]`. The `transitions` hold `from`, `to` and `when` conditions of `cel`, `message` and `next`. The `rules` table maps each CEL rule list name to its `.cel.toml` path. Every condition only warns. Its stage, condition and rule-list findings are M2.13's; `flow/flow.schema.json` stays the YAML flow's until then. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Flow;

/** Provisional: one flow.toml. The save and build checks only record; the release checks are what release.approve reviews, and the approval is the one step that blocks. No flow condition refuses anything. The object is closed (design-v8.3 §§2, 5) */
@summary("FlowFile")
@id("https://benchhand.dev/contracts/project/flow.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model FlowFile {
  /** The checks a named save records */
  save?: FlowFileMilestone;

  /** The checks a build records */
  build?: FlowFileMilestone;

  /** The checks release.approve reviews */
  release?: FlowFileMilestone;

  /** Each check's arguments, by check id, such as [args.mass_target] tolerance_pct */
  @extension("propertyNames", FlowCheckId)
  args?: Record<Record<unknown>>;

  /** The stages, in flow order; omitted, the shipped flow's */
  @minItems(1)
  stages?: FlowFileStage[];

  /** The transitions between stages */
  transitions?: FlowFileTransition[];

  /** The CEL rule lists, by name; a condition reads a list's output as rules.outputs.<name> */
  @extension("propertyNames", FlowName)
  rules?: Record<FlowFileRuleList>;
}

/** A check id, or a process's checks as <process>.* (fdm.*) */
@pattern("^[a-z][a-z0-9_]*(\\.([a-z][a-z0-9_]*|\\*))?$")
scalar FlowCheckId extends string;

/** A stage id or rule-list name */
@pattern("^[a-z][a-z0-9_]*$")
scalar FlowName extends string;

/** A milestone's checks. At most 256 entries: the expected set reads the list for every check it plans */
model FlowFileMilestone {
  @uniqueItems
  @maxItems(256)
  checks: FlowCheckId[];
}

/** The phase a stage belongs to: one of the five the companion's band groups the stages under, in order (design-v8.8-m6 §M6.2, O31 (b)). brief is the brief, design choosing a design, develop developing and verifying it, issue issuing a revision and make making and testing it */
enum FlowStagePhase {
  brief,
  design,
  develop,
  issue,
  make,
}

/** One stage of the flow. Each field is required: a stage with no guide holds guides = {}, and one that produces no file outputs = [] (design-v8.3 §§2, 5). phase is the stage's phase, which the companion's band shows it under (design-v8.8-m6 §M6.2) */
model FlowFileStage {
  id: FlowName;

  @minLength(1)
  title: string;

  /** The phase the stage belongs to */
  phase: FlowStagePhase;

  /** The guides flow.guide serves at this stage, by audience, each a path in the flow's guides */
  guides: Record<string>;

  /** The files the stage produces */
  outputs: string[];
}

/** A move from one stage to another. Its conditions only warn: flow.advance moves whatever they say */
model FlowFileTransition {
  from: FlowName;
  to: FlowName;

  /** The conditions flow.guide evaluates */
  when?: FlowFileCondition[];
}

/** A CEL condition over the flow's activation, the message flow.guide gives while it fails or is unknown, and the next action it returns */
model FlowFileCondition {
  @minLength(1)
  cel: string;

  @minLength(1)
  message: string;

  @minLength(1)
  next: string;
}

/** A restricted cel-policy rule list in TOML, with its bundle beside it */
model FlowFileRuleList {
  /** The list's file, <name>.cel.toml, relative to the project */
  @pattern("^[^/\\\\\\u0000][^\\\\\\u0000]*\\.cel\\.toml$")
  @extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
  path: string;
}

@@example(
  FlowFile,
  #{
    save: #{ checks: #["schema", "references", "assembly_lint"] },
    build: #{
      checks: #[
        "readback",
        "features_present",
        "no_interference",
        "mass_target",
        "fdm.*"
      ],
    },
    release: #{
      checks: #[
        "save_checks",
        "build_checks",
        "outputs_present",
        "requirements_met",
        "drift_accepted",
        "machine_resolved"
      ],
    },
    args: #{ mass_target: #{ tolerance_pct: 10 } },
  }
);
