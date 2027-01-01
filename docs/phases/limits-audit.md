# Limits audit: where a supplied value must fit a fixed limit

Status: audit for bead `bhn-1yu6k`, on `main` at the commit this branch starts from. It follows `bhn-fej7q`, where a tag prefix overflowed a drawing's revision cell. That bead is being fixed on its own and is only referenced here.

## Verdict

- **Most limits are validated at input.** A tool's arguments are checked against their contract by the chain's validation middleware, and a record file against its contract when it loads. So every `maxLength`, `maxItems`, `maximum` and `pattern` on an input shape refuses a bad value at input.
- **The gaps sit where an input shape has no bound and an output shape has one.** The core builds a provider request, a title block or a file name from record values, and that output has a fixed limit the input doesn't share. Thirteen such gaps are filed as beads, in three areas: the drawing (7), names and git refs (4), and the record's ids and part parameters (2). None is fixed here.
- **Ten test cases are added**, at and just past limits that are validated at input but had no boundary test. Each numeric one was checked against a mutant: moving its limit by one, either way, fails a test.

## How the search was made

- Every `@maxLength`, `@maxItems`, `@maxValue` and `@pattern` in `contracts/` was listed (177, 294, 125 and 297 sites). An unbounded pattern (`*` or `+` with no `maxLength`) on a record or config shape was then traced to where its value goes.
- Every fixed-size cell and fixed-width field the code paints was read: the ISO 7200 title block (`providers/kernel/src/benchhand_kernel/drawing/compose.py`, `TITLE_CELLS`), the sheet notes, the report's Typst template, the DXF and 3MF writers, and the companion's CSS.
- Every file or ref name built from a record value was read: the handover zip, the FreeCAD document, the decision and exploration files, and version tags.
- Constants named `MAX_*`, `*_CAP` and `*_LIMIT` in `packages/*/src` and `providers/*/src` were matched against the tests that name them.

A cell's capacity is computed as the code measures it: `text_size` gives each character 1233/2048 em (`drawing/primitives.py`), the value starts 1 mm inside the cell, and `check_title` needs it 0.5 mm inside the far edge (`drawing/checks.py`).

## Columns

- **Value**: what is supplied.
- **Source**: who supplies it, and where.
- **Limit**: the fixed limit it must fit, and where that is.
- **Validated**: *at input* (the tool call or the record load refuses it), *downstream* (it passes input and fails later, at build, draw or release), or *nowhere*.
- **Test**: the test that covers it, or the bead for a gap.

## Drawing title block and sheet

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Part title | `part.toml` `title`, `minLength` 1 only | Title cell: 39 characters at 5 mm (`compose.py` `TITLE_CELLS`); `KernelLabel` 200 (`kernel/inspect.tsp` `KernelSheetTitle`) | Downstream: `title.overflow` at draw | Gap `bhn-it4fx` |
| Part finish | `part.toml` `finish`, `minLength` 1 only | Finish cell: 51 characters; `KernelLabel` 200 | Downstream: `title.overflow` | Gap `bhn-lobti` |
| Material name | `materials.toml` `name`, `minLength` 1 only | Material cell: 32 characters; `KernelLabel` 200 | Downstream: `title.overflow` | Gap `bhn-sfyrf` |
| Part number | `ProjectPartNumber`, `^[A-Z]{2,5}-[0-9]{4}$`, at most 10 characters | Identification number cell: 19 characters at 5 mm | At input: the record contract | The pattern bounds it below the cell |
| Revision (tag name) | `[git] tag_prefix` plus the semver | Rev. cell: 8 characters; `KernelSheetTitle.revision` 32 | Downstream | `bhn-fej7q`, being fixed separately |
| Revision (semver alone, after `bhn-fej7q`) | The save's version, up to `VERSION_CAP` 256 | Rev. cell: 8 characters | Downstream: `title.overflow` for a version such as `10.10.100` | Gap `bhn-h3q4z` |
| Date of issue | The version commit's date, `YYYY-MM-DD` | Date cell: 30 characters | Fixed form, always 10 characters | `KernelSheetTitle.date` pattern |
| General tolerances | `[drawing]` tolerance policy numbers, formatted by `compose._limits` | Cell: 25 characters | Downstream: `title.overflow` for many decimals | Gap `bhn-2nqrr` |
| Scale | A stated `SheetScale`, `^[1-9][0-9]*:[1-9][0-9]*$`, or an `AUTO_SCALES` one | Scale cell: 11 characters | Downstream for a stated scale; the auto scales fit | Gap `bhn-fla3u` |
| Sheet notes | `[drawing]` `notes[].text`, `minLength` 1; no `maxItems` | `AnnotationNote` 500 characters, 100 notes (`drawing/annotations.tsp`); one painted line each | Downstream: the kernel's reply | Gap `bhn-1q9hw` |
| Datum labels | `AnnotationDatumLabel`, `^[A-HJ-NPR-Z]{1,2}$` | Datum frame cell | At input: the record contract | Fixed length, 1 or 2 letters |
| A drawn sheet's reply | The kernel's painted list | `MAX_REPLY_BYTES` 12 MiB and the negotiated message limit (`drawing/serve.py`) | Checked before the reply is sent: `drawing.over_budget` | `providers/kernel/tests/kernel/test_drawing.py` |
| A sheet's SVG and PDF | The painted sheet | `MAX_SHEET_BYTES`, `MAX_SVG_BYTES`, `MAX_PDF_BYTES` (`benchhand_core/drawing/guard.py`, `paint.py`) | Checked when the sheet is read | `packages/benchhand-core/tests/drawing/test_paint.py` |

