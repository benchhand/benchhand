// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// benchhand.toml, the configuration file (spec 009, FR-061 to FR-063). Each table is another spec's settings
// model, and each lands as an additive minor version once that model has merged (plan, Contracts 1).

import "@typespec/json-schema";
import "../envelope/envelope.tsp";
import "../jobs/job.tsp";
import "../kernel/settings.tsp";
import "../project/drawing.tsp";
import "../provider/settings.tsp";
import "../tool/audit.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}config/benchhand/")
@extension(
  "x-history",
  #[
    #{
      version: "0.28.0",
      note: """
        `config/benchhand.schema.json` 0.28.0 bounds `git.tag_prefix` to 218 characters (bead `bhn-34d2w`; bead `bhn-bj34o`), a narrowing, so it is a breaking change announced by a minor version before the first release. A tag is `<prefix><semver>`, git writes it through `refs/tags/<tag>.lock`, and a file name holds 255 bytes, so a tag is at most 250 bytes; a version name is at most 32 characters (`version/save` 0.3.0), which leaves 218 for the prefix. Before, a longer prefix passed every check and failed the save at the ref write with `save.write_failed`, with nothing published. Migration note: a `benchhand.toml` whose `[git] tag_prefix` is longer than 218 characters is refused when it loads; no such prefix could publish a version, so no tag holds one. Shorten it.
        `config/benchhand.schema.json` (version `0.28.0`) is provisional. It is the shape of `benchhand.toml`, the user's file and the project's (spec 009, FR-061 to FR-063). The object is closed: the contract refuses an unknown table or key. Version `0.1.0` holds no table yet. Each table is another spec's settings model, every table is optional, and each lands as an additive minor version: spec 011's `audit`, spec 004's `jobs` and spec 010's `providers`. Migration note: none, because no `benchhand.toml` existed before this contract. Version `0.2.0` adds the optional `providers` table, a `$ref` to `provider/settings`'s `ProviderSettings` with no field copied (spec 009, FR-062; spec 010, FR-044). Its `manifests` items are a relative path or a `PinnedManifest`. The project authority rule is the loader's, not the schema's (FR-061). A location that only a project's file names, a pin included, is refused with `settings.provider_unauthorized` and never handed to discovery. A location in the user's file is handed over only once it resolves under its root. The change is minor, because the new table is optional. Migration note: none, because a `0.1.0` file holds no table. Version `0.3.0` adds the optional `doctor`, `setup` and `rules` tables, spec 009's own settings, in one bump (FR-062, FR-077). `DoctorSettings` holds `probe_timeout_s` and `probe_max_output_bytes` (FR-066). `SetupSettings` holds `download_timeout_s`, `download_max_bytes`, `extract_max_bytes` and `extract_max_entries` (FR-068). `RulesSettings` holds `max_walk_entries`, `max_walk_depth` and `max_lists` (FR-069). Each field is an integer of at least 1, with the default of research R16, and each table is closed. The nine fields are limits in the registry, which `benchhand_core.env.limits` fills. Each ceiling there is derived: 16 times the default, or 256 for the walk depth. The schema holds no ceiling. The change is minor, because the three tables are optional. Migration note: none, because a `0.2.0` file holds none of these tables. Version `0.4.0` adds the optional `audit` table, a `$ref` to `tool/audit`'s `AuditSettings` with no field copied (spec 009, FR-062; spec 011, FR-047 and FR-071). Its default stays spec 011's: `retention_days` is 30. The change is minor, because the table is optional. Migration note: none, because a `0.3.0` file holds no `audit` table. Version `0.5.0` adds two optional fields to the `record` table's `RecordSettings`, the bounds of one record transaction's journal (spec 005, FR-081). `max_journal_entries` is the most files one journal may hold, default 10,000. `max_journal_bytes` is the most bytes it may hold, its manifest and every earlier file, default 64 MiB (67,108,864). Each is an integer of at least 1, like its neighbours in `RecordSettings`, and the schema holds no ceiling. Both are limits in the registry, which `benchhand_core.record.limits` fills. Each ceiling there is derived as 16 times the default, and a project may only lower the value (spec 009, FR-074). The same version also adds the optional `max_git_file_bytes` to the `storage` table's `StorageSettings` (spec 003, FR-023, research R8). It caps the bytes of each git metadata file that storage reads to find the current branch: the `.git` file and its gitdir target's `HEAD`, `commondir` and `gitdir`. Its default is 64 KiB (65,536). It is a limit in the registry, with a ceiling of 16 times the default, and a project may only lower it. The change is minor, because all three fields are optional. Migration note: none, because a `0.4.0` file that leaves them out gets the defaults. Version `0.6.0` narrows the `jobs` table, so it is a breaking change, announced by a minor version before the first release. The table is `jobs/job` 3.0.0's `JobSettings`, which no longer holds `max_arguments_bytes` or `result_max_bytes`, so the schema refuses a `0.5.0` file that sets either one. The loader still warns about each as a retired key and ignores it, so a file loads, but it no longer validates against the schema. The version also rewrites each table's descriptions: its limits follow plain precedence within their range (ADR-0026), in place of the rule that a project may lower a limit and raise only some. Migration note: remove both keys from the `jobs` table. Version `0.7.0` narrows the `record` table and removes the `evidence` table, so it is a breaking change, announced by a minor version before the first release. `RecordSettings` keeps only `quote_max_chars`: the read bounds of a record file are fixed (ADR-0026), so `max_matrix_bytes`, `max_matrix_rows`, `max_bom_bytes`, `max_bom_rows`, `max_document_bytes`, `max_document_depth`, `max_part_folders`, `max_journal_entries` and `max_journal_bytes` are gone, and so is `EvidenceSettings` with its one field, `yaml_aliases`. The loader warns about each as a retired key and ignores it, and an `evidence` table that holds no key, whether that removed its last one or the file already had it empty, is dropped, so an older file still loads, but it no longer validates against the schema. Migration note: remove those keys, and the `evidence` table, from the file. Version `0.8.0` removes `max_git_file_bytes` from the `storage` table's `StorageSettings`, so it is a breaking change, announced by a minor version before the first release: storage reads the current branch through `git symbolic-ref` and no longer reads git's files itself (spec 003, FR-023). The loader warns about the key as a retired key and ignores it, so an older file still loads, but it no longer validates against the schema. Migration note: remove the key from the `storage` table. Version `0.9.0` removes `max_occurrences`, `max_subassemblies`, `max_steps` and `max_retained_by_ids` from the `assembly` table's `AssemblySettings`, so it is a breaking change, announced by a minor version before the first release. `AssemblySettings` keeps only `max_depth`. The four counts are now fixed bounds at their old defaults: 5,000 occurrences, 1,000 subassemblies, 2,000 steps and 10,000 retained-by ids (ADR-0026; spec 006, FR-055). The loader warns about each as a retired key and ignores it, so an older file still loads, but it no longer validates against the schema. A record that relied on a raised value is now refused with `assembly.too_large`. Migration note: remove those four keys from the `assembly` table, and split an assembly that is past a fixed bound into subassemblies. Version `0.11.0` removes the `cel` table, so it is a breaking change, announced by a minor version before the first release: `cel/settings` 0.3.0 has no `CelLimits`, and `benchhand.toml` no longer composes any CEL setting. The loader warns with `settings.retired_key` about each of the eight `cel` keys (`max_source_bytes`, `max_artifact_bytes`, `max_json_depth`, `max_expression_depth`, `compile_timeout_seconds`, `max_output_bytes`, `max_error_bytes` and `max_authored_text_bytes`) and ignores it, and a `cel` table left empty after that is dropped, so an older file still loads, but it no longer validates against the schema. A `cel` table that holds any other key is refused as an unknown table. The fixed values are the old defaults, except that the rule-list source cap moves from 256 KiB to the shared 4 MiB text-read cap, as ADR-0026 (line 63) allows (see `cel/settings` 0.3.0). Migration note: remove the `cel` table from the file. Version `0.10.0` removes `budget_bytes` and `lock_wait_ms` from the `audit` table's `AuditSettings` (`tool/audit` 0.2.0), so it is a breaking change, announced by a minor version before the first release. `AuditSettings` keeps `retention_days` and `rotate_bytes`. The audit folder has no byte budget, and an append takes its file lock without waiting (ADR-0026; spec 011, FR-068 and FR-071). The loader warns about each key as a retired key and ignores it, so an older file still loads, but it no longer validates against the schema. Migration note: remove `budget_bytes` and `lock_wait_ms` from the `audit` table. Version `0.12.0` removes the `doctor`, `setup` and `rules` tables and their models, `DoctorSettings`, `SetupSettings` and `RulesSettings`, so it is a breaking change, announced by a minor version before the first release. Six of the nine limits are now fixed constants in `benchhand_core.env.limits` at their old defaults (ADR-0024, amendment; ADR-0026; spec 009, FR-066, FR-068 and FR-077): `doctor.probe_timeout_s` 5 seconds, `doctor.probe_max_output_bytes` 64 KiB, `setup.download_timeout_s` 1,800 seconds, `setup.download_max_bytes` 2 GiB, `setup.extract_max_bytes` 8 GiB and `setup.extract_max_entries` 200,000. The three `rules.*` keys are retired with no constant, because the walk of `rules compile` has no entry, depth or list-count bound (FR-069). The loader warns with `settings.retired_key` about each of the nine keys and ignores it, and a `doctor`, `setup` or `rules` table left empty after that is dropped, so an older file still loads, but it no longer validates against the schema. A `doctor`, `setup` or `rules` table that holds any other key is refused as an unknown table. The limit registry no longer lists spec 009, so `benchhand config list` shows none of the nine, and `config get` and `config set` refuse their names. Migration note: remove the `doctor`, `setup` and `rules` tables from the file. The loader ignores a value they set and warns. A probe or a download that passes one of the six fixed bounds is refused at that bound. Version `0.13.0` removes `max_file_bytes`, `max_depth`, `max_activation_entries` and `settled_retention_days` from the `flow` table's `FlowSettings`, so it is a breaking change, announced by a minor version before the first release. `FlowSettings` keeps `max_issues`, `excerpt_max_chars`, `escalate_after_attempts` and `max_view_packets`. A flow, policy or contribution file is now read up to the fixed 4 MiB text-read cap, which record and CEL source reads also use. It may nest to the fixed YAML depth of 64 levels (ADR-0024, amendment; ADR-0026; spec 001, FR-063; security cut S23). The file cap rises from the old 1 MiB default to 4 MiB, so a file between the two that was refused before now loads. The depth keeps its old default. An activation list has no entry bound, and `flow.eval.limit_exceeded` is gone. `settled_retention_days` has no replacement, because the settled-commit folder it pruned is gone (spec 001, FR-061). The loader warns with `settings.retired_key` about each of the four keys and ignores it, so an older file still loads, but it no longer validates against the schema. The limit registry no longer lists the four, so `benchhand config list` shows none of them, and `config get` and `config set` refuse their names. Migration note: remove the four keys from the `flow` table. A file over 4 MiB or nested deeper than 64 levels is refused with `flow.load.limit_exceeded`. Version `0.14.0` removes the `storage` table and its model, `StorageSettings`, so it is a breaking change, announced by a minor version before the first release. Its last key, `max_path_bytes`, bounded the read of a state subfolder's `project` marker. That read now has a fixed bound of 4,097 bytes, one past Linux's `PATH_MAX` (ADR-0024, amendment; ADR-0026; spec 003, FR-042; security cut S18). The loader warns with `settings.retired_key` about `storage.max_path_bytes` and `storage.max_git_file_bytes` and ignores each, and a `storage` table left empty after that is dropped, so an older file still loads, but it no longer validates against the schema. A `storage` table that holds any other key is refused as an unknown table. The limit registry no longer lists spec 003, so `benchhand config list` shows no `storage` key, and `config get` and `config set` refuse its name. Migration note: remove the `storage` table from the file. Version `0.15.0` adds the optional `envelope` table, `envelope/envelope`'s `EnvelopeSettings` (spec 008, FR-048; research R19). The change is minor, because the table is optional. Migration note: none, because a `0.14.0` file that leaves it out gets the defaults. Version `0.17.0` adds the optional `yaml_max_bytes` to the `record` table's `RecordSettings`: the most bytes of one record YAML file that the host parses, default 1 MiB (1,048,576), minimum 1,024 (owner decision 2026-12-14; bead bhn-kbhak). It is a limit in the registry, which `benchhand_core.record.limits` fills, with the fixed 4 MiB text-read cap as its ceiling (ADR-0026). The change is minor, because the field is optional. Migration note: none, because a `0.16.0` file that leaves it out gets the default. Version `0.18.0` adds the optional `freecad` table (see Version bumps). Migration note: none. Version `0.19.0` adds the optional `server` table, `ServerSettings`, the MCP server's bounds (spec 014, FR-006, FR-026 and FR-038 to FR-040; bead bhn-mjk9u). `max_request_bytes` has default 2 MiB (2,097,152) and minimum 1 MiB. `max_in_flight_calls` has default 8. `max_waiting_calls` has default 64 and minimum 0. `shutdown_grace_s` has default 10. `roots_discovery_timeout_s` has default 2. Each other minimum is 1. The table is closed. Each field is a limit in the registry, which `benchhand_core.config.server_limits` fills. Each ceiling there is 16 times the default, except `max_in_flight_calls`'s, which states 64 in place of the derived 128. The schema holds no ceiling. The change is minor, because the table is optional. Migration note: none, because a `0.18.0` file that leaves it out gets the defaults. Version `0.20.0` adds the optional `kernel` table (see Version bumps). Migration note: none. Version `0.21.0` adds the optional `evidence` table (see Version bumps). Migration note: none. Version `0.22.0` changes the `$id` prefix (see Version bumps). Version `0.23.0` adds the `project`, `machines`, `source`, `build` and `git` tables and the `flow` table's `stage` (see Version bumps). Migration note: none. Version `0.24.0` adds the optional `drawing` table (see Version bumps). Migration note: none.
        """,
    },
    #{
      version: "0.27.1",
      note: """
        `config/benchhand.schema.json` 0.27.1 changes descriptions only (bead `bhn-8c6eo`): the `server` table and its `max_in_flight_calls` and `max_waiting_calls` fields say that 0.3.0 accepts and resolves both keys but enforces neither, because tool execution runs one call at a time and no call is refused for the waiting limit. No key, type, default or bound changes, so the patch version goes up. Migration note: none.
        `config/benchhand.schema.json` (version `0.27.1`) is provisional. It is the shape of `benchhand.toml`, the user's file and the project's (spec 009, FR-061 to FR-063). The object is closed: the contract refuses an unknown table or key. Version `0.1.0` holds no table yet. Each table is another spec's settings model, every table is optional, and each lands as an additive minor version: spec 011's `audit`, spec 004's `jobs` and spec 010's `providers`. Migration note: none, because no `benchhand.toml` existed before this contract. Version `0.2.0` adds the optional `providers` table, a `$ref` to `provider/settings`'s `ProviderSettings` with no field copied (spec 009, FR-062; spec 010, FR-044). Its `manifests` items are a relative path or a `PinnedManifest`. The project authority rule is the loader's, not the schema's (FR-061). A location that only a project's file names, a pin included, is refused with `settings.provider_unauthorized` and never handed to discovery. A location in the user's file is handed over only once it resolves under its root. The change is minor, because the new table is optional. Migration note: none, because a `0.1.0` file holds no table. Version `0.3.0` adds the optional `doctor`, `setup` and `rules` tables, spec 009's own settings, in one bump (FR-062, FR-077). `DoctorSettings` holds `probe_timeout_s` and `probe_max_output_bytes` (FR-066). `SetupSettings` holds `download_timeout_s`, `download_max_bytes`, `extract_max_bytes` and `extract_max_entries` (FR-068). `RulesSettings` holds `max_walk_entries`, `max_walk_depth` and `max_lists` (FR-069). Each field is an integer of at least 1, with the default of research R16, and each table is closed. The nine fields are limits in the registry, which `benchhand_core.env.limits` fills. Each ceiling there is derived: 16 times the default, or 256 for the walk depth. The schema holds no ceiling. The change is minor, because the three tables are optional. Migration note: none, because a `0.2.0` file holds none of these tables. Version `0.4.0` adds the optional `audit` table, a `$ref` to `tool/audit`'s `AuditSettings` with no field copied (spec 009, FR-062; spec 011, FR-047 and FR-071). Its default stays spec 011's: `retention_days` is 30. The change is minor, because the table is optional. Migration note: none, because a `0.3.0` file holds no `audit` table. Version `0.5.0` adds two optional fields to the `record` table's `RecordSettings`, the bounds of one record transaction's journal (spec 005, FR-081). `max_journal_entries` is the most files one journal may hold, default 10,000. `max_journal_bytes` is the most bytes it may hold, its manifest and every earlier file, default 64 MiB (67,108,864). Each is an integer of at least 1, like its neighbours in `RecordSettings`, and the schema holds no ceiling. Both are limits in the registry, which `benchhand_core.record.limits` fills. Each ceiling there is derived as 16 times the default, and a project may only lower the value (spec 009, FR-074). The same version also adds the optional `max_git_file_bytes` to the `storage` table's `StorageSettings` (spec 003, FR-023, research R8). It caps the bytes of each git metadata file that storage reads to find the current branch: the `.git` file and its gitdir target's `HEAD`, `commondir` and `gitdir`. Its default is 64 KiB (65,536). It is a limit in the registry, with a ceiling of 16 times the default, and a project may only lower it. The change is minor, because all three fields are optional. Migration note: none, because a `0.4.0` file that leaves them out gets the defaults. Version `0.6.0` narrows the `jobs` table, so it is a breaking change, announced by a minor version before the first release. The table is `jobs/job` 3.0.0's `JobSettings`, which no longer holds `max_arguments_bytes` or `result_max_bytes`, so the schema refuses a `0.5.0` file that sets either one. The loader still warns about each as a retired key and ignores it, so a file loads, but it no longer validates against the schema. The version also rewrites each table's descriptions: its limits follow plain precedence within their range (ADR-0026), in place of the rule that a project may lower a limit and raise only some. Migration note: remove both keys from the `jobs` table. Version `0.7.0` narrows the `record` table and removes the `evidence` table, so it is a breaking change, announced by a minor version before the first release. `RecordSettings` keeps only `quote_max_chars`: the read bounds of a record file are fixed (ADR-0026), so `max_matrix_bytes`, `max_matrix_rows`, `max_bom_bytes`, `max_bom_rows`, `max_document_bytes`, `max_document_depth`, `max_part_folders`, `max_journal_entries` and `max_journal_bytes` are gone, and so is `EvidenceSettings` with its one field, `yaml_aliases`. The loader warns about each as a retired key and ignores it, and an `evidence` table that holds no key, whether that removed its last one or the file already had it empty, is dropped, so an older file still loads, but it no longer validates against the schema. Migration note: remove those keys, and the `evidence` table, from the file. Version `0.8.0` removes `max_git_file_bytes` from the `storage` table's `StorageSettings`, so it is a breaking change, announced by a minor version before the first release: storage reads the current branch through `git symbolic-ref` and no longer reads git's files itself (spec 003, FR-023). The loader warns about the key as a retired key and ignores it, so an older file still loads, but it no longer validates against the schema. Migration note: remove the key from the `storage` table. Version `0.9.0` removes `max_occurrences`, `max_subassemblies`, `max_steps` and `max_retained_by_ids` from the `assembly` table's `AssemblySettings`, so it is a breaking change, announced by a minor version before the first release. `AssemblySettings` keeps only `max_depth`. The four counts are now fixed bounds at their old defaults: 5,000 occurrences, 1,000 subassemblies, 2,000 steps and 10,000 retained-by ids (ADR-0026; spec 006, FR-055). The loader warns about each as a retired key and ignores it, so an older file still loads, but it no longer validates against the schema. A record that relied on a raised value is now refused with `assembly.too_large`. Migration note: remove those four keys from the `assembly` table, and split an assembly that is past a fixed bound into subassemblies. Version `0.11.0` removes the `cel` table, so it is a breaking change, announced by a minor version before the first release: `cel/settings` 0.3.0 has no `CelLimits`, and `benchhand.toml` no longer composes any CEL setting. The loader warns with `settings.retired_key` about each of the eight `cel` keys (`max_source_bytes`, `max_artifact_bytes`, `max_json_depth`, `max_expression_depth`, `compile_timeout_seconds`, `max_output_bytes`, `max_error_bytes` and `max_authored_text_bytes`) and ignores it, and a `cel` table left empty after that is dropped, so an older file still loads, but it no longer validates against the schema. A `cel` table that holds any other key is refused as an unknown table. The fixed values are the old defaults, except that the rule-list source cap moves from 256 KiB to the shared 4 MiB text-read cap, as ADR-0026 (line 63) allows (see `cel/settings` 0.3.0). Migration note: remove the `cel` table from the file. Version `0.10.0` removes `budget_bytes` and `lock_wait_ms` from the `audit` table's `AuditSettings` (`tool/audit` 0.2.0), so it is a breaking change, announced by a minor version before the first release. `AuditSettings` keeps `retention_days` and `rotate_bytes`. The audit folder has no byte budget, and an append takes its file lock without waiting (ADR-0026; spec 011, FR-068 and FR-071). The loader warns about each key as a retired key and ignores it, so an older file still loads, but it no longer validates against the schema. Migration note: remove `budget_bytes` and `lock_wait_ms` from the `audit` table. Version `0.12.0` removes the `doctor`, `setup` and `rules` tables and their models, `DoctorSettings`, `SetupSettings` and `RulesSettings`, so it is a breaking change, announced by a minor version before the first release. Six of the nine limits are now fixed constants in `benchhand_core.env.limits` at their old defaults (ADR-0024, amendment; ADR-0026; spec 009, FR-066, FR-068 and FR-077): `doctor.probe_timeout_s` 5 seconds, `doctor.probe_max_output_bytes` 64 KiB, `setup.download_timeout_s` 1,800 seconds, `setup.download_max_bytes` 2 GiB, `setup.extract_max_bytes` 8 GiB and `setup.extract_max_entries` 200,000. The three `rules.*` keys are retired with no constant, because the walk of `rules compile` has no entry, depth or list-count bound (FR-069). The loader warns with `settings.retired_key` about each of the nine keys and ignores it, and a `doctor`, `setup` or `rules` table left empty after that is dropped, so an older file still loads, but it no longer validates against the schema. A `doctor`, `setup` or `rules` table that holds any other key is refused as an unknown table. The limit registry no longer lists spec 009, so `benchhand config list` shows none of the nine, and `config get` and `config set` refuse their names. Migration note: remove the `doctor`, `setup` and `rules` tables from the file. The loader ignores a value they set and warns. A probe or a download that passes one of the six fixed bounds is refused at that bound. Version `0.13.0` removes `max_file_bytes`, `max_depth`, `max_activation_entries` and `settled_retention_days` from the `flow` table's `FlowSettings`, so it is a breaking change, announced by a minor version before the first release. `FlowSettings` keeps `max_issues`, `excerpt_max_chars`, `escalate_after_attempts` and `max_view_packets`. A flow, policy or contribution file is now read up to the fixed 4 MiB text-read cap, which record and CEL source reads also use. It may nest to the fixed YAML depth of 64 levels (ADR-0024, amendment; ADR-0026; spec 001, FR-063; security cut S23). The file cap rises from the old 1 MiB default to 4 MiB, so a file between the two that was refused before now loads. The depth keeps its old default. An activation list has no entry bound, and `flow.eval.limit_exceeded` is gone. `settled_retention_days` has no replacement, because the settled-commit folder it pruned is gone (spec 001, FR-061). The loader warns with `settings.retired_key` about each of the four keys and ignores it, so an older file still loads, but it no longer validates against the schema. The limit registry no longer lists the four, so `benchhand config list` shows none of them, and `config get` and `config set` refuse their names. Migration note: remove the four keys from the `flow` table. A file over 4 MiB or nested deeper than 64 levels is refused with `flow.load.limit_exceeded`. Version `0.14.0` removes the `storage` table and its model, `StorageSettings`, so it is a breaking change, announced by a minor version before the first release. Its last key, `max_path_bytes`, bounded the read of a state subfolder's `project` marker. That read now has a fixed bound of 4,097 bytes, one past Linux's `PATH_MAX` (ADR-0024, amendment; ADR-0026; spec 003, FR-042; security cut S18). The loader warns with `settings.retired_key` about `storage.max_path_bytes` and `storage.max_git_file_bytes` and ignores each, and a `storage` table left empty after that is dropped, so an older file still loads, but it no longer validates against the schema. A `storage` table that holds any other key is refused as an unknown table. The limit registry no longer lists spec 003, so `benchhand config list` shows no `storage` key, and `config get` and `config set` refuse its name. Migration note: remove the `storage` table from the file. Version `0.15.0` adds the optional `envelope` table, `envelope/envelope`'s `EnvelopeSettings` (spec 008, FR-048; research R19). The change is minor, because the table is optional. Migration note: none, because a `0.14.0` file that leaves it out gets the defaults. Version `0.17.0` adds the optional `yaml_max_bytes` to the `record` table's `RecordSettings`: the most bytes of one record YAML file that the host parses, default 1 MiB (1,048,576), minimum 1,024 (owner decision 2026-12-14; bead bhn-kbhak). It is a limit in the registry, which `benchhand_core.record.limits` fills, with the fixed 4 MiB text-read cap as its ceiling (ADR-0026). The change is minor, because the field is optional. Migration note: none, because a `0.16.0` file that leaves it out gets the default. Version `0.18.0` adds the optional `freecad` table (see Version bumps). Migration note: none. Version `0.19.0` adds the optional `server` table, `ServerSettings`, the MCP server's bounds (spec 014, FR-006, FR-026 and FR-038 to FR-040; bead bhn-mjk9u). `max_request_bytes` has default 2 MiB (2,097,152) and minimum 1 MiB. `max_in_flight_calls` has default 8. `max_waiting_calls` has default 64 and minimum 0. `shutdown_grace_s` has default 10. `roots_discovery_timeout_s` has default 2. Each other minimum is 1. The table is closed. Each field is a limit in the registry, which `benchhand_core.config.server_limits` fills. Each ceiling there is 16 times the default, except `max_in_flight_calls`'s, which states 64 in place of the derived 128. The schema holds no ceiling. The change is minor, because the table is optional. Migration note: none, because a `0.18.0` file that leaves it out gets the defaults. Version `0.20.0` adds the optional `kernel` table (see Version bumps). Migration note: none. Version `0.21.0` adds the optional `evidence` table (see Version bumps). Migration note: none. Version `0.22.0` changes the `$id` prefix (see Version bumps). Version `0.23.0` adds the `project`, `machines`, `source`, `build` and `git` tables and the `flow` table's `stage` (see Version bumps). Migration note: none. Version `0.24.0` adds the optional `drawing` table (see Version bumps). Migration note: none.
        """,
    },
    #{
      version: "0.27.0",
      note: """
        `config/benchhand.schema.json` 0.27.0 removes the `record` table and its model, `RecordSettings`, so it is a breaking change, announced by a minor version before the first release (M5.7 slice f3, bead `bhn-dvcjf.7.2`; bead `bhn-isx4j`). Nothing read either of its two keys: `yaml_max_bytes` bounded the record store's YAML reads, and that store is gone, and `quote_max_chars` lost its last reader in M5.7 slice f2. A violation's quote is cut at the fixed 120 characters that were its default (`benchhand_contracts.validation.QUOTE_MAX_CHARS`). `benchhand config list` showed both as in force, and `config set` took a value for each that did nothing. The loader warns with `settings.retired_key` about `record.yaml_max_bytes` and `record.quote_max_chars` and ignores each, and a `record` table left empty after that is dropped, so an older file still loads, but it no longer validates against the schema. A `record` table that holds any other key is refused as an unknown table. The limit registry no longer lists the two, so `config get` and `config set` refuse their names. Migration note: remove the `record` table from the file; a file that keeps it still loads, with the warning.
        """,
    },
    #{
      version: "0.26.0",
      note: """
        `config/benchhand.schema.json` 0.26.0 returns `diff_time_budget_s` and `diff_reply_headroom_s` to the `kernel` table, through its `$ref` to `KernelSettings` (`kernel/settings` 0.5.0; bead `bhn-hdcaj.4`, M4.4): `model.diff` reads both again, so the retirement of 0.25.0 is undone for these two keys and stands for `escalate_after_attempts` and `max_view_packets`. Both are optional, so the change is additive and the minor version goes up. The loader no longer warns `settings.retired_key` for either key. Migration note: none, because a `0.25.0` file that leaves them out gets the defaults, and a file that kept them loads without the warning.
        """,
    },
    #{
      version: "0.25.0",
      note: """
        `config/benchhand.schema.json` 0.25.0 removes `escalate_after_attempts` and `max_view_packets` from the `flow` table's `FlowSettings`, and, through the `kernel` table's `$ref`, `diff_time_budget_s` and `diff_reply_headroom_s` from `KernelSettings` (`kernel/settings` 0.4.0; bead `bhn-04j49`; the limits re-measure of bead `bhn-3muc.1`). Nothing read any of the four: Benchhand counts no attempts across versions, so no finding escalates by count (spec 001, FR-070), no issue view holds packets, and `model.diff` isn't built. `benchhand config set` took a value for each and did nothing. The loader warns `settings.retired_key` for each and drops it, so an older file keeps loading, and a key returns as a setting when the code that reads it lands. Migration note: delete the four keys from `[flow]` and `[kernel]`; a file that keeps them still loads, with the warning.
        """,
    },
    #{
      version: "0.24.0",
      note: """
        `config/benchhand.schema.json` 0.24.0 adds the optional `drawing` table, `project/drawing`'s `ProjectProductDrawing`: the product's part-sheet defaults, its `definition`, `projection`, `standards`, `default_sheet`, `tolerance_policies` and `general_tolerance_policy`, as the record's `product_drawing` has them (design-v8.7 §10 Part sheets; M4.11, bead `bhn-hdcaj.11`). The change is additive, so the minor version goes up. Migration note: none, because a `0.23.0` file holds no `drawing` table.\n
        """,
    },
    #{
      version: "0.23.0",
      note: """
        `config/benchhand.schema.json` 0.23.0 adds the tables of a v8 project's `benchhand.toml` (design-v8.3 §§1, 2, 4 and 12; bead `bhn-yxm1r.3`), each optional. `project` holds `id`, a ULID that `project.open(init=true)` writes, `units`, `mm` only and the default, and the identity fields `title`, `maker`, `contact` and `licensor`, display text that may be blank. `machines` maps a process id to the machine id it uses. `source` holds the globs `extra` and `no_redistribute`, and `build` holds `kernel` and `inputs`, a map of input name to file. Each path and glob is relative to the project folder: it can't be absolute, hold a `.` or `..` segment, or hold a character that a portable name refuses (`<>:"|?*\\`, NUL and the other controls), so it can't name a URL or leave the project; a glob may hold `*` and `?`. `git` holds `branch` (`ask`, `always` or `never`) and `tag_prefix` (default `v`, no `/`). The `flow` table gains `stage`, the project's current flow stage, which isn't a limit. `[store]` and `[retention]`, which the design names without fields, aren't added yet. The change is minor, because every table and field is optional. Migration note: none, because a `0.22.0` file holds none of them.
        """,
    },
    #{
      version: "0.22.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `config/benchhand.schema.json` moves from 0.21.0 to 0.22.0.
        """,
    },
    #{
      version: "0.21.0",
      note: """
        `config/benchhand.schema.json` 0.21.0 adds the optional `evidence` table, `EvidenceSettings`: the job threshold of `evidence.assess` (spec 007, FR-044; research R16; bead `bhn-w38s`). It holds `job_threshold_packets` (default 200) and `job_threshold_bytes` (default 256 MiB, 268,435,456), each an integer of at least 1. Over either, the assessment runs as a job and the call answers `pending`. They are limits in the registry, `evidence.job_threshold_packets` and `evidence.job_threshold_bytes`, which `benchhand_core.record.limits` fills. Each ceiling is 16 times its default: 3,200 and 4 GiB. The table's name is the one 0.7.0 removed: its retired key `yaml_aliases` still warns with `settings.retired_key` and is ignored, so a file that sets it keeps loading. The change is additive, so the minor version goes up. Migration note: none, because a `0.20.0` file holds no `evidence` table, or only the retired key.
        """,
    },
    #{
      version: "0.20.0",
      note: """
        `config/benchhand.schema.json` 0.20.0 adds the optional `kernel` table, a `$ref` to `kernel/settings`' `KernelSettings` with no field copied: the build kernel's worker count and diff time budget (spec 016, FR-018, FR-040 and FR-051; research R11; spec 009, FR-062; bead `bhn-gykz4`). It holds `build_workers` (default 4), `diff_time_budget_s` (default 30) and `diff_reply_headroom_s` (default 5), each an integer of at least 1. They are limits in the registry, which `benchhand_core.kernel.limits` fills. Each ceiling is 16 times its default: 64, 480 and 80. The fixed caps of spec 016 FR-066 to FR-070 are module constants, so the table has no key for them (ADR-0026). The change is additive, so the minor version goes up. Migration note: none, because a `0.19.0` file holds no `kernel` table.
        """,
    },
    #{
      version: "0.19.0",
      note: """
        `config/benchhand.schema.json` 0.19.0 adds the optional `server` table, `ServerSettings`: the MCP server's request, concurrency, shutdown and root-discovery bounds (spec 014, FR-006, FR-026 and FR-038 to FR-040; bead `bhn-mjk9u`). It holds `max_request_bytes` (default 2 MiB, minimum 1 MiB), `max_in_flight_calls` (default 8), `max_waiting_calls` (default 64, minimum 0), `shutdown_grace_s` (default 10) and `roots_discovery_timeout_s` (default 2), each other minimum 1. They are limits in the registry, which `benchhand_core.config.server_limits` fills. The change is additive, so the minor version goes up. Migration note: none, because a `0.18.0` file holds no `server` table.
        """,
    },
    #{
      version: "0.18.0",
      note: """
        `config/benchhand.schema.json` 0.18.0 adds the optional `freecad` table, `FreecadSettings`: the waits of the FreeCAD runtime. Its sources are spec 015 FR-040, research R12, spec 009 FR-062, ADR-0024 decision 2 and bead `bhn-pcv2o`. It holds `version_read_timeout_s` (default 15), `probe_timeout_s` (default 120) and `addon_fetch_timeout_s` (default 600), each an integer of at least 1, in seconds. They are limits in the registry, which `benchhand_core.freecad.limits` fills. Each ceiling is 16 times its default: 240, 1,920 and 9,600. The addon fetch's byte cap is the fixed constant `ADDON_FETCH_MAX_BYTES` of 512 MiB (ADR-0026), so the table has no `addon_fetch_max_bytes`. That key never shipped, so nothing is retired. The change is additive, so the minor version goes up. Migration note: none, because a `0.17.0` file holds no `freecad` table.
        """,
    },
    #{
      version: "0.16.0",
      note: """
        `config/benchhand.schema.json` 0.16.0 carries the new `EnvelopeSettings` field in its bundled definitions. The change is additive, so the minor version goes up. Migration note: none.
        """,
    },
    #{
      version: "0.15.0",
      note: """
        `config/benchhand.schema.json` 0.15.0 adds the optional `envelope` table, a `$ref` to `EnvelopeSettings` with no field copied (spec 008, FR-048; spec 009, FR-062). A file without it gets the defaults. The change is additive, so the minor version goes up. Migration note: none.
        """,
    }
  ]
)
namespace Config.Benchhand;

/** Provisional: one benchhand.toml, the user's or the project's, and their merge. Every table is optional, and a missing table or file gives each owner's defaults. The object is closed, so an unknown table or key is refused */
@summary("BenchhandConfig")
@id("${ID_PREFIX}config/benchhand.schema.json")
@extension("x-version", "0.28.0")
@extension("x-status", "provisional")
model BenchhandConfig {
  /** The providers table, spec 010's provider settings: the manifests a file adds and the deadline overrides. A project's file may select among the providers the user's file authorized and lower their deadlines, but a manifest location it alone names stays unstarted until the user's file names it (spec 009, FR-061) */
  providers?: Provider.Settings.ProviderSettings;

  /** The flow table, the flow engine's bounds (spec 001, FR-063, FR-064, FR-067 and FR-070; research R19). The file-size and YAML-depth bounds of a flow file are fixed (ADR-0026) */
  flow?: FlowSettings;

  /** The jobs table, spec 004's job settings (spec 004, research R21) */
  jobs?: Jobs.Job.JobSettings;

  /** The assembly table, the bounds of the assembly rules (spec 006, FR-055; research R21) */
  assembly?: AssemblySettings;

  /** The evidence table, the job threshold of evidence.assess: over either bound the assessment runs as a job and the call answers pending (spec 007, FR-044; research R16) */
  evidence?: EvidenceSettings;

  /** The chain table, the bounds on a call's arguments (spec 011, FR-069; research R21) */
  chain?: ChainSettings;

  /** The audit table, spec 011's audit settings (spec 011, FR-047 and FR-071; research R21) */
  audit?: Tool.Audit.AuditSettings;

  /** The envelope table, the result bound and the limits of the saved results behind a retrieve handle (spec 008, FR-037 and FR-048; research R19) */
  envelope?: Envelope.Envelope.EnvelopeSettings;

  /** The server table, the MCP server's request, concurrency, shutdown and root-discovery bounds (spec 014, FR-006, FR-026, FR-038 to FR-040). In 0.3.0 the server accepts and resolves `max_in_flight_calls` and `max_waiting_calls`, but enforces neither: tool execution runs one call at a time, and no call is refused for the waiting limit */
  server?: ServerSettings;

  /** The freecad table, the waits of the FreeCAD runtime: the version read, the probe and an addon's fetch (spec 015, FR-040; research R12). The addon fetch's byte cap is fixed (ADR-0026) */
  freecad?: FreecadSettings;

  /** The kernel table, the build kernel's worker count and diff time budget (spec 016, FR-018, FR-040 and FR-051; research R11; spec 009, FR-062). The caps of FR-066 to FR-070 are fixed (ADR-0026) */
  kernel?: Kernel.Settings.KernelSettings;

  /** The project table of a project's benchhand.toml: its id and units, and the product identity the report shows (design-v8.3 §§1, 2) */
  project?: ProjectSettings;

  /** The machines table: the machine id each process uses, one per process, such as fdm = "h2d" (design-v8.3 §7) */
  @extension("propertyNames", #{ pattern: "^[a-z][a-z0-9_]*$" })
  machines?: Record<MachineId>;

  /** The source table: what a version captures beyond the authored files, and what the handover zip leaves out (design-v8.3 §§1, 10) */
  source?: SourceSettings;

  /** The build table: the default kernel, and the input files a model opens while it builds (design-v8.3 §§1, 2) */
  build?: BuildSettings;

  /** The git table: whether a named save moves the branch, and the prefix of version tags (design-v8.3 §§1, 4, 12) */
  git?: GitSettings;

  /** The drawing table: the product's part-sheet defaults, its projection, standards, default sheet sizes and tolerance policies (design-v8.7 §10 Part sheets) */
  drawing?: Project.Drawing.ProjectProductDrawing;
}

/** A machine id of the machine library or the project's machines.toml */
@pattern("^[a-z0-9][a-z0-9_-]*$")
scalar MachineId extends string;

/** A file path relative to the project folder, with / separators: not absolute, no . or .. segment, and none of the characters a portable name refuses (<>:"|?*\\, NUL and control characters), so it can't name a URL or leave the project (design-v8.3 §1) */
@pattern("^[^/\\\\:<>\"|?*\\u0000-\\u001f][^\\\\:<>\"|?*\\u0000-\\u001f]*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ProjectRelativePath extends string;

/** A glob relative to the project folder, such as jigs/**: the rules of ProjectRelativePath, with * and ? allowed */
@pattern("^[^/\\\\:<>\"|\\u0000-\\u001f][^\\\\:<>\"|\\u0000-\\u001f]*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ProjectGlob extends string;

/** The project table of benchhand.toml. project.open(init=true) writes id; a blank identity field counts as unknown, and the reader never gives a placeholder (design-v8.3 §§1, 2) */
model ProjectSettings {
  /** The project id, a ULID; it names the private refs and the lock, so renaming the folder keeps its history */
  @pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
  id?: string;

  /** The length unit of parameters and placements; v1 takes mm only */
  units?: ProjectUnits = "mm";

  /** The product's title */
  title?: string;

  /** Who makes the product */
  maker?: string;

  /** How to reach the maker */
  contact?: string;

  /** Who licenses the design */
  licensor?: string;
}

/** The source table of benchhand.toml (design-v8.3 §§1, 10) */
model SourceSettings {
  /** Globs of more files a version captures, beyond the authored files, lib/** and assets/** */
  @uniqueItems
  extra?: ProjectGlob[];

  /** Globs of source that is committed but left out of the handover zip */
  @uniqueItems
  no_redistribute?: ProjectGlob[];
}

/** The build table of benchhand.toml (design-v8.3 §§1, 2) */
model BuildSettings {
  /** The kernel a part builds on when its part.toml names none */
  @pattern("^[a-z][a-z0-9_-]*$")
  kernel?: string;

  /** The files a model opens while it builds, by input name. Each is source; a part binds a model parameter to one in its [inputs] table, and the build hands the kernel a staged copy */
  @extension("propertyNames", #{ pattern: "^[A-Za-z_][A-Za-z0-9_-]*$" })
  inputs?: Record<ProjectRelativePath>;
}

/** The git table of benchhand.toml (design-v8.3 §§1, 4, 12) */
model GitSettings {
  /** Whether a named save moves the checked-out branch: ask once, always, or never (tag only). A repo benchhand creates gets always */
  branch?: GitBranchMode;

  /** The prefix of version tags, <prefix><semver>; it holds no /, and is fixed after the first version. A tag is at most 250 bytes, since git writes it through <tag>.lock in a file name of 255, and a version name takes up to 32 characters, so the prefix takes 218 */
  @maxLength(218)
  @pattern("^[A-Za-z0-9._-]+$")
  tag_prefix?: string = "v";
}

/** The flow table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 001, research R19) */
model FlowSettings {
  /** The most issues one load reports before it counts the rest (spec 001, FR-063) */
  @minValue(1)
  max_issues?: integer = 100;

  /** The most characters of a finding's excerpt (spec 001, FR-064) */
  @minValue(1)
  excerpt_max_chars?: integer = 200;

  /** The project's current stage in its flow.toml, which flow.advance and flow.loop_back write; omitted, the first stage. It is not a limit (design-v8.3 §5 Flow graph) */
  @pattern("^[a-z][a-z0-9_]*$")
  stage?: string;
}

/** The assembly table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 006, research R21) */
model AssemblySettings {
  /** How many levels of subassemblies one assembly may nest (spec 006, FR-055) */
  @minValue(1)
  max_depth?: integer = 32;
}

/** The evidence table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 007, research R16) */
model EvidenceSettings {
  /** The most packets a version manifest may list as carried before evidence.assess runs as a job (spec 007, FR-044) */
  @minValue(1)
  job_threshold_packets?: integer = 200;

  /** The most bytes of the files a version manifest and its carried check bundles' manifests list before evidence.assess runs as a job (spec 007, FR-044) */
  @minValue(1)
  job_threshold_bytes?: integer = 268435456;
}

/** The chain table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 011, research R21) */
model ChainSettings {
  /** The largest arguments of one call, in bytes (spec 011, FR-069) */
  @minValue(1)
  max_arguments_bytes?: integer = 1048576;

  /** How many levels the arguments of one call may nest (spec 011, FR-069) */
  @minValue(1)
  max_arguments_depth?: integer = 64;
}

/** The server table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 014, FR-040) */
model ServerSettings {
  /** The largest request the server reads, in bytes. At start it must be at least the argument bound the chain enforces plus 64 KiB (spec 014, FR-038) */
  @minValue(1048576)
  max_request_bytes?: integer = 2097152;

  /** The most calls that run at once (spec 014, FR-039). Resolved, but 0.3.0 doesn't enforce it: tool execution runs one call at a time */
  @minValue(1)
  max_in_flight_calls?: integer = 8;

  /** The most calls that wait for a free slot; a call past it is refused (spec 014, FR-039). Resolved, but 0.3.0 doesn't enforce it: no call is refused for it */
  @minValue(0)
  max_waiting_calls?: integer = 64;

  /** How many seconds the server lets running calls finish after the first end signal (spec 014, FR-006) */
  @minValue(1)
  shutdown_grace_s?: integer = 10;

  /** How many seconds the server waits for the client's roots before it binds the working directory (spec 014, FR-026) */
  @minValue(1)
  roots_discovery_timeout_s?: integer = 2;
}

/** The freecad table of benchhand.toml. Each field is a limit in spec 009's limit registry, which holds its ceiling; each layer overrides the ones below it within that range (ADR-0026; spec 015, FR-040; research R12) */
model FreecadSettings {
  /** How long reading a FreeCAD candidate's version may take, in seconds (spec 015, FR-007) */
  @minValue(1)
  version_read_timeout_s?: integer = 15;

  /** How long the FreeCAD probe may take, in seconds (spec 015, FR-036 to FR-038) */
  @minValue(1)
  probe_timeout_s?: integer = 120;

  /** How long fetching one addon's commit archive may take, in seconds (spec 015, FR-021) */
  @minValue(1)
  addon_fetch_timeout_s?: integer = 600;
}

/** The length unit of a project's parameters and placements; v1 takes mm only */
union ProjectUnits {
  "mm",
}

/** Whether a named save moves the checked-out branch: ask once, always, or never */
union GitBranchMode {
  "ask",
  "always",
  "never",
}

@@example(BenchhandConfig, #{});
@@example(
  BenchhandConfig,
  #{
    providers: #{
      manifests: #[
        "providers/kernel-local/benchhand-provider.toml",
        #{
          path: "/home/dev/providers/solver-casadi/benchhand-provider.toml",
          sha256: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
        }
      ],
      timeouts: #{ `solver/solve`: 1800 },
    },
    flow: #{ max_issues: 50, excerpt_max_chars: 400 },
    audit: #{ retention_days: 60 },
    server: #{ max_in_flight_calls: 4, shutdown_grace_s: 30 },
    freecad: #{ probe_timeout_s: 300 },
    kernel: #{
      build_workers: 8,
      diff_time_budget_s: 60,
      source_max_files: 2048,
    },
  }
);
