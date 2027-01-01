# Limits audit: where a supplied value must fit a fixed limit

Status: audit for bead `bhn-1yu6k`, a snapshot of `main` at the commit this branch starts from (its release manifest names rc.10). It is not a check of the final 0.3.0: reconcile the table against the release commit before the release. It follows `bhn-fej7q`, where a tag prefix overflowed a drawing's revision cell. That bead is being fixed on its own, so every row that says "after `bhn-fej7q`" describes a behaviour that doesn't exist yet.

## Verdict

- **A limit on an input shape is validated at input.** A tool's arguments are checked against their contract by the chain's validation middleware, and a record file against its contract when it loads. So a `maxLength`, `maxItems`, `maximum` or `pattern` on an input shape refuses a bad value there.
- **The gaps sit where an input shape has no bound and an output shape has one.** The core builds a provider request, a title block, a file name or a ref from record values, and that output has a fixed limit the input doesn't share. Twenty such gaps are filed as beads, in four areas: the drawing (7), names and git refs (7), the record's ids, titles and part parameters (5), and the companion (1). None was fixed in the audit. The seven of names and paths (`area:limits-names`) are fixed by the limits bundle L2a, and each of their rows says where the value is now validated. The record's five and the companion's one are fixed by bundle L2b (`bhn-lryp0`, `bhn-dgnlw`, `bhn-t79h8`, `bhn-6xr6s`, `bhn-vj7aq`, `bhn-uj4xf`), and each row says where its value is now validated. The record is read as it is, so a project saved with a longer value still opens and `record.edit` can fix it. The value is refused where it is written (`record.edit`), checked (the `schema` save check) and used (the build's planning), as `record.over_limit`. The seven of the drawing are open.
- **The search is by reading the code, so it can miss a limit.** A first version of this audit missed limits that stop a valid build or release (the subassembly title, the plate's material and machine id, the prefixed zip path, the worker frame, the companion's caps); review found them, and they are rows now. Treat a value that isn't in the table as unchecked.
- **The Validated column names the place that refuses the value.** A value can parse at input and still fail when a request is built, when the file is written, or at a downstream tool.
- **Test cases are added** at and just past limits that had no boundary test. Each numeric one was checked against a mutant: moving its limit by one, either way, fails a test. Where a case pins a behaviour that already holds, it passes on the old code; the mutant is what shows it guards the limit.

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
- **Validated**: the place that refuses it. *At input*: the tool call or the record load refuses it. *At request*: it passes input, and the core refuses the provider request it builds before anything is sent. *Downstream*: it passes both and fails later, at a write, at draw or at release. *Nowhere*: nothing refuses it. The result is named by its code.
- **Test**: the test that drives that boundary, or the bead for a gap. A test of a helper is named as one.

## Drawing title block and sheet

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Part title | `part.toml` `title`, `minLength` 1 only | Title cell: 39 characters at 5 mm (`compose.py` `TITLE_CELLS`); `KernelLabel` 200 (`kernel/inspect.tsp` `KernelSheetTitle`) | At request for 201 or more: `build.request_invalid`, before the sheet is drawn (`kernel/sheet_stage.py` `_request`). Downstream for 40 to 200: `title.overflow` at draw | Gap `bhn-it4fx` |
| Part finish | `part.toml` `finish`, `minLength` 1 only | Finish cell: 51 characters; `KernelLabel` 200 | At request for 201 or more: `build.request_invalid`. Downstream for 52 to 200: `title.overflow` | Gap `bhn-lobti` |
| Material name | `materials.toml` `name`, `minLength` 1 only | Material cell: 32 characters; `KernelLabel` 200 | At request for 201 or more: `build.request_invalid`. Downstream for 33 to 200: `title.overflow` | Gap `bhn-sfyrf` |
| Part number | `ProjectPartNumber`, `^[A-Z]{2,5}-[0-9]{4}$`, at most 10 characters | Identification number cell: 19 characters at 5 mm | At input: the record contract | The pattern bounds it below the cell |
| Revision (tag name) | `[git] tag_prefix` plus the semver | Rev. cell: 8 characters; `KernelSheetTitle.revision` 32 | At request past 32: `build.request_invalid`. Downstream for 9 to 32: `title.overflow` | `bhn-fej7q`, being fixed separately; hypothetical after it lands |
| Revision (semver alone, after `bhn-fej7q`) | The save's version, up to `VERSION_NAME_MAX` 32 (was `VERSION_CAP` 256) | Rev. cell: 8 characters | Downstream: `title.overflow` for a version such as `10.10.100`; at request past 32 characters, `build.request_invalid` | Gap `bhn-h3q4z` |
| Date of issue | The version commit's date, `YYYY-MM-DD` | Date cell: 30 characters | Fixed form, always 10 characters | `KernelSheetTitle.date` pattern |
| General tolerances | `[drawing]` tolerance policy numbers, formatted by `compose._limits` | Cell: 25 characters | Downstream: `title.overflow` for many decimals | Gap `bhn-2nqrr` |
| Scale | A stated `SheetScale`, `^[1-9][0-9]*:[1-9][0-9]*$`, or an `AUTO_SCALES` one | Scale cell: 11 characters | Downstream for a stated scale; the auto scales fit | Gap `bhn-fla3u` |
| Sheet notes | `[drawing]` `notes[].text`, `minLength` 1; no `maxItems` | `AnnotationNote` 500 characters, 100 notes (`drawing/annotations.tsp`); one painted line each | Downstream: the kernel's reply, as the contract's bound or one painted line each | Gap `bhn-1q9hw` |
| Datum labels | `AnnotationDatumLabel`, `^[A-HJ-NPR-Z]{1,2}$` | Datum frame cell | At input: the record contract | Fixed length, 1 or 2 letters |
| A drawn sheet's reply | The kernel's painted list | `MAX_REPLY_BYTES` 12 MiB and the negotiated message limit (`drawing/serve.py`) | Checked before the reply is sent: `drawing.over_budget` | `providers/kernel/tests/kernel/test_drawing.py` |
| A sheet's text, SVG and PDF | The painted sheet | `MAX_SHEET_BYTES` 24 MiB, `MAX_SVG_BYTES` 16 MiB (`benchhand_core/drawing/guard.py`), `MAX_PDF_BYTES` 64 MiB (`paint.py`) | The text and SVG before Typst runs, the PDF on the output Typst gives, each `sheet.over_budget`. Nothing is checked as a sheet is read | `packages/benchhand-core/tests/drawing/test_paint.py` |

## Report, BOM and PDF

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| BOM fields (supplier, MPN, designation) | `part.toml` supply fields | No cell limit in the writer (`report/__init__.py` `bom_csv`), and the Typst table's text columns are `1fr` and wrap (`report/report.typ`). `bom.csv` is one of the build's documents, at most `DOCUMENT_MAX_BYTES`, 1 GiB (`kernel/build_documents.py`, `checks/outputs.py`) | A cell: not needed. The file: at the build's write, `build.report_refused` | None for the 1 GiB. A long token with no break point may cross the column; `untested` |
| Field image caption lines | Set by the core (`kernel/field_image.py`) | `ReportImageLine` 200 characters, 8 lines (`report/report.tsp`) | The core writes a fixed text | Not supplied by a user |
| The page's embedded JSON | The report | None; a title that closes a script is escaped | At render | `packages/benchhand-core/tests/report/test_report.py` |

## DXF and 3MF

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| DXF layer names | flatmat's own layers | DXF layer name rules | Fixed by flatmat; no user value | The readback checks every entity's layer (`benchhand_flatmat/readback.py`) |
| DXF bend labels | flatmat's `bend_label` of a bend | None | Fixed form | Readback `bend-label-missing` |
| DXF file name | `cut/<PN>.dxf` | File name 255 bytes | The part number is at most 10 characters | Pattern |
| 3MF object and material names, in a part's own 3MF | Part number and material | None in the format; the text is XML-escaped (`threemf.py`) | Not needed | `packages/benchhand-core/tests/api/test_build_tools.py` reads the 3MF a build writes |
| Plate material | The part's material id, `ProjectMaterialId`, unbounded in the contract | `KernelExportPlate.material` 128 (`contracts/provider/protocol/kernel/export.tsp`) | The record reads a longer id. Written or used: past 128 the `schema` save check fails with `record.over_limit`, `record.edit` refuses an edit that adds one, and the build refuses before it asks any part (`build.request_invalid`, `kernel/build_job.py` `_over_limit`), each naming the field, the limit and the size. The plates stage still refuses past 128 at request, `build.plates_unrun`, as a second guard | `packages/benchhand-core/tests/project/checks/test_record_id_limits.py`, 128 and 129 (`bhn-6xr6s`); `packages/benchhand-core/tests/record/test_record_edit_tool.py`; `packages/benchhand-core/tests/kernel/test_build_over_limit.py`; `test_plate_request_limits.py` for the guard |
| Plate name | `<machine id>-<n>` (`process/fdm/plates.py` `layout`); the machine id, `MachineId`, unbounded in the contract | `KernelPlateName`: a machine id of 64 characters | The config reads a longer id (no contract change, so no config version bump). Written or used: a `[machines]` value past 64 is `record.over_limit` in the `schema` save check, in `record.edit` of `benchhand.toml`, and in the build's planning before any part is asked. The plates stage still refuses it at request, `build.plates_unrun`, as a second guard | `packages/benchhand-core/tests/project/checks/test_record_id_limits.py`, 64 and 65 (`bhn-vj7aq`); `packages/benchhand-core/tests/record/test_record_edit_tool.py`; `packages/benchhand-core/tests/kernel/test_build_over_limit.py`; `test_plate_request_limits.py` for the guard |
| Unfold material name | The part's material id, unbounded in the contract | `CadAppUnfoldMaterial.name` 64 | Cut to 64 at the request (`process/sheet/unfold.py` `material_name`) | No failure; the same cut is compared on both sides |

## Zip and file names

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Handover zip name | `<project folder>-<tag>-<sha8>.zip` (`release/compose.py`, `release/archive.py` `zip_stem`) | File name 255 bytes | At `release.prepare`, and so at `release.approve`: `release.zip_name_too_long` names the length (`release/view.py` `_zip_name`), before anything is stored or written. Fixed (`bhn-23kid`) | `packages/benchhand-core/tests/release/test_release_zip_name_length.py`, at 255, and at 256 and 275 bytes past it |
| Handover zip entry paths | The build's roles, and `source/` plus each source path of the version's tree | `PayloadPath` 4,096 characters, prefix included (`contracts/release/view.tsp`); the zip's name field, 65,535 bytes, is never reached | At save: `save.path_too_long` for a captured path past 4,089 characters (`project/version_tree.py` `path_too_long`, `SOURCE_PATH_MAX`), and no version is published (the capture may have left blobs in the object store). Fixed (`bhn-om0ek`). `plan_payload` still refuses a 4,097-character entry as `release.record_unreadable`, for a version an older save made | `packages/benchhand-core/tests/project/test_save_path_length.py`, at 4,089 and 4,090; `tests/release/test_release_payload_paths.py`, at 4,096 and 4,097 of `_source` |
| Paths of a job's materialised store | The job folder's location, plus the record's paths | `KernelAbsPath` 4,096 characters in each request, and the host's pathname limit where a file is opened by name (`PATH_MAX` less the NUL: 4,095 on Linux, 1,023 on macOS; `project/job.py` `path_max`) | At the job's start: `build.path_refused` when the job folder and the longest path below it pass that limit (`project/job.py` `_too_deep`), before the folder is made. The longest path is the longest file a request names absolute, a part's or `lib/`'s source file or an input, or a conservative reserve of 512 bytes for the outputs (a policy, not a measured path); a source file no request names is no bound. Fixed (`bhn-6qaif`) | `packages/benchhand-core/tests/project/test_job_path_length.py`, at the host's limit and one past it, for the reserve, for a `lib/` path and for a file no request names |
| FreeCAD document name | Project folder name, `[project] id` or a title slug (`freecad/document_input.py`) | `CadAppDocumentExportInput.project` 128 characters; `cad/<name>.FCStd` is published through `.<name>.FCStd.<16 hex>.tmp`, so the name is at most 227 bytes (`project/job.py` `JOB_FILE_NAME_MAX`) | A title slug is cut to 128 characters (`document_name`). A folder name past 128 characters or 227 bytes is `build.document_refused` at the build's start, naming its length (`kernel/build_job.py` `_plan_document`, `document_name_refusal`), before any scene is sent. Fixed (`bhn-mr37y`) | `packages/benchhand-core/tests/kernel/test_build_document.py`, at 128 and 129 characters and at 227 and 228 bytes; `tests/freecad/test_freecad_document_input.py` |
| Decision file name | A slug of the title, `MAX_SLUG` 100 (`project/decision_links.py`) | File name 255 bytes | At input | `packages/benchhand-core/tests/project/test_decision_write.py` |
| Decision number | `DR-nnn`, `MAX_NUMBER` 999 | Three digits | At input: `decision.numbers_exhausted` | `test_decision_write.py`: past 999, and DR-999 taken after DR-998 (added) |
| Exploration folder number | `EX-nnn`, `MAX_NUMBER` 999 | Three digits | At input: `exploration.numbers_exhausted` | `test_exploration_write.py`: past 999, and EX-999 taken after EX-998 (added) |
| Exploration round number | `round-NN.toml`, `MAX_ROUND` 99 | Two digits | At input: `exploration.rounds_exhausted` | `test_exploration_write.py`: round 99 after 98, refused after 99 (both added) |
| Sketch file name | The concept id, `ProjectEntityId`, and the image's kind | 255 bytes staged as `.<name>.<16 hex>.tmp` (`exploration_write._NAME_MAX`) | At input: `exploration.sketch_name` | `test_exploration_write.py`, at 255 and past it |
| Build input paths | `[build.inputs]` paths | File name 255 bytes; the request's 4,096 | A name that can't exist is a missing input | Not a separate limit |

## Git refs and tags

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Tag prefix characters | `[git] tag_prefix`, `^[A-Za-z0-9._-]+$` | Git's ref name rules | At input: the config contract, then `git.tag_prefix_invalid` at save | `test_named_save.py`: a leading dot, and `..` (added) |
| Tag prefix length | `[git] tag_prefix`, no `maxLength` in the contract | The tag is at most 250 bytes: git writes `<tag>.lock` in a 255-byte file name (`project/suggest.py` `TAG_NAME_MAX`). A new prefix is at most 218 bytes, so a version name of 32 fits (`TAG_PREFIX_MAX`) | Reading stays tolerant: a prefix already in a project loads, builds, restores and saves, because a 219-character prefix and `0.1.0` made a valid tag of 224 bytes. Only a new value is checked: `record.edit` refuses a new prefix past 218 bytes with `record.tag_prefix_too_long`, and a save refuses a tag past 250 bytes with `git.tag_prefix_invalid`, naming its length, at naming the tag, before the commit point. Fixed (`bhn-34d2w`) | `test_named_save.py`: a first tag of 250 bytes is published and 251 refused; a project with a 219-character prefix opens, a job reads its configuration, a restore reinstalls it, and the next tag is published at 250 bytes and refused at 251. `tests/record/test_record_edit_tool.py`: a new prefix of 218 and 219, and a prefix held already |
| Chosen version name | `version.save`'s version, `VERSION_NAME_MAX` 32 (`project/suggest.py`); the tool argument's `maxLength` 32 (`contracts/version/save.tsp`) | 32 characters, the smallest bound downstream (the sheet's revision); 250 bytes for the whole tag, prefix included | At input: `chain.validation.argument_invalid` past 32; the core's `save.version_order` naming the length past 32, and `git.tag_prefix_invalid` past 250 bytes in all. A version an older save made, up to `VERSION_CAP` 256, is still read. Fixed (`bhn-bj34o`) | `test_named_save.py` at 32 and 33; `tests/api/test_version_store_tools.py`, through the tool, at 32 and 33; `test_suggest.py`, the helper at 32 and 33 and a previous of 256 and 257 |
| Suggested version name | The bump of the last saved version | `VERSION_NAME_MAX` 32, then the same tag limit | `save.version_too_long` past 32, so a suggestion is always a name the save takes. Fixed (`bhn-bj34o`) | `test_suggest.py`, past the limit and at it |
| Version name in a build | The saved version | `CadAppVersionName` 64, `CadAppDocumentMeta.version` 64, `KernelSheetTitle.revision` 32 | At save: a name past 32 is refused (`VERSION_NAME_MAX`), so a build of a version saved from now meets none longer. A version an older save made, of 33 to 256 characters, is still read and can reach a build, where the downstream checks stand. Fixed for new saves (`bhn-if30t`) | The chosen-version tests above |
| Tag prefix per project | The repository's other tags | One namespace for every project | At save: `git.tag_prefix_conflict`, `git.tag_prefix_changed` | `test_named_save.py`, `test_named_save_kills.py` |

## Ids and slugs

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Subassembly, occurrence and joint ids | `ProjectEntityId`, `^[a-z][a-z0-9_-]*$`, no `maxLength` in the contract | `CadAppEntityId` 64; `ExportTreeNode.key` (`KernelSlug`) 64 | The record reads a longer id, so the project opens and `record.edit` can fix it. Written or used: the table keys of `subassembly`, `occurrence` and `joint` past 64 are `record.over_limit` in the `schema` save check, in `record.edit` (an edit that adds one), and in the build's planning before any part is asked. `build.document_refused` and `kernel.tree_refused` remain as guards. The rule and its limits are in `benchhand_core/project/write_limits.py` | `packages/benchhand-core/tests/project/checks/test_record_id_limits.py`, 64 and 65 of a subassembly, an occurrence and a joint id, and that the over-limit record still loads (`bhn-lryp0`); `packages/benchhand-core/tests/record/test_record_edit_tool.py`; `packages/benchhand-core/tests/kernel/test_build_over_limit.py` |
| Subassembly title | `assembly.toml` `title`, `minLength` 1 only | The tree node's label, `KernelLabel` 200; a subassembly's title is a STEP product label (`kernel/trees.py`). A standalone part is named by its part number instead | The record reads a longer title. Written or used: a title past 200 is `record.over_limit` in the `schema` save check, `record.edit` and the build's planning. The export tree still refuses 201 as `kernel.tree_refused`, as a second guard | `packages/benchhand-core/tests/project/checks/test_record_id_limits.py`, 200 and 201 (`bhn-t79h8`); `packages/benchhand-core/tests/record/test_record_edit_tool.py`; `packages/benchhand-core/tests/kernel/test_build_over_limit.py`; `packages/benchhand-core/tests/kernel/test_trees.py` for the guard |
| Feature and sheet slugs | `FeatureSlug`, `SheetSlug`, 64 | Same 64 on both sides | At input | The contract |
| Project id | `[project] id`, a ULID | 26 characters | At input | The contract |
| `op_id` | A ULID | 26 characters | At input | The contract |
| Material ids | `ProjectMaterialId`, unbounded in the contract | The unfold request's 64, which it cuts to; the plate request's 128 | Unfold: no failure. Plate: past 128 is `record.over_limit` (a part's `material` and a `materials.toml` key), as in the plate material row | See DXF and 3MF; `packages/benchhand-core/tests/project/checks/test_record_id_limits.py` (`bhn-6xr6s`) |
| Machine ids | `MachineId`, unbounded in the contract | A plate's name holds 64 (`KernelPlateName`); a snapshot is named by its process | Past 64 in `benchhand.toml` `[machines]` is `record.over_limit`, as in the plate name row. A key of the machine library or of `machines.toml` has no bound: it is never a plate's name until `[machines]` selects it | See DXF and 3MF; `packages/benchhand-core/tests/project/checks/test_record_id_limits.py` (`bhn-vj7aq`) |
| SDK report names and values | `report(...)` in a part model (`benchhand_sdk/report.py`) | Name 64 characters, 64 names, text 1,000, list 64 numbers, 102,400 bytes | At input: `ValueError` at the call | `packages/benchhand-sdk/tests/test_report.py`: past each bound, and now a name of 1 to 128 characters generated, and a value at each bound kept (added) |

## Part record to kernel request

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| Parameter names, count, vectors and inputs | `part.toml` `[parameters]` and `inputs`, unbounded in the contract | `KernelParameterName` 128, 1,000 parameters, 1,000 numbers, 64 inputs (`kernel/build.tsp`) | The record reads a longer part. Written or used: one past each is `record.over_limit` in the `schema` save check and `record.edit`, and the build refuses that part alone before it sends anything (`kernel/part_plan.py`, `build.request_invalid`, naming the field, the limit and the size); the others still build. The name of a `[build.inputs]` entry that an input binds to (`PartInputName`) goes to no request and has no bound | `packages/benchhand-core/tests/project/checks/test_record_id_limits.py`, at each limit and one past it (`bhn-dgnlw`); `packages/benchhand-core/tests/record/test_record_edit_tool.py`; `packages/benchhand-core/tests/project/test_job.py` |
| Parameter text | `PartParameterText` 256 | `KernelParameterText` 256 | At input | The contract |
| Load cases | `load_case`, at most 64 | The same | At input | The contract |
| A part's request size | The part's sources, parameters and paths | One worker frame, 1 MiB, less 4,096 bytes for the frame's other fields: 1,044,480 bytes of the request's compact JSON (`kernel/source_budget.py` `frame_refusal`). It isn't the provider's negotiated message limit, which a 16 MiB default doesn't raise | At request, before the send: `build.sources_too_large` | `packages/benchhand-core/tests/kernel/test_part_source_budget.py`: 1,044,480 sent, 1,044,481 and 1 MiB refused. `test_build_source_budget.py` covers the build's use |
| A provider frame's size | The host or the provider | `MAX_FRAME` 1 MiB between the host and a kernel worker (`benchhand_kernel/frames.py`); JSON nesting 64, 8 header lines of 1,024 bytes, and 1 MiB before `initialize` (`benchhand_provider/framing.py`) | On read, a `FramingError` raised before the body is read, never a uniform `message-too-large` | `packages/benchhand-provider/tests/test_runtime.py` |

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
| Preview API path parameters | The browser | The finding's subject is cut to 200 characters (`preview/api_files.py`); the path itself isn't bounded | The cut bounds the reply; the input path stays unbounded | `packages/benchhand-core/tests/preview/test_serve_api.py` |
| A file the Files route gives | The version's tree | `FILE_MAX_BYTES` 512 MiB (`preview/api_files.py`), the companion's fetch cap for a file (`ui/companion/src/url.ts` `LIMITS.file`); its cap for JSON is 16 MiB | The route answers 404 past 512 MiB, the same number the companion's zip download (`zip.ts` `packAll`) fetches under, so the zip never asks for a file the route refuses. A file past both still fails the zip with `PackError` naming it | `packages/benchhand-core/tests/preview/test_serve_api.py`: with the default cap, the route serves a file the store reports at 64 MiB and one byte; with the cap set to a file's size and one byte less, it serves the first and answers 404 for the second (`bhn-uj4xf`) |

## Provider protocol and MCP caps

| Value | Source | Limit (where) | Validated | Test |
|---|---|---|---|---|
| An MCP request | The client | `server.max_request_bytes`, 2 MiB by default | At input | `packages/benchhand/tests/api/test_project_session.py`, `packages/benchhand-core/tests/config/test_limits.py` |
| A tool's arguments | The agent | `chain.max_arguments_bytes` 1 MiB, `chain.max_arguments_depth` 64 | At input | `packages/benchhand/tests/api/test_debug_call_parity.py`, `packages/benchhand/tests/test_cli_config.py` |
| A tool argument's fields | The agent | Each contract bound | At input: `chain.validation.argument_invalid` | For example `test_decision_write.py` (`by` past 200, `quote` past 4,000) |
| A provider message | The host or the provider | `maxMessageBytes` from `initialize`, 16 MiB by default | On send: `message-too-large`, in the host's connection and the provider's reply. On read: a `FramingError` before the body is read | `packages/benchhand-provider/tests/test_runtime.py`, `packages/benchhand-core/tests/api/provider_discovery/test_send_budget.py` |
| A limit set in a file or by `--limit` | The user | The registry's minimum and ceiling (`config/limits.py`) | At input: a refusal naming the range | `packages/benchhand-core/tests/config/test_limits.py` |
| A provider's log line | The provider | 1,000 characters (`benchhand_kernel/quiet.py` `MAX_CHARS`) | Cut where it is written | `providers/kernel/tests/kernel/test_quiet.py` |

## Filed beads

All are `-t bug`, labelled `rc.12` and discovered from `bhn-1yu6k`. The `area:limits-*` label groups them for a bundled pull request.

- `area:limits-drawing`: `bhn-it4fx` (title), `bhn-lobti` (finish), `bhn-sfyrf` (material name), `bhn-2nqrr` (general tolerance), `bhn-fla3u` (scale), `bhn-1q9hw` (notes), `bhn-h3q4z` (the revision cell after `bhn-fej7q`, related to it).
- `area:limits-names` (fixed by L2a): `bhn-34d2w` (tag prefix length), `bhn-23kid` (zip name), `bhn-mr37y` (FreeCAD document name), `bhn-if30t` (version name past 32 or 64), `bhn-om0ek` (source path in the zip entry), `bhn-6qaif` (absolute paths of a deep store, untested), `bhn-bj34o` (tag name past 250 bytes).
- `area:limits-record` (all fixed in bundle L2b, where each value is written or used, and the record still reads it): `bhn-lryp0` (entity ids), `bhn-dgnlw` (part parameters and inputs), `bhn-t79h8` (subassembly title), `bhn-6xr6s` (material id in a plate), `bhn-vj7aq` (machine id in a plate name).
- `area:limits-companion` (fixed in bundle L2b): `bhn-uj4xf` (a file over the route's old 64 MiB in the zip download; the route's cap is now the companion's 512 MiB).

## Tests added

- `packages/benchhand-core/tests/project/checks/test_record_id_limits.py` (bundle L2b): on a copy of the lamp, the `schema` save check passes a subassembly, occurrence and joint id of 64 characters and fails 65; a subassembly title of 200 passes and 201 fails; a material id of 128 passes and 129 fails, in a part and as a `materials.toml` key. 1,000 parameters, a vector of 1,000 numbers, 128-character parameter and input names and 64 inputs pass, and one past each fails. A machine id of 64 in `[machines]` passes and 65 fails. Each failure is `record.over_limit`. It names the field, the limit and the size. The over-limit record still loads whole.
- `packages/benchhand-core/tests/record/test_record_edit_tool.py` and `packages/benchhand-core/tests/kernel/test_build_over_limit.py` (bundle L2b): `record.edit` refuses an edit that adds or lengthens a value past a bound and lets one through that leaves, shortens or fixes it; `record.edit` compares ids by their exact key, so a rename to another id of the same length is a new value. The build stops with `build.request_invalid` before it asks any part.
- `packages/benchhand-core/tests/preview/test_serve_api.py` (bundle L2b): through the route, a file of the cap is served and one byte more is `serve.not_found`.
- `packages/benchhand-sdk/tests/test_report.py`: a name of 64 characters is kept (the 65-character refusal is a case of the existing table); a 1,000-character string and a list of 64 numbers are kept.
- `packages/benchhand-core/tests/project/test_suggest.py`: the `version_order` helper takes 32 characters and refuses 33 (L2a moved it from 256 and 257), and a previous of 256 is still read. It tests the helper, not a save.
- `packages/benchhand-core/tests/project/test_named_save.py`: a tag prefix holding `..` is `git.tag_prefix_invalid` before anything is written, beside the leading-dot case; and through `version.save` with the prefix `v`, a 249-character version published, 250 and 256 were `save.write_failed` with nothing published, and 257 was `save.version_order`. L2a replaced those with the 32 and 33 of the new limit, a first tag of 250 bytes published and 251 refused, and a project with a 219-character prefix that opens, restores and saves.
- `packages/benchhand-core/tests/project/test_exploration_write.py`: round 99 follows round 98, a round after 99 is `exploration.rounds_exhausted` and writes nothing, and EX-999 follows EX-998. The fixture writes every round in between, because the writer checks the numbers run on without a gap.
- `packages/benchhand-core/tests/project/test_decision_write.py`: DR-999 follows DR-998.
- `packages/benchhand-core/tests/kernel/test_trees.py`: a subassembly title of 200 characters is a label and 201 is `kernel.tree_refused`.
- `packages/benchhand-core/tests/kernel/test_plate_request_limits.py`: a machine id of 64 and a material id of 128 make a plates request; 65 or 129 is `build.plates_unrun`.
- `packages/benchhand-core/tests/release/test_release_payload_paths.py`: a source entry of 4,096 characters with its `source/` prefix is planned, and 4,097 is refused while the payload is planned.
- `packages/benchhand-core/tests/kernel/test_part_source_budget.py`: the frame budget is pinned as 1,044,480 bytes, and a request of 1 MiB is refused.
- L2a (`area:limits-names`): `tests/project/test_save_path_length.py`, `tests/project/test_job_path_length.py`, `tests/release/test_release_zip_name_length.py`, and cases in `test_named_save.py`, `test_suggest.py`, `test_build_document.py` and `test_freecad_document_input.py`, each at a limit and one past it.

## Not covered

- The table is a snapshot of the base commit. `bhn-fej7q` is pending, and the release commit isn't audited.
- No DXF layer or block name is user-controlled in the callers checked: flatmat owns the DXF writer and the kernel's drawing exporter passes literal layer names. A limit of the writer's own isn't audited.
- `gitleaks` scans the Git history and the staged diff (`Taskfile.yml`); it isn't run on a handover zip, so the zip has no scanner limit.
- The Typst PDF with a long token that has no break point was not rendered; whether it crosses its column is `untested`.
- Windows path limits (260 characters) for an unpacked handover zip are out of scope: benchhand runs on Linux and macOS.
- Limits that are internal resource bounds, such as read caps and job sizes, aren't listed unless a user value meets them. `docs/phases/limits-remeasure.md` covers the configurable ones.