## Report, BOM and PDF

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| BOM fields (supplier, MPN, designation) | `part.toml` supply fields | No fixed limit: `bom.csv` is CSV, and the Typst table's text columns are `1fr` and wrap (`report/report.typ`) | Not needed | None. A long token with no break point may cross the column; `untested` |
| Field image caption lines | Set by the core (`kernel/field_image.py`) | `ReportImageLine` 200 characters, 8 lines (`report/report.tsp`) | The core writes a fixed text | Not supplied by a user |
| The page's embedded JSON | The report | None; a title that closes a script is escaped | At render | `packages/benchhand-core/tests/report/test_report.py` |

## DXF and 3MF

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| DXF layer names | flatmat's own layers | DXF layer name rules | Fixed by flatmat; no user value | The readback checks every entity's layer (`benchhand_flatmat/readback.py`) |
| DXF bend labels | flatmat's `bend_label` of a bend | None | Fixed form | Readback `bend-label-missing` |
| DXF file name | `cut/<PN>.dxf` | File name 255 bytes | The part number is at most 10 characters | Pattern |
| 3MF object and material names | Part number and material | None in the format; the text is XML-escaped (`threemf.py`) | Not needed | `packages/benchhand-core/tests/api/test_build_tools.py` reads the 3MF a build writes |
| Unfold material name | The part's material id, unbounded | `CadAppUnfoldMaterial.name` 64 | Cut to 64 at the request (`process/sheet/unfold.py` `material_name`) | No failure; the same cut is compared on both sides |

## Zip and file names

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Handover zip name | `<project folder>-<tag>-<sha8>.zip` (`release/compose.py` `_stem`) | File name 255 bytes | Downstream: `release.exports_unusable` at compose | Gap `bhn-23kid` |
| Handover zip entry paths | The build's roles and the source paths | ZIP name field 65,535 bytes | The paths are record paths | None needed |
| FreeCAD document name | Project folder name, `[project] id` or a title slug (`freecad/document_input.py`) | `CadAppDocumentExportInput.project` 128; `cad/<name>.FCStd` 255 bytes | Downstream: `freecad.document_refused` at build | Gap `bhn-mr37y` |
| Decision file name | A slug of the title, `MAX_SLUG` 100 (`project/decision_links.py`) | File name 255 bytes | At input | `packages/benchhand-core/tests/project/test_decision_write.py` |
| Decision number | `DR-nnn`, `MAX_NUMBER` 999 | Three digits | At input: `decision.numbers_exhausted` | `test_decision_write.py`: past 999, and DR-999 taken after DR-998 (added) |
| Exploration folder number | `EX-nnn`, `MAX_NUMBER` 999 | Three digits | At input: `exploration.numbers_exhausted` | `test_exploration_write.py`: past 999, and EX-999 taken after EX-998 (added) |
| Exploration round number | `round-NN.toml`, `MAX_ROUND` 99 | Two digits | At input: `exploration.rounds_exhausted` | `test_exploration_write.py`: round 99 after 98, refused after 99 (both added) |
| Sketch file name | The concept id and the image's kind | 255 bytes staged as `.<name>.<16 hex>.tmp` (`exploration_write._NAME_MAX`) | At input: `exploration.sketch_name` | `test_exploration_write.py`, at 255 and past it |
| Build input paths | `[build.inputs]` paths | File name 255 bytes | A path that can't exist is a missing input | Not a separate limit |

