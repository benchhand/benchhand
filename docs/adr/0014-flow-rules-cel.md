# ADR-0014: The flow is data, the rules are CEL

Status: accepted; superseded in part by [ADR-0020](0020-cel-rule-pipeline.md) (2026-11-27); amended 2026-12-22 by [ADR-0032](0032-git-store-and-project-format.md) (TOML formats and advisory gates). Source: [the approved plan](../design-plan.md).

Superseded parts:

- **Rule lists** are cel-policy files compiled before load by a pinned cel-go tool, not CEL compiled and type-checked at load. The host loads them from a rules bundle and refuses a missing or stale entry.
- **"Types generated from the contracts"** are a FileDescriptorSet and an environment profile manifest per structural rule scope.

The rest stands. In particular, standalone expressions (guards, gate requirements, VOID scope) are still compiled and type-checked at load.

## Context

Gate rules and check tables lived in prose.

## Decision

`flow.yaml` holds the stage and gate graph as data. Every condition is a CEL expression: guards, gate requirements, VOID scope, and ordered first-match rule lists for check selection, dispatch, fidelity and rigor. GoRules ZEN was rejected, because it duplicates CEL. React Flow renders the state.

## Consequences

One rules language. CEL is compiled and type-checked at load, against types generated from the contracts.

## Amendment, 2026-12-22

Owner-decided, 2026-12-22 (design v8.3, O1 (a) and O3); [ADR-0032](0032-git-store-and-project-format.md) records the design. The flow stays data and its rules stay CEL, in TOML:

- `flow.toml` replaces `flow.yaml`. It holds the stages, the transitions with their CEL conditions, and the check lists per milestone (save, build, release).
- Every gate is advisory. A condition that fails or is unknown warns and returns the next action, and never blocks. Gate modes, gate requirements as blocks, the VOID scope and the stage checks on tools go.
- Rule lists are `<name>.cel.toml`, replacing `.celpolicy`. `fidelity` stays; `rigor`, `dispatch` and check selection by iteration retire.
- Spec 002's CEL engine, its compiled bundles and the engine roles stand (ADR-0020).
