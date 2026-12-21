// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/cel.tsp";

using TypeSpec.JsonSchema;
using Common.Cel;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/flow/rules/")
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
