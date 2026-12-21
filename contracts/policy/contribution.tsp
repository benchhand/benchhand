// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/cel.tsp";
import "../flow/rules.tsp";
import "../record/common.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/policy/contribution/")
namespace Policy.Contribution;

/** Provisional: what one policy provider adds to the flow (ADR-0014): rule-list files, by kind, in the shape of flow/rules.schema.json, and CEL requirements for the gates of flow.yaml. Each file is relative to the provider's root. The lists of one kind are evaluated in a fixed order: the contributions in ascending provider name, then flow.yaml's own list, whose result is final. For checks_by_iteration, dispatch and fidelity, a list that gives its kind's no-match value ([], "unknown" or "none") falls through to the next, and the first other value is the result. A contributed list ends in its kind's no-match value. rigor doesn't fall through: every list is evaluated, and the result is the union of their messages, each once, in the order first given. Rigor holds only when the union is empty, so a contribution can add requirements but never waive the flow's. A gate's contributed requirements must hold as well as flow.yaml's, and are checked after them in the same provider order. A requirement for a step the gate doesn't have, or for a gate flow.yaml doesn't declare, is refused when the flow loads. The owner decided this merge order and composition on 2026-11-27 (ADR-0020, Open items) */
@summary("benchhand policy provider contribution, provisional")
@id("https://benchhand.dev/contracts/policy/contribution.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("minProperties", 1)
model PolicyContribution {
  rules?: PolicyRuleLists;

  /** Requirements by the gate id flow.yaml declares */
  @extension("propertyNames", Records.Common.gate_id)
  @minProperties(1)
  gates?: Record<PolicyGateRequirements>;
}

/** The contributed rule-list files, by kind: at least one */
@extension("minProperties", 1)
model PolicyRuleLists is OptionalProperties<Flow.Rules.FlowRuleLists>;

/** Extra requirements for the steps of one gate */
@extension("minProperties", 1)
model PolicyGateRequirements {
  provisional?: Common.Cel.CelExpressions;
  full?: Common.Cel.CelExpressions;
  human?: Common.Cel.CelExpressions;
}

@@example(
  PolicyContribution,
  #{
    rules: #{ rigor: #{ file: "rules/rigor.celpolicy", rules_version: 1 } },
    gates: #{ design_freeze: #{ human: #["record.bom.reconciled"] } },
  }
);
@@example(
  PolicyContribution,
  #{
    rules: #{
      dispatch: #{ file: "rules/welding-dispatch.celpolicy", rules_version: 1 },
    },
  }
);