## Git refs and tags

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Tag prefix characters | `[git] tag_prefix`, `^[A-Za-z0-9._-]+$` | Git's ref name rules | At input: the config contract, then `git.tag_prefix_invalid` at save | `test_named_save.py`: a leading dot, and `..` (added) |
| Tag prefix length | `[git] tag_prefix`, no `maxLength` | The loose ref's file name, 255 bytes | Downstream: `save.write_failed` (`InvalidSpecError`) at the ref write, after every check passed. Seen in the audit with a 251-character prefix | Gap `bhn-34d2w` |
| Chosen version name | `version.save`'s version, `VERSION_CAP` 256 (`project/suggest.py`) | 256 characters | At input: `save.version_order` | `test_suggest.py`: 256 taken, 257 refused (added) |
| Suggested version name | The bump of the last saved version | `VERSION_CAP` 256 | At input: `save.version_too_long` | `test_suggest.py`, past the cap and at it |
| Version name in a build | The saved version | `CadAppVersionName` 64, `CadAppDocumentMeta.version` 64, `KernelSheetTitle.revision` 32 | Downstream: `freecad.document_refused`, a refused sheet request | Gap `bhn-if30t` |
| Tag prefix per project | The repository's other tags | One namespace for every project | At save: `git.tag_prefix_conflict`, `git.tag_prefix_changed` | `test_named_save.py`, `test_named_save_kills.py` |

## Ids and slugs

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Subassembly, occurrence and joint ids | `ProjectEntityId`, `^[a-z][a-z0-9_-]*$`, no `maxLength` | `CadAppEntityId` 64; `ExportTreeNode.key` (`KernelSlug`) 64 | Downstream: `freecad.document_refused`, a refused export tree | Gap `bhn-lryp0` |
| Feature and sheet slugs | `FeatureSlug`, `SheetSlug`, 64 | Same 64 on both sides | At input | The contract |
| Project id | `[project] id`, a ULID | 26 characters | At input | The contract |
| `op_id` | A ULID | 26 characters | At input | The contract |
| Material ids | `ProjectMaterialId`, unbounded | The unfold request's 64, which it cuts to | No failure | See DXF and 3MF |
| Machine ids | `MachineId`, unbounded | None found downstream; a snapshot is named by its process | Not needed | None |
| SDK report names and values | `report(...)` in a part model (`benchhand_sdk/report.py`) | Name 64 characters, 64 names, text 1,000, list 64 numbers, 102,400 bytes | At input: `ValueError` at the call | `packages/benchhand-sdk/tests/test_report.py`: past each bound, and now a name of 1 to 128 characters generated, and a value at each bound kept (added) |

## Part record to kernel request

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Parameter names, count, vectors and inputs | `part.toml` `[parameters]` and `inputs`, unbounded | `KernelParameterName` 128, 1,000 parameters, 1,000 numbers, 64 inputs (`kernel/build.tsp`) | Downstream: `kernel.request_invalid` at build (`kernel/part_plan.py`) | Gap `bhn-dgnlw` |
| Parameter text | `PartParameterText` 256 | `KernelParameterText` 256 | At input | The contract |
| Load cases | `load_case`, at most 64 | The same | At input | The contract |
| A part's request size | The part's sources | The negotiated frame (`frame_refusal`) | At build, before the send: `kernel.sources_too_large` | `packages/benchhand-core/tests/kernel/test_build_source_budget.py` |

## Machines and materials

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Machine figures (`nozzle_mm`, temperatures, build volume) | `machines.toml`, `benchhand.toml` `[machines]` | `maxValue` and `maxItems` in `process/fdm.tsp`, `process/sheet.tsp` | At input: the contract, then the machine sanity rules | `packages/benchhand-core/tests/machines/test_machines.py` |
| Slicer profile and notes | `machines.toml` text | None downstream | Not needed | None |
| Material figures | `materials.toml` | `maxValueExclusive` on `nu`, the contract's minimums | At input | The contract |
| Material name | `materials.toml` | See the drawing table | Downstream | Gap `bhn-sfyrf` |

