# ADR-0033: A flow condition reads a rule list's output as `rules.outputs.<name>`

Status: proposed 2026-12-22, for the owner's review. It must be accepted or replaced before M2.14 ships a rule list. Source: the review of PR #940 (bead `bhn-gp6tx.14`, M2.13), which ruled that the phase summary's note doesn't authorize the spelling. It would amend the Rule lists bullet of design-v8.7 section 5 (Flow graph).

## Context

Design-v8.7 section 5 says a condition of `flow.toml` may read `rules.<name>`, the output of the rule list `<name>`. M2.13 types conditions on spec 002's host with the `flow.condition` scope over `FlowConditionActivation` (`contracts/flow/activation.tsp`). Spec 002's profile allows a scope variable to be a CEL primitive or a message, never a list or a map (`cel.profile.unknown_type`; `docs/contract/versioning.md`, `flow/activation.schema.json` 0.5.0). A message's fields are fixed by the contract, and a project names its own lists under `rules/`, so no contract can list them as fields of `rules`.

M2.13 therefore made `rules` a `FlowRuleOutputs` message with one map field, `outputs`, and a condition reads `rules.outputs.fidelity`. The shipped `flow.toml` names no rule list yet, so no shipped condition reads one.

## Decision (proposed)

1. **A condition reads a rule list's output as `rules.outputs.<name>`.** `rules` is the message `FlowRuleOutputs`, and `outputs` maps each list's name to its output as text. This is the spelling the activation already has, and every other wrapped list or map of the flow's scopes follows the same rule.
2. **Section 5's `rules.<name>` reads as `rules.outputs.<name>`.** The design text, `contracts/project/flow.tsp`'s description of `[rules]` and the guides change to match when this is accepted.

## Alternatives

- **Match section 5: a map-typed `rules` variable.** This changes spec 002's profile for every scope, and the presence lint and both checkers of record, for one spelling.
- **A per-flow scope whose `rules` message has one field for each list the flow names.** Each project would get its own descriptor set, against ADR-0017's generated contracts and ADR-0020's packaged profiles.
- **Rewriting `rules.<name>` to `rules.outputs.<name>` before checking.** The checker's line and column would no longer match what the author wrote, and the rewrite is a second parser of CEL.

## Consequences

- M2.14 ships `fidelity` as `rules.outputs.fidelity`, and its guide and examples use that spelling.
- If the owner rejects this, M2.14 must match section 5 by one of the alternatives before it ships a rule list, and `FlowRuleOutputs` changes with a breaking version of `flow/activation.schema.json`.
