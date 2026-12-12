<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating the CEL rules pipeline

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

This guide checks the built pipeline end to end. Each scenario names the block that makes it runnable and the
outcome to expect. Run everything from the repository root.

## Prerequisites

- `mise install`, which installs the pinned `go`, `buf` and `golangci-lint` with the other tools.
- `uv sync --all-packages`.
- `just cel-tool`, which builds `tools/celcheck/` into its build path (research R11).

## 1. The generated profiles match the contracts (B2)

```bash
just contracts        # regenerates the schemas, models and the CEL profiles
just contracts-check  # the drift check, the CEL outputs included
```

Expected: no drift. Edit one byte of a generated `<scope>.profile.json` and run `just contracts-check` again: it
reports that file as `changed` and fails (US1, scenario 3).

## 2. A scope that can't be typed exactly is refused (B2)

```bash
uv run pytest tests/test_contracts_gen_cel.py -q
```

Expected: each of the seven non-structural fixtures gives one refusal that names its schema path and the reason
(SC-002), and a manifest with a float, a non-ASCII string or an integer beyond 2^53 - 1 isn't written (FR-009).

## 3. Both adapters reproduce the test vector (B3, B4)

```bash
uv run pytest packages/benchhand-core/tests/cel/test_profile.py -q
(cd tools/celcheck && go test ./internal/profile/...)
```

Expected: both give the canonical bytes and digest of `tests/fixtures/cel/jcs-vector/` exactly, with no trailing
newline (FR-010, SC-006). Both refuse the fixture descriptor set whose bytes differ from its manifest before they
build an environment, and both refuse an unknown extension version (FR-038).

## 4. A typo fails the check, never the run (B3)

```bash
uv run pytest packages/benchhand-core/tests/cel/test_check.py -q
```

Expected: a wrong field, a wrong operand type, a read of an omitted field and an undeclared variable are each
refused with their line and column, and none is evaluated (SC-001).

## 5. A rule list compiles into its own bundle (B4)

Copy a fixture list from `tests/fixtures/cel/accept/` into a scratch folder from `mktemp -d`. Compile it with
`tools/celcheck`'s `compile` command, giving the dispatch scope's manifest and the kind `dispatch`.

Expected:

- `<stem>.celbundle.json` appears beside the list and validates against `Cel.Bundle.RulesBundle`;
- the tool exits 0;
- each fixture under `tests/fixtures/cel/policy-refusals/` exits 1 with a finding that names the excluded
  feature or the wrong slot type (US2).

## 6. The host refuses a provider's stale bundle, and compiles a project's own list (B6)

```bash
uv run pytest packages/benchhand-core/tests/cel/test_rule_lists.py -q
```

Expected:

- For a synthetic provider folder: each stale bundle (an edited source, another profile's digest, a checker not of record), a list with no bundle and a malformed bundle is
  refused. The refusal names the file and `benchhand rules compile`, and nothing is written into the folder
  (SC-003, FR-039).
- For a synthetic project folder with its lists in `design/rules/`: a list with no bundle, one with each kind of
  stale or corrupt bundle, each loads after one compile into
  `.benchhand/rules/`. The report holds one `RuleListCompile` with its reason for each (SC-010), and the
  `design/` tree is byte-identical afterwards (FR-040, FR-045).
- A descriptor set whose bytes differ from the manifest refuses the load for a project and for a provider alike, with the action "reinstall benchhand", and no compile runs (FR-024).
- With the binary's path given as a file that doesn't exist, the project list stops the load with
  `infra.celcheck.missing`, and a list whose bundle verifies still loads. With no wheel installed and
  `BENCHHAND_CELCHECK` unset, a list that needs compiling stops the same way, although the checkout holds a
  build (FR-047).
- With the project's `.benchhand/rules/` copied from another user's machine, a bundle whose source and
  profile digests match is used, and any other (stale, malformed or bound to another list) compiles once (FR-045).

## 7. A rule that can't decide never passes (B3, B6)

```bash
uv run pytest packages/benchhand-core/tests/cel/test_eval.py -q
```

Expected: a list whose matching condition divides by zero gives `cel.eval.unknown` with UNKNOWN coverage. A
dispatch list with no handler gives `"unknown"`, `cel.dispatch.unknown` and the explanation's text (US4, SC-005).

## 8. The shipped lists give the prototype's values, and a stale one fails CI (B8)

```bash
uv run pytest packages/benchhand-core/tests/cel/test_shipped_rule_lists.py -q
just cel-bundles-check
```

Expected: the oracle cases pass through the shipped bundles (SC-004). Change one character of a shipped
`.celpolicy` without recompiling, and `just cel-bundles-check` fails and names that list (SC-007). Restore it with
`git checkout`.

## 9. Both engines agree (B9)

```bash
just cel-conformance
```

Expected: both engines pass their role's cases. Every standalone expression of the shipped flow checks on both
with the same output type. The cel-spec suite matches both baselines, and each enabled extension passes on both
(SC-006, SC-008, SC-011). Add a fixture expression that one checker refuses and the other accepts, and the run
fails (US7, scenario 1).

## 10. The whole check

```bash
just check
```

Expected: it passes, with `cel-bundles-check` and `cel-conformance` among its steps.
