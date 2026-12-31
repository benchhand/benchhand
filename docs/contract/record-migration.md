# Record migration: prototype record version 2 to record version 3

Status: history. The migrate code is deleted (see the first amendment below), and nothing in a release reads, refuses or converts a prototype record by these rules. The page records the list of changes the migrate service's dry run reported; its apply was deprecated ([Dry run and apply](#dry-run-and-apply)). Schemas: [`contracts/record/`](../../contracts/record/). Decisions: [ADR-0012](../adr/0012-python-host-rewrite.md), [ADR-0017](../adr/0017-contracts.md).

**Amended 2026-12-30 (M5.7 slice (d), bead bhn-dvcjf.7): the code is deleted.** `benchhand_core.record.migrate` is gone, and an import-linter contract keeps anything from importing it again. This page records what it did. The YAML text editor its rules shared is `benchhand_core.record.yaml_edit` now, for the profile recorder. The tests take the reference records' last conversion frozen (`packages/benchhand-core/tests/record_support.py`).

**Amended 2026-12-21 (owner, bead bhn-g4zs0): the command and the flag are removed, the code is kept.** `benchhand record migrate` and the `record-migration` flag are gone from the CLI, the shipped flags and `docs/cli.md`. The evidence reader no longer upgrades a prototype snapshot or packet in memory: a version sealed at record_version 1 or 2 is refused with `evidence.prototype_sealed` (an approval on it then names `approval.evidence_unavailable`), and a carried packet of that form with `packet.unupgradable`. `benchhand_core.record.migrate`, with its rules and `migrate.sealed`, stays importable and runs through the Python API, but no command, tool or read path reaches it, so the text below describes code kept for a later use, not a surface. The owner: "delete the command, but keep its code without exposing it to users as we may want to use it in the future", and "we don't have any prototypes".

**Not offered at the first release.** Prototype record v2 exists only inside the benchhand repositories, so the owner decided on 2026-11-27 that the first release offers no migration. The code stays, behind the feature flag `record-migration`, which is off by default:

