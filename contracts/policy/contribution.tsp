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
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `policy/contribution.schema.json` (version `0.2.0`) is provisional. It is what a policy provider adds to the flow ([policy](../../../policy.md#provider-contributions)). Phase 2 builds the merge in the flow interpreter, in the composition the owner decided on 2026-11-27 (ADR-0020, "Open items"), and the provider protocol's `policy/evaluate` result doesn't refer to it yet. Version `0.1.1` changes only its example, with no shape change (bead `bhn-eosu`). Its `design_freeze` requirement now reads `record.bom.reconciled`, a field the gate scope declares. It replaces `record.verification`, which `Flow.Activation.RecordFacts` doesn't hold. Migration note: none.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `policy/contribution.schema.json` moves from 0.1.1 to 0.2.0.
        """,
    }
  ]
)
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
