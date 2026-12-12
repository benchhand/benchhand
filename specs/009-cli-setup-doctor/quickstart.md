<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating CLI, setup and doctor

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This guide runs the built commands against a synthetic project and a copy of a real record, as the phase gate
asks (`docs/design-plan.md`, Steps). The shapes are in [data-model.md](data-model.md), and the order of the work
is in [plan.md](plan.md#build-order-and-phases). Each scenario names the block that makes it runnable.

## Prerequisites

- A checkout of this repository with `uv sync --all-packages` run.
- A scratch directory from `mktemp -d`, used as `$SCRATCH` below. Every scenario runs inside it.
- For the real-record run: a copy of the test project's record, placed in `$SCRATCH/project`. Don't commit it,
  and don't paste its content into a bead or a phase doc.
- `HOME` and the user configuration directory pointed into `$SCRATCH` for the sandbox scenario, so the run
  can't touch the real ones.

## Scenarios

### 1. The test suites (all blocks)

```bash
uv run pytest packages/benchhand/tests packages/benchhand-core/tests/env packages/benchhand-core/tests/config
uv run pytest tests/test_config_contract.py tests/test_env_contracts.py tests/test_readonly_commands.py
just check
```

Expected: all pass, and `just check` reports no lint, type or drift errors.

### 2. The configuration file (B1)

1. Write a project `benchhand.toml` with `[audit] retention_days = 7`, and a user file with
   `retention_days = 14`. Load them through the loader's test entry: the merged value is 7.
2. Add an unknown table `[audti]`. Expected: one finding that names the file, its line and `audti`.
3. Remove both files. Expected: the defaults of spec 011 and spec 004, 30 days each.

### 2a. Tunable limits (B13)

1. In the user file, set `[audit] rotate_bytes = 16777216` under a comment line and
   `[jobs] journal_retention_days = 14`. In the project file, set `[audit] rotate_bytes = 33554432` (32 MiB, within
   the 128 MiB ceiling) and `[audit] retention_days = 7`. Load them. Expected: `audit.rotate_bytes` is 33,554,432
   from the project file, a raise of a key that the earlier rule never let a project raise, because precedence is
   plain within the ceiling; `audit.retention_days` is 7 from the project file. No `settings.limit_project_raise`
   warning exists.
2. Set `[jobs] journal_retention_days = 999999` in the project file. Expected: `settings.limit_out_of_range`
   names the project file, its line, the key and the range, and a command that reads the limit refuses with
   it. Set it to `90` instead, within the ceiling. Expected: no finding, and the value is 90 from the project file.
   Then set the retired key `[jobs] result_max_bytes = 16777216` in the user file. Expected: one
   `settings.retired_key` warning that names the file and the key, the value is ignored, and the result cap stays
   the fixed 8 MiB. It isn't an unknown-key error.
3. Run `uv run benchhand config list --project "$SCRATCH/project" --json`. Expected: one envelope whose
   `LimitList` shows each limit's value, default, minimum, ceiling and source.
4. Run `uv run benchhand config set jobs.journal_retention_days 60`. Expected: the user file's existing key
   changes from 14 to 60, and its comment line and other keys are byte for byte unchanged. `config list` still
   shows 90 from the project file, which outranks the user file.
5. Set the project file's `[jobs] journal_retention_days` back to `999999`, then run
   `uv run benchhand doctor --project "$SCRATCH/project" --limit jobs.max_running_jobs=4`. Expected: `doctor`
   reports the bad value rather than refusing (FR-073): the `config` check lists `jobs.max_running_jobs` from
   `--limit`, and fails with `settings.limit_out_of_range` naming the project file and
   `jobs.journal_retention_days`.
6. Run `uv run benchhand doctor --limit jobs.max_running_jobs=100000`. Expected: a usage error, exit 2, with
   `settings.limit_out_of_range`.

### 3. Doctor on the synthetic project (B4)

```bash
uv run benchhand doctor --project "$SCRATCH/project"
uv run benchhand doctor --json --project "$SCRATCH/project" > "$SCRATCH/doctor.json"
```

Expected in Phase 3:

- `uv` and `config` pass;
- the provider and Chromium checks, which are required, are `unknown`, each with the reason that its owner
  isn't installed;
- the FreeCAD and viewer checks, which are optional, are `unknown` with their reasons, and don't change the
  report;
- the report is `unknown`, and both commands exit 1;
- every `unknown` check has a fix, and no fix names mise;
- `doctor.json` holds exactly one envelope, with the report in `payload` and `elapsed_ms` set.

With FEA off in the project's profile, `fea.solver` is `skip` with its reason. With FEA on, it is `unknown` in
Phase 3, and `fail` in Phase 4 when the solver is missing.

### 4. Doctor writes nothing (B4)

Run `packages/benchhand/tests/api/test_doctor_sandbox.py`. Expected: no file changes except one audit line under
`logs/audit/`, and no network connection attempted (research R13).

### 5. Setup and consent (B5)

```bash
uv run benchhand setup --project "$SCRATCH/project" < /dev/null
uv run benchhand setup --yes --project "$SCRATCH/project"
uv run benchhand setup --yes --project "$SCRATCH/project"
```

Expected:

- The first run has no terminal and no `--yes`. It prints the plan, makes no setup change and exits 1 with
  reason `setup.consent_missing` and a retry that names `benchhand setup --yes`. The chain writes one audit
  entry for each of its two calls.
- The second run restores the managed files, records the main line when none is recorded, and reports both.
- The third run plans no step and exits 0.
- No run registers a host.

In Phase 4, scenario 5 adds a local stand-in for the download site: a decline, a failed download and a wrong
SHA-256 each skip only the FreeCAD steps, and `doctor`'s FreeCAD check then warns and names `benchhand setup`.

### 6. Gate policy (B6)

```bash
uv run benchhand policy get --project "$SCRATCH/project"
uv run benchhand policy set <middle gate> auto --reason "<words>" --project "$SCRATCH/project"
uv run benchhand policy set design_freeze auto --project "$SCRATCH/project"
```

Expected: every gate is `ask` before the change. The middle gate changes and a decision record is written. The
`design_freeze` change is refused with its reason, nothing is written, and the command exits 1.

### 7. Rules compile (B7)

Compile a synthetic policy provider's rule lists with `uv run benchhand rules compile <dir>`. Expected: the
bundles are written next to the lists and the host loads them. A list with a type error gives its file, line and
column and exits 1. With the compile tool moved away, the command exits 2 and writes no bundle. Run it on a
synthetic project's `design/rules/`. Expected: each bundle appears under the project's
`.benchhand/rules/`, and `design/` is unchanged. Each file equals, byte for byte, the one a host load writes
for the same lists.

### 8. Debug call (B8)

```bash
uv run benchhand debug call env.doctor '{}'
echo '{}' | uv run benchhand debug call env.doctor -
uv run benchhand debug call no.such.tool '{}'
uv run benchhand debug call env.setup '{}'
```

Expected: the first two print the same envelope as `doctor --json`. The last two are usage errors: they exit 2
and list the tool names on stderr, without any admin tool. A job tool prints its `pending` envelope on stderr
and its final result on stdout.

### 9. Read-only subcommands (B9)

Run `uv run benchhand --help`. Expected: only the read-only commands whose tools are registered are listed. For
each, `--help` shows the options of its tool's input contract, and `--json` prints the same envelope as
`debug call` with the same arguments.

### 10. The real record (phase gates)

Each phase gate copies the test project's record into `$SCRATCH/project` and runs its commands there:

- Phase 2: the loader on `$SCRATCH/project/benchhand.toml` and a user file in `$SCRATCH`, as in scenarios 2
  and 2a (steps 1 and 2).
- Phase 3: scenarios 2a, 3, 5 (first run only), 6 (`policy get` only), 7 and 8.
- Phase 4: scenario 3 with the Phase 4 sources present, `doctor --warm`, scenario 5 with the download
  stand-in, and scenario 11.

Record the commands and their outcomes, without record content, in the phase doc of `docs/phases/`.

### 11. Provider authority (Phase 4)

`benchhand provider trust` is removed (ADR-0026). This section checks its replacement.

1. Name a synthetic manifest location only in the project's file. Run `uv run benchhand doctor --project
   "$SCRATCH/project"`. Expected: the location shows with its reason, and the fix names the user's
   `providers.manifests`.
2. Put a `{ path, sha256 }` entry in the user's file. Run `doctor`. Expected: the provider is read from its
   path, `settings.provider_pin_ignored` appears once, and a later change to the manifest's bytes doesn't
   refuse it.

## Clean up

Delete `$SCRATCH` by its exact path when done.