- With the flag off, `benchhand record migrate` reads nothing. It prints the finding `feature.disabled` and exits 1. Its help marks it experimental.
- No MCP tool replaces it: the catalogue drops the tool `record.migrate`.
- The evidence reader's in-memory upgrade of sealed history uses the same rules, and the flag doesn't gate it ([How the service edits](#how-the-service-edits)).

To turn the flag on in a checkout, set `flags.record-migration.defaultVariant` to `"on"` in `packages/benchhand/src/benchhand/flags.yaml`. Then run `uv run benchhand record migrate` from that checkout. The flag's definition, with its owner and removal date, is in `packages/benchhand/src/benchhand/flags.py`.

The record service read `record_version: 3` only. It refused any other value, or a missing one, with the finding `record.version_unsupported` (a code the v8 release no longer has), and it changed nothing. The migrate service, `benchhand_core.record.migrate`, accepted two sources: prototype record version 2, and the record version 1 of prototype PR #319, which is the same format. This page lists every difference between those sources and record version 3, and the rule that applies each one ([Migrate rules](#migrate-rules)).

## Renames

| Document | Prototype (v2) | Record v3 |
|---|---|---|
| `hw/product.yaml` | `record_version: 2` | `record_version: 3` |
| `hw/interfaces.yaml`, each `limits.heat_set[]` entry | `hole_d` | `hole_diameter_mm` |
| | `hole_tol` | `hole_deviation_mm` |
| | `depth_min` | `min_depth_mm` |
| `hw/bom.csv` columns | `specification_ref` | `specification_reference` |
| | `specification_rev` | `specification_revision` |
| `hw/verification.csv` columns | `requirement_id` | `requirement` |
| `hw/manufacturing/evidence.yaml`, `entries[].configuration` | `part_rev` | `rev` |
| Every waiver (`evidence.yaml` entries, `findings.yaml` dispositions) | `expires` | `valid_until` |

## Removals

| Document | Removed | Notes |
|---|---|---|
| `hw/product.yaml` | `flow.profile.human_approval`, and its key in `flow.profile.asked` | `design/policy.yaml` now sets how each gate asks. A migrated record has no policy file, so every gate asks ([Decided defaults](#decided-defaults)). |

## New documents

- **`design/policy.yaml`** (`policy.schema.json`): `{policy_version: 1, default, gates}`. `default` is `ask`, `chat` or `auto`, and is `ask` when left out. `gates` maps a gate id (`^[a-z][a-z0-9_]*$`) to `{mode, decision}`. Any mode other than `ask` cites the decision that records it, and so does a `default` other than `ask`. A record without the file asks at every gate. The prototype has no counterpart, so migration writes no file.

## Decision record format

Prototype decisions are MADR 4.0.0 files. The front matter holds `status` (`proposed`, `accepted`, `rejected` or `deprecated`), `date`, `superseded-by`, an optional `gate: {from, to}`, `decision-makers`, `consulted` and `informed`. The body has required MADR sections. Record v3 keeps the file name `hw/decisions/DR-###-<slug>.md` and changes the rest (`decision.schema.json`):

- The front matter carries `id` (matching the file name), `title` (taken from the body's `# ` heading, which the body keeps), `date` and a discriminated `kind`.
- `kind: gate` records a flow gate: `status` is `approved`, `provisional` or `void`, plus `gate`, `stage` and optionally `version`, `evidence[]`, `supersedes[]` and `approval{channel, by, quote}`. `channel` is `app`, `form`, `chat` or `auto`. An approved gate carries `approval` unless the policy mode of its gate is `auto`. Validation checks this against `design/policy.yaml`.
- `kind: design` records a design decision: `status` is `proposed`, `accepted`, `rejected` or `superseded`. `superseded` is now stored, and it names its replacements in `superseded_by` (renamed from `superseded-by`). `decision-makers` becomes `decision_makers`. `consulted` and `informed` keep their names.
- The Markdown body stays as written. No section is required.
- A decision cited as the approval of a freeze (`flow.frozen.decision`), an engineering change (`flow.change.decision`) or the flow profile (`flow.profile.decision`) must be a gate with status `approved` or a design decision with status `accepted`.

Mapping: a MADR record with `superseded-by` becomes `kind: design, status: superseded`. Any other record becomes `kind: design` with the same status. A record with `gate: {from, to}` keeps it as `migrated_gate`, and a record with `status: deprecated` follows the [decided defaults](#decided-defaults). Name lists left empty (`consulted: []`) are removed, because record v3 states each list with at least one name.

## Hand edits the dry run asks for

The test project's record is ahead of the prototype at the pin (`docs/phases/phase-2-assembly-kinds.md`): it holds forms that no prototype commit has. Migrate is deprecated (owner answer 003-Q4), so no rule converts them. Each of these rules finds the form and refuses its file with one finding per item, at the item's pointer, with the hand edit in the finding's action. The file is not changed. Make the edit in `hw/`, then run the dry run again. Without these rules the same items surface as `record.schema` errors on the migrated copy, which name no fix.

| Finding | The form | The hand edit |
|---|---|---|
| `migrate.deprecated_status` | a decision with `status: deprecated` and no `superseded-by` | Set `status` to `accepted`, `rejected` or `superseded` with `superseded-by: [DR-###]`. |
| `migrate.fit_limits_mm` | `limits_mm: {hole, shaft, decision}` in a fit of `interfaces[].limits`: `press_fit`, `running_fit` or `locating_fit`. An extension field of `limits` is held as it is written, `limits_mm` included | Copy the hole and shaft limits and the decision id into the fit's `note`, then delete `limits_mm`. The finding's action gives the note to write: the fit's own note, `; ` and `limits_mm hole <low>/<high>, shaft <low>/<high> (<decision>)`. A sealed version's fit is read with that note, so the approval of a version built before the edit binds only when the fit now holds it. Record version 3 has a fit as an ISO 286 designation or plain `fit` text, and has no field for explicit limits. |
| `migrate.bench_sub_build` | a `bench` step with no `sub_build` that the row `assembly-bench-unit` doesn't convert: the file's other bench steps already have one, or the step opens no unit (it has no `id` or `part`) | Add `sub_build: <id>`, the id of the `subassemblies` entry the unit builds. Give the same `sub_build` to each later step that works on the unit, and set the `part` of the step that installs the finished unit to that id. The record validator then checks the unit (`assembly.sub_build_*`, `assembly.bench_misplaced`). |
| `migrate.place_interface_end` | a `place` step of the migrated record cites an `interface` with neither end at the placed occurrence. This also covers a step that places an ordinary part. For a unit, the placed occurrence is its base, the occurrence its bench step names. The old installer named the base, and `assembly-bench-unit` replaces that reference with the unit's id, so the validator judges the interface against the base | Cite the interface between the unit's base and the part it is placed on, or correct the ends of the cited interface in `interfaces.yaml`, or delete the step's `interface` and cite it on the step of the unit that works at it. |
| `migrate.sub_build_joint_end` | after `assembly-bench-unit`, a joining step that installs a unit has no `verify_joint`, or its `verify_joint` names a joint whose child isn't the unit's base | Add a joint to `joints` whose child is the unit's base, with the design's parent, axis, origin and limits, and set the step's `verify_joint` to its id; or set `verify_joint` to the record joint that already has the base as its child. |
| `migrate.retained_by_scalar` | `retained_by: <step id>` on a `place` step | Wrap the existing value in brackets, unchanged, so it becomes a list of one step id: `retained_by: [<the value>]`. A value written as a YAML block scalar (`>-` or `|`) can't be wrapped, so its finding says to replace the whole block scalar with its decoded string as a double-quoted flow scalar in brackets, `retained_by: ["<the decoded string>"]`, kept as it is and written with YAML escapes if needed. When the decoded string is not a valid step id (a `|` keeps its final line break), the finding says so; it never tells you to drop a character. Other kinds get no finding here. A `place` step that has no `retained_by` is not refused by this rule: the validator reports it as `assembly.place_unretained`, and its action says to list the retaining steps or record an open fact. |

A refusal does not stop the validation of the migrated copy, and the `migrate.unsupported_layout` refusal of `assembly-bench-unit` on the assembly is one of these: the second copy below holds the assembly as the hand edits would leave it, so its `assembly.place_unretained` findings are reported beside that refusal. A link, or a file the scan refuses, still ends the dry run before the copy. The dry run reports, in the same run, what the validator finds beside the refusals, and drops only the schema errors that a refusal names: the same file, the same place and the same violation. A fit's schema error names the fit, not its keys, so it is dropped only when `limits_mm` is the fit's one undeclared key. A deprecated decision's file, which is left as written, drops all of its own schema errors, and of the `decision.reference` findings for its id only those that find no readable record of it. An assembly with a bench step with no `sub_build` or a scalar `retained_by` doesn't read, so the validator never reaches its steps. A second copy holds the assembly as the hand edits would leave it, in memory only: each scalar a list of one id, each bench step in the sub-build of its id, and the step that installs its finished unit with that id as its part (the membership rule of `assembly-bench-sub-build`). Its `assembly.place_unretained` findings, by the validator's own unit and product-role rules, and the schema errors that the refused form masked are added. Nothing else of that copy is kept, since its sub-builds are placeholders. When that second copy can't be made or read, the dry run checks no place step of the assembly and says so with the info finding `migrate.placement_unchecked`, which gives the reason: the assembly holds a character that UTF-8 can't write (an escaped lone surrogate), or it still doesn't read once edited because of a schema error that no hand edit names. The findings of the first copy stay. Neither copy holds a symbolic link: a link under `hw/` to a file of the project is copied as a regular file with its target's bytes, so nothing the dry run writes reaches a file of the project, and a link that points to no file is refused (`migrate.unsupported_layout`). A copy that can't be made (no space, no permission) is the finding `migrate.copy_failed`, reported beside the refusals already known.

The bench form is the one exception to "no rule converts them": the row `assembly-bench-unit` ([Migrate rules](#migrate-rules)) converts each bench unit it can prove keeps the record, and refuses the rest with its own `migrate.sub_build_*` findings. A YAML layout it can't edit safely gets `migrate.unsupported_layout` instead: a merge key in a step, a bare carriage-return line break in a file it would edit, or a flow sequence it would change. `migrate.bench_sub_build` reports only the bench steps it leaves without a refusal.

The two unit-install findings are not rules of the table. A rule reads one file, and the interface's ends are in `interfaces.yaml`, while the joint a unit needs is a design fact that no rule invents. The dry run already validates the migrated copy, so it turns each `assembly.place_interface_end` and `assembly.sub_build_joint_end` of the copy's `assembly.yaml` into the `migrate.*` refusal above, at the same step pointer and subject, with the hand edit as its action (`record/migrate/unit_install.py`). The validator's own finding stays in `remaining`. A unit install the validator accepts gets no refusal, and the refusal clears when the hand edit makes it accept the step.

`instructions` on a step needs no edit: `record/assembly` 1.2.0 holds it on every kind. The `install` kind of prototype #334 and the other forms of the kinds design are not covered here: they surface as `record.schema` errors on the migrated copy, until a conversion row for them is built (bead `bhn-7w98`).

## Schema files

- The prototype's `manufacturing.schema.json` (the shared definitions) is now `common.schema.json`. The definitions that the product, drawing and assembly schemas each declared for themselves (`stage`, `decision`, `sha256`, `version`, `process` (now `primary_process`), `pn`, `semantic_id`, `occurrence_ref` and `vector`) live there once. `common.schema.json` adds `revision`, `project_path` and `gate_id`. These schema changes don't change any record document.
- Every schema's `$id` is `https://benchhand.dev/contracts/record/<name>.schema.json`, and each carries an `x-version`.
- Findings share one contract, `contracts/common/finding.schema.json`: `code`, `severity` (`error`, `warning` or `info`), `path`, `message`, and optionally `pointer`, `action` and `subject`.

## Migrate rules

The rules are a table, `RULES` in `packages/benchhand-core/src/benchhand_core/record/migrate/rules.py`. Each row is one prototype change. Each row runs on the files its glob names, in table order. Its fixture is `packages/benchhand-core/tests/record/migrate_fixtures/<id>/`: a `before/` tree, an `after/` tree, and `findings.txt` when the rule reports. A prototype change that lands after `release.toml` `reference_commit` is ported by adding one row and one fixture (ADR-0015). A rule changes nothing on its own output, and a test checks this for every row.

The prototype at `reference_commit` 412b5d9 reads `record_version: 2` only and has no migrate script: `skills/cad-record/scripts/migrate.py` was removed in a41f2955 (#65). The source column names the prototype commit that introduced the form each row rewrites.

| Id | Document | Changes | Source |
|---|---|---|---|
| `record-version` | `hw/product.yaml` | `record_version` 2 or 1 becomes 3 | b0bce410 |
| `human-approval` | `hw/product.yaml` | removes `flow.profile.human_approval` and its `asked` entry | 1903d0a0 (#307) |
| `heat-set-keys` | `hw/interfaces.yaml` | `hole_d`, `hole_tol`, `depth_min` in `interfaces[].limits.heat_set[]` | 164ab11c, b0bce410 |
| `bom-columns` | `hw/bom.csv` | `specification_ref`, `specification_rev` header cells | 164ab11c |
| `bom-number-spacing` | `hw/bom.csv` | strips the white space around a number in `level`, `qty` or `mass` | 164ab11c (`validate.py`) |
| `verification-column` | `hw/verification.csv` | `requirement_id` header cell | 164ab11c |
| `evidence-configuration-rev` | `hw/manufacturing/evidence.yaml` | `entries[].configuration.part_rev` | b0bce410 |
| `waiver-valid-until` | `evidence.yaml`, `findings.yaml` | a waiver's `expires` | b0bce410 |
| `fit-limits-mm` | `hw/interfaces.yaml` | refuses a fit's `limits_mm` key, one finding per fit; an extension field of `limits` is left as it is | the test project's patched plugin |
| `assembly-bench-unit` | `hw/assembly.yaml` | keys each bench unit to a record subassembly: `sub_build` on the bench step and every step of its unit, the install's `part` becomes the key | IR-005, the test project's local bench kind (no prototype commit) |
| `assembly-bench-sub-build` | `hw/assembly.yaml` | refuses a `bench` step with no `sub_build` that `assembly-bench-unit` leaves as it is, one finding per step; doesn't run on a file `assembly-bench-unit` refused | the test project |
| `assembly-place-retained-by` | `hw/assembly.yaml` | refuses a step whose `retained_by` is one step id, one finding per step | the test project |
| `decision-gate` | `hw/decisions/DR-*.md` | renames `gate: {from, to}` to `migrated_gate` and reports it; refuses a `gate` value the trace can't hold | 6575b883 (#318) |
| `decision-deprecated` | `hw/decisions/DR-*.md` | refuses `status: deprecated` without `superseded-by` | 1a7efb7e (#110) |
| `decision-front-matter` | `hw/decisions/DR-*.md` | adds `id`, `kind: design`, `title`; renames `decision-makers`, `superseded-by`; status `superseded` | 1a7efb7e (#110) |

**`assembly-bench-unit`** (IR-005, spec 006 FR-021, FR-023 and FR-024; the conversion that spec 006 FR-031 calls `assembly-bench-sub-build`) walks the steps in record order:

- A `bench` step opens a unit with its `part` as the base. A later step joins an open unit when its `into` is a member, or, with no `into`, when its `part` is. Its `part` then becomes a member.
- A step whose `part` is an open unit's base and whose `into` is outside the unit installs the unit and closes it. A unit installed into another open unit is refused with `migrate.sub_build_nested`.
- The unit's key is the bench step's id without `-bench`, then `-unit`. A one-letter tag that leads the id moves to the end, so `s-collar-bench` gives `collar-unit-s`. A subassembly that holds exactly the unit's members is used under its own id. Else a child subassembly with that key is written, with the base's subassembly as its parent. It takes the members from the subassemblies that list them, and a subassembly left with no member is refused with `migrate.unsupported_layout`.
- Every step of the unit gets `sub_build`, and the step that installs the unit takes the key as its `part`. The joints are not changed: a joining install's `verify_joint` and the joint's child, the base, stay as the record has them.
- `migrate.sub_build_id_taken`: the key is already another subassembly's or unit's. `migrate.sub_build_id_clash`: it is a step's or an occurrence's id. `migrate.sub_build_id_invalid`: it is not a lowercase name. A refusal changes nothing in the file.
- A bench step that already has `sub_build` is a converted unit and is left alone. A file where some bench steps have `sub_build` and others don't has been keyed partly by hand: the row leaves the whole file as it is, and `assembly-bench-sub-build` refuses each bench step that still has none. The splices are three: a key added after `kind` in a block or flow step, items removed from a block sequence, and items appended to the `subassemblies` block sequence. A flow sequence in `parts` or `occurrences` is refused with `migrate.unsupported_layout`. So is a file with a bench step whose root or step mapping has a merge key (`<<`), and a file with a bare carriage return (`\r` not followed by `\n`) as a line break, when the row has a unit to convert, before any splice. A file the row leaves as it is, because it has no unit to convert or it is keyed by hand, is not refused for a bare carriage return.

The prototype read BOM numbers with `int()` and `float()`, which accept surrounding white space. The record v3 reader stays strict, so `bom-number-spacing` strips the ASCII white space (space, tab, CR, LF, form feed, vertical tab) around a number in those cells, and nothing else. It reports one info finding per file, `migrate.csv_number_spacing`. `int()` and `float()` also read spellings record v3 doesn't, such as non-ASCII digits (`０`), digit grouping (`1_000`), `inf`, and padding with a no-break space. The migration doesn't rewrite these. It refuses the file with `migrate.csv_number_unreadable`, one finding per cell, naming the file, the row, the column and the value.

## Documented, not applied

These rules describe a future migration. No row of `RULES` holds them, and nothing applies them (owner answer 003-Q4).

| Document | Field | Future rule | Source |
|---|---|---|---|
| `product.yaml` | `flow.profile.storage_results_in_git` and `storage.results_in_git` | `true` becomes `storage.sealed_binaries: git`, and `false` becomes `storage.sealed_binaries: ignored` | spec 005, FR-087; spec 003, FR-028; ledger 003-M4 |

Since `record/product` 1.3.0 the booleans are optional and recording writes neither. A record that holds one still validates. The booleans leave the contract only in a `2.0.0` `record/product`, which spec 005 doesn't make.

## How the service edits

- **YAML** is edited in place at the character positions that PyYAML's composer reports. It is not dumped again, so comments, key order, quoting, flow or block style and line endings stay as written. ruamel.yaml round-trip was not used: it adds a dependency, and it re-flows the long flow mappings the prototype writes.
  - Flow mappings are edited too: flow-style decision front matter, a trailing comma, and several entries removed side by side. A removed entry takes its own separator with it. The comment after a kept entry stays.
  - The editor changes only a node it can locate by its own delimiter tokens: a plain or quoted scalar, or a flow mapping whose marks are its braces. It refuses anything else with `migrate.unsupported_layout`, naming the file, the pointer and the hand fix.
  - The refused layouts include a tagged flow mapping (`!!map {…}`), a tagged or anchored key, an anchor inside a removed value, and a key the mapping holds only through a merge key (`<<`).
  - An edit that would change an anchored node, a node reached through an alias, or a mapping with a merge key is refused the same way. Its fix is to write the node out in full. Each case has a fixture in `packages/benchhand-core/tests/record/migrate_layout_fixtures/`.
  - An edit that has a splice to make in a file with a line break written as a bare carriage return (`\r` not followed by `\n`) is refused the same way, before any splice, and the file is left as it was. A file that no rule changes is not refused for it, and keeps its bytes. YAML ends a line and a comment at a bare `\r`, but the splices find lines by `\n`. Its fix is to write the line breaks as `\n` or `\r\n`.
- **CSV** edits rename the header cells, or strip the ASCII white space around a number. Every other byte stays, the line endings included.
- **Decision files** have their front matter edited in place the same way. The Markdown body is not touched.
- A file that no rule changes keeps its bytes.
- **Sealed history** is never rewritten. `hw/versions/**`, `hw/checks/**` and `hw/releases/**` stay byte-identical, even where they hold v2 forms, because a digest or a seal states their bytes.
- **Sealed history is read through an in-memory upgrade.** The evidence reader (`benchhand_core.record.evidence.reader`) checks the seal on the bytes on disk first. It then upgrades what it reads of a built version that is still at record version 2 (or 1), and writes nothing back:
  - a snapshot document under `hw/versions/<V>/record/` runs through `RULES` (`migrate/sealed.py`, `rules.rewrite`), as `hw/<document>`, when its `product.yaml` is at a source version;
  - sealed history can't take a hand edit, so the read makes the one for `migrate.fit_limits_mm` first: each fit's `limits_mm` is read in its note, as that finding's action writes it. A `limits_mm` with another key, or a bound that is no pair of numbers, stays, and the rule refuses it. An extension field of `limits` is no fit, so it is read as the snapshot holds it;
  - a document a rule refuses leaves the snapshot unread. An approval that names the version is refused with `approval.evidence_unavailable`, followed by each refusing rule's own finding at its path under `hw/versions/<V>/record/` and its pointer, which names the upgrade gap. When no rule refused it (a rule couldn't parse it, or the upgraded document doesn't meet its contract), the typed read failure follows instead, at the same path. A new build is the way past it;
  - a packet, `hw/checks/<V>/<S>/result.json`, differs from its v3 form in `record_version` only, so it takes that one change. This is the archived design: it then had to meet the v3 `manufacturing-check-result` contract, which M5.7h removed ([archived history](versions/record/manufacturing-check-result.md)), and no shipped code reads a packet or checks it against a contract today;
  - a snapshot document with a bare carriage return line break (`\r` not followed by `\n`) that a rule has to edit, such as a `product.yaml` at `record_version: 2`, whose version the `record-version` rule rewrites, is refused with `migrate.unsupported_layout`, so the build's staleness is not computed (fail closed: it is documented, not worked around). The sealed bytes are not changed;
  - in that design, a packet that still broke the contract was the finding `packet.unupgradable`, and it counts as nothing, like a `packet.invalid` one. A snapshot that can't be upgraded leaves the build's staleness not computed;
  - the seals and the acceptance inventory keep covering the bytes on disk: the seal check, the packet's `manifest.json` and so the `evidence_sha256` of the inventory. A digest recorded for a v2 built version stays valid. `expected_sha256` hashes the expected obligations, not files, so it is the same for a v2 built version and its v3 twin.
- OS and tool junk is never read or rewritten. The junk set is `.DS_Store`, `._*`, `Thumbs.db`, `desktop.ini`, `__pycache__`, and editor swap and backup files. This rule is the reader's (`record/ignore.py`). The project ignore file of bead `benchhand-3fc` will replace it.
- **The scan** of `hw/` stops at the first directory it cannot list (`migrate.scan_failed`), so no subtree is silently left out. The scan lists names and link targets only. It records which files exist, not a snapshot of their contents. These are refused in the dry run before any file is read:
  - `hw/` itself being a symbolic link (`migrate.symlink_hw`), checked before anything is read;
  - `hw/product.yaml` being a symbolic link (`migrate.unsupported_layout`), checked with `lstat` before its record version is read;
  - a symbolic link under `hw/` whose target resolves outside the project (`migrate.symlink_outside`);
  - a symbolic link to a directory (`migrate.unsupported_layout`), so that no link nested under one goes unchecked.

  A link to a file inside the project is read, but a rule never changes a link (`migrate.unsupported_layout`).

## Dry run and apply

**Migrate is deprecated** (spec 003, FR-002, owner answer 003-Q4). No benchhand code path writes under `hw/`, and migrate puts nothing in `design/`. Its rules and its dry run stay, because the evidence reader's in-memory upgrade of sealed history uses the same rules.

**Dry run** is the only form that runs. It writes nothing under the project. It returns each file change (the rules applied, and a unified diff), the rules' findings, and the validation findings of the migrated record. It validates a real copy of the migrated record, made in a new temporary directory without sealed history: the copy's record folder is `design/`, as the future apply's would be. It then checks that the copy holds every file it read (`migrate.scan_incomplete`). The copy resolves each file inside the project as the record reader does (`record.path_refused`), holds a link's file rather than the link, and holds at most 512 MiB in all, the bytes the rules rewrote included (`migrate.copy_too_large`). It copies every file under `hw/` outside sealed history whole and counts it, with one exception: a regular file over 1 MiB in a folder on the allow-list below is held as an empty file of the same name, after the copy opens it, so it takes no bytes. Every document the validator opens (the YAML and CSV documents, each `parts/*/part.yaml`, each guideline and each decision `decisions/DR-*.md`), every file below `parts/*/sources/` and `manufacturing/sources/`, and every file in any other folder is copied whole, because a validation rule may read it. Sealed history is not copied and not counted.

The allow-list is closed. A folder joins it only when no validation rule reads a file in it by its bytes, and the proof is listed with it:

| Folder, below `hw/` | Why no validation rule reads its bytes |
| --- | --- |
| `motion/` | The record reader opens fixed document names, part folders under `parts/`, decisions under `decisions/` and guidelines under `manufacturing/guidelines/` (`record/store.py`), and none under `motion/`. A fact's source artifact, the one file a rule hashes (`record/rules/facts.py`), lies under `manufacturing/sources/` or a part's `sources/` (`Common.artifact_path`, which allows no `..` part), and the scan refuses a linked folder. The anchor and the service-class downgrade read sealed history, which the copy doesn't hold, and only on a frozen record, which the dry run refuses before it copies. The one rule that may open a file in `motion/` is a verification evidence cell, and it judges only that the cell names a regular file it can open (`record/rules/evidence_cells.py`). The dry run first reads the file the way the probe does (`read_regular` up to `MAX_TEXT_BYTES`), and a file that fails that read refuses the copy. So the empty stand-in gets the verdict the file itself would. |

A folder whose reads can't be proven this way stays off the list, and its files are copied whole.

The copy checks each file with `lstat` before it opens it, so a named pipe, a device or a link to one refuses the dry run with `migrate.copy_failed` and is never opened. A read, a write or a temporary folder that fails refuses it with `migrate.copy_failed` too. A `record_version: 3` record is a no-op (`migrate.current`) once the record validates. Any version other than 1, 2 or 3 was refused with `record.version_unsupported` (a code the v8 release no longer has), and nothing changed.

**Apply, `--resume` and `--undo` refuse** with the finding `migrate.deprecated` and exit 1. They read no file and write nothing: no lock, no owner file and no backup. A `.benchhand/migrate-backups/` folder that the prototype or an earlier apply left stays as it is.

**The future apply** copies `hw/` to `design/` and leaves `hw/` untouched: every authored file goes to its place under `design/` with the rules' changes, and sealed history (`hw/versions/**`, `hw/checks/**`, `hw/releases/**`) stays where it lies, read through the in-memory upgrade. Nothing is built for it yet.

**Frozen records.** Any prototype record with `flow.frozen` is refused with `migrate.frozen_anchor`, whatever the rules would change. Its acceptance digest, `flow.frozen.evidence_sha256`, covers the bytes of the ledgers and of the artifacts they cite (prototype `evidence.py`). The digest is never recomputed. The freeze can't be re-anchored until the Phase 2 flow engine can record an engineering change for it. No real project was frozen on 2026-11-25.

The CLI is `benchhand record migrate HW`, where `HW` is the project's prototype `hw/` folder. `--apply`, `--resume` and `--undo BACKUP` still parse, and refuse with `migrate.deprecated`. It exits 1 on a refusal, and 2 on bad arguments. With the `record-migration` flag off, every form exits 1 with `feature.disabled`.

## Decided defaults

The supervisor settled the first three open items as conservative, reversible defaults (2026-11-25). The owner decided the fourth on 2026-11-27.

1. **`flow.profile.human_approval`.** Migration writes no `design/policy.yaml`, so every gate asks, which is the v3 default. It removes the key and its `flow.profile.asked` entry. A value other than `all` let a passing full check approve the middle gates without the user. For such a value, the info finding `migrate.gates_now_ask` says those gates now ask, and its action says how to set `design/policy.yaml`.
2. **A MADR decision with `gate: {from, to}`** stays `kind: design` with its mapped status. It does not become `kind: gate`, because a migrated record has no approval channel, approver or quote to give it. Each such file gets the info finding `migrate.gate_decision`.
   - The `gate` key becomes `migrated_gate: {from, to}` (`decision.schema.json` 1.2.0), with the same two stages. The trace is provenance only and grants no consent. A move to the hybrid flow profile takes an unconfirmed commitment from an accepted one, on the gate the profile puts on that edge, and never a brief (spec 001, FR-075). The trace names no version, so the move reads the version from its version facts, and refuses while they can't supply it. A trace on an edge the profile puts no gate on gives nothing, and the preview warns about it with `flow.migration.trace_ungated` (provisional).
   - Only the migration rule produces `migrated_gate`; `record migrate` previews the converted files. That is an exception to spec 001's FR-018 and FR-061, under which the engine is the normal writer, through the write boundary. The engine only reads the trace. Its write boundary refuses a new decision that carries one, and an update that adds, changes or removes one, with `flow.write.migrated_gate`. The record store refuses a save that adds, changes or removes one with `decision.migrated_gate`, and a save over an existing decision file it can't read or whose front matter isn't a mapping, since that file may hold a trace. A save that keeps the trace as the file has it, such as a retitle, succeeds (spec 012, FR-053). The check guards against a mistaken write, and a hand edit stays possible.
   - A `gate` value the trace can't hold, such as a scalar, a missing `to`, an extra key or a name that isn't a stage, refuses the file with `migrate.gate_unreadable`. The prototype's own reader refuses the same values. The key is never dropped as if it were absent. Neither finding quotes the value.
   - A prototype decision that already holds a `migrated_gate` key, with or without `gate`, refuses the file with `migrate.migrated_gate_reserved` (provisional). Only the migration writes the trace, so one in the input would pass for the migrator's provenance. A decision the migration already converted has `kind`, and the rule leaves it alone.
   - The note's action promises an unconfirmed commitment only for an accepted decision, and only when the hybrid profile puts a commitment gate on its edge.
3. **`status: deprecated`.** With `superseded-by`, it becomes `superseded` with `superseded_by`. Without it, the migration always refuses that file with `migrate.deprecated_status`. The finding asks the user to pick `accepted`, `rejected` or `superseded`, and the dry run lists it. The body is not searched for words such as "never adopted", because such a phrase can describe another option. The test project's record has one such decision, so its dry run refuses until the user picks a status ([Hand edits the dry run asks for](#hand-edits-the-dry-run-asks-for)). The reference examples and the prototype at 412b5d9 have none.
4. **A migrated decision has no approval scope** (ADR-0019). The migrate rules can't attach one, because a prototype approval doesn't list the items it covers. The owner decided on 2026-11-27 that such a decision needs confirmation at the next human gate. It doesn't count as covering the whole stage. This is a Phase 2 requirement. How the confirmation is recorded and whether the stage can freeze or release before it, which this amendment left open, the owner answered on 2026-11-28 ([flow contract](flow.md#approval-scope)). Migrate itself doesn't change.
