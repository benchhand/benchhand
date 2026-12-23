// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/cel.tsp";

using TypeSpec.JsonSchema;
using Common.Cel;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/flow/rules/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `flow/flow.schema.json` (version `0.3.1`) is provisional. It is the shape of `flow.yaml` ([flow definition](../../../flow.md)), and Phase 2 writes the file and its interpreter. Its `ApprovalScope`, `ApprovedItem`, `ApprovedItemState`, `TransitionRequest`, `GateView` and `reapproval_scope` carry `x-status: provisional` as well, because Phase 2's scoped approvals (ADR-0019) own them. `TransitionRequest.approval` names its own channels, `app` and `chat`, and its `by` and `quote` are `NonblankText`. Superseded by `bhn-e8i` (flow/flow 0.5.0). History: "Its `ApprovalScope`, `ApprovedItem`, `ApprovedItemState` and `reapproval_scope` carry `x-status: provisional` as well, because Phase 2's scoped approvals (ADR-0019) own them. `GateDecisionRequest.channel` refers to the decision record's channel, written in place in `record/decision.schema.json`, so the decision schema didn't change. Its `by` and `quote` are `NonblankText`, so `record/common`'s `text` didn't change either." `flow/rules.schema.json` (version `0.2.0`) is provisional too. It is the shape of a `*.celpolicy` rule-list file in the restricted cel-policy profile of ADR-0020. `flow.yaml` and a policy contribution refer to these files by kind. On 2026-11-27 it gained a choice's optional `explanation`, on every choice of a list or on none. No release tag reachable from `HEAD` holds the schema, so the breaking-change check skips it. Version `0.1.0` was never published, and the schema stayed at `0.1.0`. Version `0.1.1` changed its description: each list compiles into its own bundle, beside the list, or under `.benchhand/rules/` for a project's list (spec 002). It also adds a `not` to `RuleListFile` that refuses a control character, as `provider/protocol` 1.1.1 does for `Sha256`. Migration note: none. `flow/flow.schema.json` 0.2.0 added the optional `stage_checks` and a stage's optional `outputs` (spec 001). The change is additive, so it raised the minor version. No flow file exists outside this repository, and the prototype fixture stays valid, so nothing migrates. `flow/flow.schema.json` 0.2.1 moves `NonblankText` to `record/common` as `nonblank_text` and keeps the name as a bare `$ref`. The alias rule reads it as unchanged, and the generated Python model and TypeScript type don't change. The description moved, so the patch version goes up. Migration note: none. `flow/flow.schema.json` 0.3.0 adds the hybrid profile of [the flow delta](../../../flow-hybrid-delta.md) in one bump (spec 001, FR-066, FR-068, FR-070, FR-072 and FR-074). It adds the optional `phases`, `commitments`, `check_evidence` and `finding_routes`, and an optional `asks_user` on both gate kinds, whose absence means true. `commitments` needs all four of `brief`, `approach`, `freeze` and `issue`. A brief lists exactly `requirement` and `verification`, and an approach exactly `variant`, `scores` and `interface`, in any order. A freeze or issue lists none. The keys of `commitments` refer to `record/decision`'s `commitment_kind`, and the keys of `check_evidence` to `flow/activation`'s `CheckId`. Every new field is optional, so a 0.2.1 flow and the prototype fixture stay valid, and the breaking-change check finds no breaking change. The rules that refer across the file belong to the flow loader, in bead `bhn-mol-g7o.4`. Each stage sits in exactly one phase, and each commitment on its gate. A flow with `phases` sets `asks_user` on every human step, and never false on a commitment gate. Each route names a declared stage and role, and no smoke sweep matches a full sweep's entry. Migration note: none. `flow/flow.schema.json` 0.3.1 changes only its example, with no shape change (bead `bhn-eosu`). The example now type-checks against spec 002's real scopes. Its release stage check reads `gates.items`, as `flow/activation` 0.5.0 requires. Its `layout_freeze` human requirement drops the `approvals` clause, because no scope declares `approvals` or `answer.confirms` until spec 16 adds them. Migration note: none.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `flow/rules.schema.json` moves from 0.1.1 to 0.2.0.
        """,
    }
  ]
)
namespace Flow.Rules;

/** Provisional: one rule-list file, flow/<name>.celpolicy, in the restricted cel-policy profile of ADR-0020 (github.com/cel-expr/cel-policy): a name and one rule with one first-match match block. The profile has no variables, no aggregate, no nested rule, no imports and no other cel-policy field but explanation. The first choice whose condition holds gives its output. Every choice but the last has a condition, and the last has none, so every list gives a value. A choice's explanation, when the list has them, says why it gives its output; every choice has one, or none does. The pinned cel-go tool compiles each list before load into one checked expression of the list's own bundle (cel/bundle), beside the list, or under .benchhand/rules/ for a project's list in design/rules/. It refuses a conditional last choice, an excluded feature and a result type other than its kind's. The schema checks the rest of the shape, exactly one unconditional choice included, but not that it is the last. The file doesn't say which list it is: the reference to it in flow.yaml, or in a policy contribution, carries its kind and rules_version. The kind sets the type of every output. checks_by_iteration: list(string), the check ids in run order, with a conditional check concatenated as a CEL ternary; [] is its no-match value. dispatch: string, a handler id, or its no-match value "unknown", which the host records as UNKNOWN coverage, never a pass. fidelity: string, the form-check fidelity "F0" to "F3", or its no-match value "none", which only a contributed list gives. rigor: list(string), the messages of the requirements the record doesn't meet under the project's rigor policy, ending in []. The slot type is string, so the compiler accepts any string a fidelity or dispatch output gives, computed ones included. The Phase 2 evaluator checks the kind's result against its domain: a fidelity outside F0 to F3, and a dispatch handler id that no handler has, is out of the domain, and the evaluator records it as UNKNOWN with a finding that names the value, never as a pass. policy/contribution.schema.json says how the lists of one kind combine */
@summary("benchhand rule list (flow/<name>.celpolicy, restricted cel-policy), provisional")
@id("https://benchhand.dev/contracts/flow/rules.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model RuleList {
  /** The policy's name */
  name: RuleName;

  rule: Rule;
}

/** A name such as checks_by_iteration or prototype.dispatch */
@pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$")
scalar RuleName extends string;

/** The one rule of the list: an ordered, first-match list of choices. Exactly one choice has no condition; the compiler checks that it is the last. Every choice has an explanation, or none does */
model Rule {
  @minItems(1)
  @extension("contains", #{ not: #{ required: #["condition"] } })
  @extension("minContains", 1)
  @extension("maxContains", 1)
  @extension(
    "anyOf",
    #[
      #{ items: #{ required: #["explanation"] } },
      #{ items: #{ not: #{ required: #["explanation"] } } }
    ]
  )
  match: RuleMatch[];
}

/** One choice: when condition holds, the list gives output. A choice without condition always holds */
model RuleMatch {
  condition?: CelExpression;
  output: CelExpression;

  /** Why the choice gives its output, a CEL expression that gives a string, such as a finding's text. The pinned cel-go tool compiles a list's explanations as a second checked expression, the list with each output replaced by its explanation, and refuses a result type other than string */
  explanation?: CelExpression;
}

/** A reference to one rule-list file */
model RuleListReference {
  /** The file, relative to the file that refers to it */
  file: RuleListFile;

  /** The version of the rule-list format the file is written in */
  rules_version: 1;
}

/** A rule-list file's path: lowercase segments joined by slashes, ending in .celpolicy. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^([a-z0-9][a-z0-9_-]*/)*[a-z0-9][a-z0-9_-]*\\.celpolicy$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar RuleListFile extends string;

/** The rule lists, one file of each kind. The key is the list's kind, which sets the type of its outputs */
model FlowRuleLists {
  checks_by_iteration: RuleListReference;
  dispatch: RuleListReference;
  fidelity: RuleListReference;
  rigor: RuleListReference;
}

@@example(
  RuleList,
  #{
    name: "checks_by_iteration",
    rule: #{
      match: #[
        #{
          condition: "stage in [\"parts\", \"detail\"] && iteration == \"commit\"",
          output: "[\"form_check\", \"check_changed_only\"] + (version.has_independent_joint ? [\"sweep.smoke_changed\"] : [])",
        },
        #{ output: "[]" }
      ],
    },
  }
);
@@example(
  RuleList,
  #{
    name: "dispatch",
    rule: #{
      match: #[
        #{
          condition: "obligation.family == \"route.consistency\"",
          output: "\"route.consistency\"",
        },
        #{ output: "\"unknown\"" }
      ],
    },
  }
);
@@example(
  RuleList,
  #{
    name: "fidelity",
    rule: #{
      match: #[
        #{ condition: "stage == \"parts\"", output: "\"F2\"" },
        #{ output: "\"F0\"" }
      ],
    },
  }
);
@@example(
  RuleList,
  #{
    name: "rigor",
    rule: #{
      match: #[
        #{
          condition: "policy.rigor == \"regulated\" && record.flow.profile.exists(s, s.turns_check_off)",
          output: "[\"regulated rigor refuses a flow profile that turns a check off\"]",
        },
        #{ output: "[]" }
      ],
    },
  }
);
