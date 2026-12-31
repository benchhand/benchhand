# ADR-0024: Settings and tunable limits

Status: accepted 2026-11-29, owner-decided. Decisions 2, 3 and 5 were revised the same day under the lead's review rulings. Source: the owner's answers in Plannotator Inbox `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB` (001 Q6, 004 Q1, 007 Q1 and Q3, 010 Q6) and `msg_01M8KDKC7846J17BX5HXGJJ69C`, which confirmed this design, and the lead's library research of 2026-11-29. It adds to spec 009's FR-061 to FR-063, which own `benchhand.toml`, and to [ADR-0017](0017-contracts.md). Bead `bhn-3muc.1` re-verifies every value. Superseded in part by [ADR-0026](0026-threat-model.md) on 2026-12-06: decision 5 is replaced, the parts of decisions 2 and 8 and of the consequences that rest on it or on `benchhand provider trust` are superseded, and the amendment below lists the retired keys and the new constants.

## Context

Specs 001 to 011 set about 100 limits on work, size, time, count and retention. Every value is an estimate that no real workload has checked. Each spec states its limits as module constants or as fields of its own settings table. Raising one takes a code change, and no command shows which value is in force.

Spec 009 already owns `benchhand.toml`, a user file and a project file, each validated on its own against one TypeSpec contract before the merge (009 FR-061 to FR-063). The tables `audit`, `jobs` and `providers` hold settings of specs 011, 004 and 010. The `cel` table is gone: spec 002's bounds are fixed constants (security cut S25).

The candidate libraries, checked on 2026-11-29 against PyPI and the upstream docs:

| Library | Version, date | Licence | Wheel | What it gives here | What it lacks here |
|---|---|---|---|---|---|
| `tomllib` | standard library, Python 3.11 | PSF | none | reads TOML; R6 already uses it | no writer |
| `pydantic` | 2.14.4, already locked | MIT | in use | validates each layer with the generated models | no layering |
| `pydantic-settings` | 2.16.3, 2026-11-13 | MIT | 81 KB, adds `python-dotenv` | ordered sources, `TomlConfigSettingsSource` with several files and `deep_merge` | provenance: its merge drops which source set a value |
| `tomlkit` | 0.15.3, 2026-11-24 | MIT | 54 KB, no dependencies | parses and rewrites TOML with comments, order and spacing kept | not needed for reading |
| `dynaconf` | 3.3.5, 2026-08-05 | MIT | 265 KB | layered files, validators with `lte`, and a loading history | untyped values; its history API is a tech preview; its TOML writer merges through `tomllib`, so comments are lost |
| `platformdirs` | 4.14.9, 2026-11-27 | MIT | 92 KB, no dependencies | the user configuration folder per platform; R6 already plans it | nothing |