## Companion UI

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Titles, part numbers, file names | The record, shown read-only | None: the CSS wraps them (`overflow-wrap: anywhere`) or ends them with an ellipsis (`ui/companion/public/css/app.css`) | Not needed | The companion has no free-text field to bound |
| Explorations listed | The record | `EXPLORATIONS_READ` 8 (`ui/companion/src/pages.ts`) | A display cut, not a refusal | None found |
| Preview API path parameters | The browser | Echoed in a message cut to 200 characters (`preview/api_files.py`) | At the API | `packages/benchhand-core/tests/preview/test_serve_api.py` |

## Provider protocol and MCP caps

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| An MCP request | The client | `server.max_request_bytes`, 2 MiB by default | At input | `packages/benchhand/tests/api/test_project_session.py`, `packages/benchhand-core/tests/config/test_limits.py` |
| A tool's arguments | The agent | `chain.max_arguments_bytes` 1 MiB, `chain.max_arguments_depth` 64 | At input | `packages/benchhand/tests/api/test_debug_call_parity.py`, `packages/benchhand/tests/test_cli_config.py` |
| A tool argument's fields | The agent | Each contract bound | At input: `chain.validation.argument_invalid` | For example `test_decision_write.py` (`by` past 200, `quote` past 4,000) |
| A provider message | The host or the provider | `maxMessageBytes` from `initialize`, 16 MiB by default | On send and on read: `message-too-large` | `packages/benchhand-provider/tests/test_runtime.py`, `packages/benchhand-core/tests/api/provider_discovery/test_send_budget.py` |
| A limit set in a file or by `--limit` | The user | The registry's minimum and ceiling (`config/limits.py`) | At input: a refusal naming the range | `packages/benchhand-core/tests/config/test_limits.py` |
| A provider's log line | The provider | 1,000 characters (`benchhand_kernel/quiet.py` `MAX_CHARS`) | Cut where it is written | `providers/kernel/tests/kernel/test_quiet.py` |

## Filed beads

All are `-t bug`, labelled `rc.12` and discovered from `bhn-1yu6k`. The `area:limits-*` label groups them for a bundled pull request.

- `area:limits-drawing`: `bhn-it4fx` (title), `bhn-lobti` (finish), `bhn-sfyrf` (material name), `bhn-2nqrr` (general tolerance), `bhn-fla3u` (scale), `bhn-1q9hw` (notes), `bhn-h3q4z` (the revision cell after `bhn-fej7q`, related to it).
- `area:limits-names`: `bhn-34d2w` (tag prefix length), `bhn-23kid` (zip name), `bhn-mr37y` (FreeCAD document name), `bhn-if30t` (version name past 32 or 64).
- `area:limits-record`: `bhn-lryp0` (entity ids), `bhn-dgnlw` (part parameters and inputs).

## Tests added

- `packages/benchhand-sdk/tests/test_report.py`: a generated name of 1 to 128 characters, with 64 and 65 always tried, is kept up to 64 and refused past it; a 1,000-character string and a list of 64 numbers are kept.
- `packages/benchhand-core/tests/project/test_suggest.py`: a chosen version of 256 characters is taken and one of 257 is `save.version_order`.
- `packages/benchhand-core/tests/project/test_named_save.py`: a tag prefix holding `..` is `git.tag_prefix_invalid` before anything is written, beside the leading-dot case.
- `packages/benchhand-core/tests/project/test_exploration_write.py`: round 99 follows round 98, a round after 99 is `exploration.rounds_exhausted` and writes nothing, and EX-999 follows EX-998.
- `packages/benchhand-core/tests/project/test_decision_write.py`: DR-999 follows DR-998.

## Not covered

- The Typst PDF with a long token that has no break point was not rendered; whether it crosses its column is `untested`.
- Windows path limits (260 characters) for an unpacked handover zip are out of scope: benchhand runs on Linux and macOS.
- Limits that are internal resource bounds, such as read caps and job sizes, aren't listed unless a user value meets them. `docs/phases/limits-remeasure.md` covers the configurable ones.
