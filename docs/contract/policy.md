# Policy

Status: `record/policy` is version `2.0.0`. No contract holds a provider contribution: `policy/contribution` 0.2.0 had no reader, so M5.7h removed it (bead `bhn-dvcjf.7`; [archived history](versions/policy/contribution.md)). The rules below are the design for when the flow interpreter builds the merge. Decisions: [ADR-0003](../adr/0003-gates-guide.md), [ADR-0014](../adr/0014-flow-rules-cel.md), [ADR-0020](../adr/0020-cel-rule-pipeline.md). Source: [`contracts/record/policy.tsp`](../../contracts/record/policy.tsp). Reference: [the generated policy reference](generated/record/policy.md).

Gates guide the standard process. They are not a security control (ADR-0003).

## The project's policy file

`design/policy.yaml` sets how each gate asks for approval:

- `ask`, the default, asks the user.
- `chat` asks in the conversation.
- `auto` approves without a human, for development and tests.

**Decided 2026-11-28: key gates.** The owner decided that the design-freeze gate and the release gate always need the user's explicit approval, and can never be `auto`, in `design/policy.yaml` or through `default`. Another gate may be `auto` when the policy cites the decision that set it. Tests use a test-only override, not the policy file ([flow contract](flow.md#gate-decisions)).

**Amended 2026-11-30: the four commitments.** The rule covers the four commitment gates of spec 001 (FR-027, FR-068): `brief`, `layout_freeze`, `design_freeze` and `release`. The schema refuses `auto` in the `gates` entry of any of them, so each one's mode is `ask` or `chat`. `default: auto` with its decision stays valid. The schema checks only that the default cites its decision. It doesn't settle the mode a commitment gate takes under that default. The effective-mode rule, that `default: auto` reads as `ask` on those four gates, belongs to the policy service and is pending in `bhn-et3` and `bhn-ice`. Until then, the record validator's `gate_mode` in `record/rules/decisions.py` gives every gate without its own entry the default, `auto` included. A file that sets a commitment gate to `auto` fails its contract. The violation's pointer names the gate, such as `/gates/design_freeze/mode`. The migration note is under [Version bumps](versioning.md#version-bumps).

`default` sets the mode of every gate without its own entry in `gates`. A mode other than `ask` cites the decision that records the relaxation.

`rigor` is the rigor policy, `standard` or `regulated`. Under `regulated`, the requirements of the flow's `rigor` rules apply as well as each gate's own.

Without `design/policy.yaml`, every gate asks and the rigor is `standard`. Migrate relies on this. The prototype's `flow.profile.human_approval` has no place in record version 3, so migrate removes it and writes no policy file. A migrated project therefore asks at every gate until someone adds `design/policy.yaml` ([record migration](record-migration.md)).

## Provider contributions

A policy provider adds CEL to the flow without code:

- rule-list files, by kind, in the shape of the flow's [`*.celpolicy` files](flow.md#rule-lists). Each is a `{file, rules_version}` reference relative to the provider's root, the same shape as `flow.yaml`'s. `benchhand rules compile` compiles it like the flow's own lists (ADR-0020).
- requirements for the `provisional`, `full` and `human` steps of a gate, by gate id.

Every compiled list ends with an unconditional choice, so the interpreter can't put a contributed list's choices in front of the flow's. It evaluates whole lists instead:

1. The interpreter evaluates the lists of one kind in order: the contributions in ascending order of provider name, then the list in `flow.yaml`. The flow's result is final.
2. `checks_by_iteration`, `dispatch` and `fidelity` fall through on the kind's [reserved no-match value](flow.md#reserved-values): `[]`, `"unknown"` and `"none"`. A contributed list ends in its kind's value. A list that gives it passes to the next list, and the first other value is the result. A contributed list therefore replaces the flow's value whenever it matches, and a contributed `checks_by_iteration` list can't select "no checks".
3. `rigor` doesn't fall through. Every list is evaluated, the contributions and the flow's, and the result is the union of their messages, each once, in the order first given. Rigor holds only when the union is empty, so a contribution can add requirements but never waive the flow's.
4. A gate's contributed requirements hold as well as the requirements of `flow.yaml`. The interpreter checks the `flow.yaml` requirements first, then each provider's in the same provider order.

When the flow loads, the interpreter refuses a requirement for a gate that `flow.yaml` doesn't declare, or for a step that the gate doesn't have.

No shipped test runs this merge: the contribution contract it served is removed, and `tests/test_policy_contract.py` now holds only the policy file's rigor and commitment-gate cases. The merge is archived design, not shipped behaviour.

**Decided:** the owner confirmed this composition on 2026-11-27, at the Phase 0 and 1 gate ([ADR-0020](../adr/0020-cel-rule-pipeline.md), "Open items"). Each list compiles to its own CheckedExpr and ends with an unconditional choice, so an evaluation order alone doesn't stop an earlier list's default from masking every later list. The merge order, the three no-match values and the rigor union above avoid that. Phase 2 builds the merge.