A prototype on 2026-11-29 tested the two read routes. pydantic-settings with a user and a project TOML source merged them correctly. A value over its `le` bound in the project file raised a validation error that named the field and not the file. Upstream issue [pydantic/pydantic-settings#756](https://github.com/pydantic/pydantic-settings/issues/756), "expose setting value origins", was closed as a duplicate on 2026-01-15. The documented answer is `PYDANTIC_SETTINGS_DEBUG`, which logs each source's dictionary at DEBUG level, and `settings_sources_data`, which a custom source can read. tomlkit changed one value and added another in a file with a header comment, a comment line and an inline comment, and kept all three.

## Decision

1. **Libraries.** Reading stays as spec 009's research R6 has it: `tomllib` reads each layer, and pydantic validates it with the models generated from `contracts/config/` (ADR-0017). `tomlkit` is the only writer of a `benchhand.toml`, so a written file keeps the user's comments and layout. `platformdirs.user_config_path("benchhand")` places the user's file. Both become direct dependencies of `benchhand`.
   - pydantic-settings isn't used. The loader needs, for each value, the layer that set it, and the file and line of a refused value. The library's merge loses both, so the loader would rebuild them around it. It also adds `python-dotenv` and a CLI source that overlaps Typer.
   - dynaconf isn't used. Its values are untyped beside the generated models, its history is a tech preview, and its writer drops comments.
2. **One registry of named limits.** Spec 009's settings loader owns it, in `benchhand_core.config.limits`. Every spec's limits live there: an owner declares its entries in its own module (a `LIMITS` tuple), and the registry loads the owners listed in `benchhand_core.config.limit_owners`. No spec hard-codes a limit's value in its own module. Each entry has these fields:
   - **name**: `<table>.<field>`, the limit's place in `benchhand.toml`, such as `jobs.result_max_bytes`;
   - **owner**: the spec that declares it;
   - **default** and **minimum**: from the owner's settings model, generated from its TypeSpec table (ADR-0017). An owner without a table adds one to the config contract as a minor version when it declares its first limit (009 FR-062);
   - **ceiling**: a hard maximum, written in code beside the entry;
   - **project may raise**: superseded by ADR-0026, which drops the field. The earlier text, kept as history: "false unless the entry says otherwise. A project's file may always lower a limit, and may raise it only when this is true";
   - **unit**: bytes, entries, levels, seconds, milliseconds or days, carried by the field name's suffix.
3. **Precedence.** A built-in default, then the user's `benchhand.toml`, then the project's `benchhand.toml`, then a `--limit <name>=<value>` option on the command. Each later source overrides the earlier ones, within the rule of decision 5 for the project's file. A `--limit` applies only to the CLI command it is given on, and is never written. That includes `benchhand mcp`: a `--limit` on the launch the user runs applies to that server for its life. An MCP caller can't pass a limit per call, because no tool input carries one. No environment variable sets a limit.
4. **The ceiling is hard, and so is the minimum.** The loader checks every layer against both, the user's file and `config set` included. A value above the ceiling or below the minimum is refused with `settings.limit_out_of_range`, naming the source, the key and the allowed range. A command that reads the limit then refuses, and `doctor` reports it (owner ruling, 2026-12-05; spec 009, FR-073). A `--limit` out of range, or one that names no limit (`settings.limit_unknown`), is a usage error. Only a code change raises a ceiling.
5. **Precedence is plain** (ADR-0026, 2026-12-06): each later layer overrides the earlier ones, within each entry's minimum and ceiling.

   Superseded by ADR-0026. The earlier text, kept as history:

   **A project lowers limits, and raises only the marked ones.** A project's file is data from a clone. Its value for a limit can't exceed the value of the layers below it, the default and the user's file. A higher value is ignored, with the warning `settings.limit_project_raise` naming the file, the key and the value in force, unless the entry has `project may raise` set. The user's file and `--limit` still raise any limit up to its ceiling. So a project can't widen an MCP server's argument cap, or any other cap, that the user didn't widen. An entry may raise only where a higher value can't widen resource use or trust:

   | Project may raise | Entries |
   |---|---|
   | yes | retention: `flow.settled_retention_days`, `jobs.journal_retention_days`, `jobs.journal_max_rows`, `envelope.handle_retention_days`, `envelope.handle_max_rows` and `audit.retention_days`; excerpt and quote lengths: `flow.excerpt_max_chars`, `record.quote_max_chars` and `envelope.quote_max_chars` |
   | no | every other entry. These include spec 009's probe, download, extraction and rules-walk caps, spec 010's build, download and queue caps and its timers, every `cel.*` bound of spec 002 (002 FR-052), and spec 011's argument caps |

   Each spec's limits table states the value for its entries.

6. **Values that aren't limits.** A value that a published contract, a protocol or a computed budget fixes isn't registered, because changing it breaks a reader or a guarantee. Each spec lists its non-tunable values with a reason. The first are:
   - `JOB_HANDLE_MAX_BYTES` (spec 004): the largest RFC 8785 form of a `JobHandle` that the contract's field bounds allow. It is a wire budget, which spec 011's fallback reserves inside spec 008's result bound. A larger value can't be reached, and a smaller one would refuse valid handles;
   - spec 011's `CHAIN_RESERVE_BYTES`, `FALLBACK_BYTES` and `FALLBACK_REASON_BYTES`, which are computed from the chain's fixed messages and the contracts' bounds and tested against spec 008's bound;
   - the provider protocol's framing limits and its `maxInFlight` cap of 16 (protocol §1, §8), which both ends must agree on;
   - the Git LFS pointer's 1 KiB, which the pointer format fixes (spec 003);
   - the provider protocol's 5 s cancel grace and its 2 s wait after `exit` (protocol §2, §8; spec 010 FR-020, FR-022). A provider is written to finish within them, so a host that waited longer or shorter would break the protocol both ends share. Every hook deadline stays tunable.
7. **Starting ceilings.** An entry's first ceiling is 16 times its default unless the entry states another value and its reason. A nesting depth's ceiling is 256, well under Python's default recursion limit of 1,000. Both starting values are named constants in the registry module, `DEFAULT_CEILING_FACTOR = 16` and `DEPTH_CEILING = 256`. Each entry derives its ceiling from them unless it states its own, so changing one constant moves every derived ceiling (owner, 2026-11-29). Where two limits must keep an order, such as a lease's heartbeat and its expiry, the owner gives them ranges that can't cross. Bead `bhn-3muc.1` measures defaults and ceilings together.
8. **`benchhand config`.** `benchhand config list`, `config get <name>` and `config set <name> <value>` read and write the registry's values. `set` writes the user's file, or with `--project DIR` the project's file, through tomlkit. Before it writes, it refuses a value out of range. Superseded by ADR-0026: it also refused, for the project's file, a value that the earlier decision 5 would ignore. `list` and `get` show each value with its default, minimum, ceiling and source. All three are spec 011 descriptors with access `admin`, so they run only from the CLI, through the chain.
9. **`doctor` reports provenance.** The `config` check lists each limit whose value isn't its default, with the value and its source: the user's file, the project's file or `--limit`. It reports a refused or ignored value as a finding.

## Consequences

- Spec 009 gains the registry, `--limit`, `benchhand config` and the `doctor` listing, in Phase 2 with its loader (`bhn-un52`). Superseded by ADR-0026, which removes `benchhand provider trust`. The earlier text, kept as history: "Spec 010's `benchhand provider trust`, which adds a manifest location and the SHA-256 of the manifest the user reviewed to the user's file, uses the same tomlkit writer."
- Each spec lists its limits in one table with the name, the default and the ceiling. A spec task that builds a limit before the registry exists keeps the default as a constant, marked `# STUB(<registry bead>)`, and spec 009's swap task moves each one into the registry.
- Research R6 of spec 009 changes in two places. The defaults of a limit come from the owner's generated model, as before, and the registry adds its ceiling. tomlkit, which R6 set aside for reading, is now the writer.
- A user can now raise a limit that a security review set, up to its ceiling, and since ADR-0026 so can a project's file. The ceilings bound every layer. Superseded by ADR-0026, kept as history: "A project can lower any limit, and raise only the retention and text-length entries of decision 5, so a hostile project file can't widen resource use. The ceilings bound the user's file and `--limit`." A ceiling that turns out too high needs a code change and a release.
- No default value changes. The open question `cel-evaluation-cost` stays deferred, so it has no entry yet.
- Each `benchhand.toml` stays validated on its own before the merge (009 FR-063). The range check runs per layer after that validation.

## Amendment, 2026-12-06

[ADR-0026](0026-threat-model.md) replaces decision 5 with plain precedence, and turns the work caps that guarded against a hostile file into fixed constants. Decisions 4 and 7 stay. Each key below retires in the slice that drops its consumer.

- **A retired key** gives the warning `settings.retired_key`, naming the file and the key, and its value is ignored. It is never an unknown-key error, and it is never accepted as a setting that does nothing. An unknown key is still an error.
- **Keys that became fixed constants:**

  | Key | Constant |
  |---|---|
  | `record.max_document_bytes`, `flow.max_file_bytes`, `cel.max_source_bytes` | one text-read cap of 4 MiB (the defaults were 4 MiB, 1 MiB and 256 KiB; the flow key retired by security cut S23) |
  | `record.max_document_depth`, `flow.max_depth` | YAML depth 64 (the flow key retired by security cut S23; both constants are in `benchhand_core.record.formats`) |
  | `evidence.yaml_aliases` | 1,000 alias expansions |
  | `jobs.result_max_bytes` | 8 MiB |
  | `doctor.probe_max_output_bytes` | 64 KiB over both pipes (security cut S24) |
  | `cel.max_output_bytes`, `cel.max_error_bytes` | 1 MiB, and 64 KiB for its errors |
  | `cel.max_artifact_bytes` | 4 MiB |
  | `cel.max_authored_text_bytes` | 1 KiB |
  | `cel.max_json_depth` | 64 |
  | `cel.max_expression_depth` | 32, the CEL parser's own limit (bead bhn-ronp; it was 64, which the parser made unreachable) |
  | `cel.compile_timeout_seconds` | 10 seconds (security cut S25; the constants of `cel.max_artifact_bytes` to `cel.max_authored_text_bytes` are in `benchhand_core.cel.limits`) |
  | `setup.extract_max_bytes`, `setup.extract_max_entries` | 8 GiB expanded, 200,000 entries (security cut S24) |
  | `doctor.probe_timeout_s` | 5 seconds (security cut S24; the constants are in `benchhand_core.env.limits`) |
  | `setup.download_timeout_s`, `setup.download_max_bytes` | 30 minutes, 2 GiB (security cut S24) |
  | `assembly.max_occurrences`, `assembly.max_subassemblies`, `assembly.max_steps`, `assembly.max_retained_by_ids` | 5,000, 1,000, 2,000 and 10,000 (security cut S22) |
  | `storage.max_path_bytes` | 4,097 bytes for a state subfolder's `project` marker, one past Linux's `PATH_MAX` (security cut S18; the constant is in `benchhand_core.storage.state`) |

- **A planned key that never shipped:** `envelope.quote_max_chars` was in decision 5's table, with a ceiling of 3,200, but no config contract ever carried it. A file that sets it gets the ordinary unknown-key error, as for any other unknown key. FR-051's quote bound is a fixed constant of 200 characters in the envelope builder. Superseded by security cut (owner item 62; bead bhn-9l9). History: decision 5's table listed it as a setting with ceiling 3,200.
- **Spec 013's planned keys that never shipped:** `impact.max_entries` and `impact.max_changed_inputs` are the fixed constants `IMPACT_MAX_ENTRIES` (1,000) and `RECHECK_MAX_CHANGED_INPUTS` (100). The recheck bounds are fixed too: 20,000 manifest entries, 64 MiB per file, 1 GiB per snapshot and 30 seconds of Git calls (spec 013 FR-041, FR-061; the constants are in `benchhand_core.record.impact.limits` and `benchhand_core.recheck.limits`).

- **Keys retired with no constant:**
  - `jobs.max_arguments_bytes`: the chain's argument bound applies (011 FR-069);
  - `storage.max_git_file_bytes` (security cut S8: git reads the repository itself). Superseded by security cut S18 (bead bhn-5wqf.18): `storage.max_path_bytes` became a fixed constant, in the table above. History: "`storage.max_path_bytes` and `storage.max_git_file_bytes` (the second retired by security cut S8: git reads the repository itself);"
  - `record.max_matrix_bytes`, `record.max_matrix_rows`, `record.max_bom_bytes`, `record.max_bom_rows`, `record.max_part_folders`, `record.max_journal_entries` and `record.max_journal_bytes`;
  - `flow.max_activation_entries` and `flow.settled_retention_days` (security cut S23): an activation list has no entry bound (001 FR-063), and no settled commit is left to prune;
  - `rules.max_walk_entries`, `rules.max_walk_depth` and `rules.max_lists`: the walk of `rules compile` has no entry, depth or list-count bound (009 FR-069);
  - `audit.budget_bytes` and `audit.lock_wait_ms`.
- **A key added after the cut (owner decision 2026-12-14, bead bhn-kbhak):** `record.yaml_max_bytes`, the most bytes of one record YAML file the host parses. Default 1 MiB (1,048,576), minimum 1,024, ceiling the fixed 4 MiB text-read cap. A larger file is refused with `record.too_large`, naming the file and the limit. Other record files (CSV, Markdown) keep the fixed cap. Superseded by M5.7 slice f3 (bead bhn-isx4j; `config/benchhand` 0.27.0): the record store that read it is gone, so the key is retired with no constant and gives `settings.retired_key`.
- **Keys that stay settings** include `assembly.max_depth`, the `chain.*` argument caps, the provider hook timeouts, and `jobs.writer_wait_ms` and `jobs.writer_hold_ms`, which bound waits.
  Superseded by M5.7 slice f3 (bead bhn-isx4j; `config/benchhand` 0.27.0): `record.quote_max_chars` lost its last reader, and a violation's quote is cut at the fixed 120 characters of `benchhand_contracts.validation.QUOTE_MAX_CHARS`. History: the list began "`record.quote_max_chars`, `assembly.max_depth`".
