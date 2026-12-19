# Phase 3: the providers table against a copy of a real record

Status: run for the owner's review gate (bead `bhn-mol-psm3.5`, spec 010). Written against `main` at `7d9972e27`. The run used a copy of the test project's `hw/` record. The original was only read. This page gives counts, digests, exit codes and key names, and no file name, value or line from the record (constitution X).

Phase 3 of spec 010 holds one task, T002: the provider settings contract (`Provider.Settings`, schema `provider/settings.schema.json`, version `0.4.0`), which spec 009 composes into `benchhand.toml` as the `providers` table (spec 009 FR-062).

## Verdict

- **`uv run benchhand doctor --json` could not run: spec 009's doctor isn't on `main`.** The command doesn't exist yet (exit 2, `No such command 'doctor'`). It is PR #644, still in review. The bead's fallback applies: validate the file against the published schema, and load it with spec 009's loader. The doctor's provider checks (`UNKNOWN`, "the host isn't built yet") are **not** shown by this run.
- **The published schema accepts the table.** Zero violations for a `providers` table with two manifests and both timeout key forms. A control table with `hook_timeout_s = 0` and a malformed timeout key gives 2 violations, so the check isn't vacuous.
- **Spec 009's loader (`benchhand_core.config.load_config`) accepts the table.** As the user's file, it gives no findings, hands both manifests to discovery as authorized, and keeps the selection, the deadline overrides and the default long-hook deadline. As the project's file, it gives one `settings.provider_unauthorized` warning per manifest, as the contract says (a project's manifest never authorizes a provider).
- **The record hash is equal before and after.** `e846b0ed254ff9fcabbdfdd8dec3262d99f0bc18867c17b09523b76e703249f7` over 934 entries, both times.
- **The gate stays open.** The acceptance sentence asks for the doctor's exit code and its provider checks. Rerun the doctor command in a copy once #644 merges (see Known gaps).

## The copy and the file

- **The record:** `hw/` of the test project, filtered as in the Phase 2 run. It leaves out `versions/`, `checks/`, `releases/` and `.cad/`, and keeps only `*.yaml`, `*.yml`, `*.csv`, `*.md` and `*.json`: 668 files, 934 entries with directories, 910 MB. The test project has no `design/` folder and no `benchhand.toml` of its own; the record folder is `hw/`.
- **Beside the record, in the copy's root:** a `benchhand.toml` and two manifests (`echo` from `packages/benchhand-provider/examples/echo/`, `sheet-flatmat` from `providers/`), each under `providers/<name>/benchhand-provider.toml`. They are outside `hw/`, so the record hash covers only the record.
- **The table's shape,** which holds no record content:

```toml
[providers]
manifests = ["providers/echo/benchhand-provider.toml", "providers/sheet-flatmat/benchhand-provider.toml"]
select = ["echo", "sheet-flatmat"]
hook_timeout_s = 600

[providers.timeouts]
"cli/run" = 120                           # <method>
"sheet-flatmat:cad-app/unfold" = 1800     # <provider>:<method>
```

The file's sha256 is `fbe328f2e62137351db447c65626d830267a3c2cb8fcfe08660fe94b7c9c0622`. The forms follow `specs/010-provider-runtime/data-model.md`, "Provider settings".

## Commands and exit codes

| # | Command | Exit |
|---|---|---|
| 1 | `uv run benchhand doctor --json` | **2**, `No such command 'doctor'` |
| 2 | `mktemp -d`, then `rsync` of the record as above into `<temp>/copy/hw/`; `cp` of the two manifests and `benchhand.toml` into `<temp>/copy/` | 0 |
| 3 | `python3 <temp>/treehash.py <temp>/copy/hw` (the hash, before) | 0 |
| 4 | `uv run --all-packages python <temp>/check.py <temp>/copy` (schema check, then `load_config` twice) | 0 |
| 5 | `python3 <temp>/treehash.py <temp>/copy/hw` (the hash, after), then `cmp` of the two results | 0, equal |
| 6 | `rm` of the scratch directory's contents by exact path, then `rmdir` | 0 |

The hash is the sha256 of the sorted lines "sha256 and relative path" for each file and "dir and relative path" for each directory, as in Phase 2.

Command 4 does three things:

- `violations("https://benchhand.github.io/benchhand/contracts/provider/settings.schema.json", <the providers table>)` from `benchhand_contracts.validation`.
- `load_config(ConfigPaths(user_file=<file>, project_file=None))`.
- `load_config(ConfigPaths(user_file=None, project_file=<file>))`.

## Results

| Check | Result |
|---|---|
| Schema, the table | 0 violations |
| Schema, control (`hook_timeout_s = 0`, key `nonsense` under `timeouts`) | 2 violations |
| `load_config` as the user's file: findings, unusable | none, none |
| As the user's file: manifests, select | 2 manifests, `select` of both names kept |
| As the user's file: timeouts | both keys kept with their values; `hook_timeout_s` 600; `long_hook_timeout_s` 3600 (the default) |
| As the user's file: handoff to discovery | 2 authorized locations, none unauthorized, selection of both names |
| `load_config` as the project's file: findings | 2, each `settings.provider_unauthorized`, warning |
| As the project's file: handoff | 0 authorized, 2 unauthorized with reason `project-only`; the deadline overrides and the selection still apply |

## The record hash

| When | Hash | Entries |
|---|---|---|
| Before | `e846b0ed254ff9fcabbdfdd8dec3262d99f0bc18867c17b09523b76e703249f7` | 934 |
| After | `e846b0ed254ff9fcabbdfdd8dec3262d99f0bc18867c17b09523b76e703249f7` | 934 |

Equal. The loader and the schema check write nothing.

## Known gaps

- **Spec 009's doctor isn't available.** The provider checks (`UNKNOWN`, with the reason that the host isn't built yet) are untested here. Rerun `uv run benchhand doctor --json` in a fresh copy with this table once PR #644 merges, and add its exit code, the envelope's provider checks and the hashes to this page.
- **The manifests are the repository's own,** not ones written for the record. The run shows that the loader and the schema take the table and finds the manifest files. It doesn't start a provider: the host is Phase 4.
- **One copy of one record,** as it stood on this run's date. The copy has no sealed folders, no binary files and no `.cad/`.
- **`just check` was not run.** The brief for this run excludes it. CI decides.

## Validation checklist for the lead

1. `docs/phases/phase-3-provider-runtime.md` is the only file this branch adds: `git diff --stat origin/main...HEAD`.
2. `uvx slopvac lint docs/phases/phase-3-provider-runtime.md --format json` exits 0.
3. Read the table above against `specs/010-provider-runtime/data-model.md` and `packages/benchhand-contracts/src/benchhand_contracts/schemas/provider/settings.schema.json`.
4. Decide whether the gate closes on the schema and loader evidence, or waits for #644 and the doctor run.
5. Run `just check` on the merge commit.
