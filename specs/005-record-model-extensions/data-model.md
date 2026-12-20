<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Record model extensions

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Research**: [research.md](research.md) |
**Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that
[plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape
may be copied from here into code (ADR-0017). Field names below are the planned TypeSpec names.

## Wire entities, which have contracts

### Quantity, unit and dimension

Source: `contracts/common/quantity.tsp`, namespace `Common.Quantity` (new, 1.0.0). `record/common` keeps
`quantity` and `units` as definitions that only refer here (research R2).

| Entity | Fields and meaning | Rule | FR |
| --- | --- | --- | --- |
| `quantity` | `value`, or `lower` and `upper`, and `units` | exactly one of the two forms; finite numbers; `lower <= upper` (the record service checks the last two) | FR-049, FR-052 |
| `units` | the closed list of 40 unit names, unchanged | an unlisted unit is `record.unit_unknown` | FR-050, FR-054 |
| `dimension` | the 22 dimension names of the spec's table, as the identifiers below | closed | FR-050 |
| `x-units` (on `units`) | `{units: {<unit>: {dimension, factor, offset?}}, canonical: {<dimension>: <unit>}}`: per unit its `dimension`, `factor`, and `offset` for `deg_C` only; per dimension its canonical unit | every listed unit has one entry, and every entry a listed unit; factor above 0; each dimension has one canonical unit, of factor 1 and no offset | FR-050, FR-051, FR-059 |

**Dimension identifiers.** The `dimension` names are short snake_case forms of the spec's table. Stress shares
`pressure`, and rotation rate shares `frequency`.

| Spec's dimension | Identifier |
| --- | --- |
| length, area, volume | `length`, `area`, `volume` |
| plane angle | `plane_angle` |
| force, torque | `force`, `torque` |
| pressure and stress | `pressure` |
| mass, density, temperature, time | `mass`, `density`, `temperature`, `time` |
| frequency and rotation rate | `frequency` |
| speed, energy, power | `speed`, `energy`, `power` |
| energy per length, energy per area | `energy_per_length`, `energy_per_area` |
| thermal conductivity, thermal expansion | `thermal_conductivity`, `thermal_expansion` |
| ratio | `ratio` |
| cycle count | `cycle_count` |
| count | `count` |

**Expected dimension.** A property that holds a quantity, a quantity fact or an interval of one declares
`x-dimension`. The value is one dimension, a list of them, or `any` where the contract can't fix it (research R4).
A listed unit outside it gives `record.unit_dimension_mismatch` (FR-053).

**Unit-suffixed scalars** (`offset_mm`, `angle_deg` and the rest) keep their shape and take no `x-dimension`
(FR-058).

**Verdicts per validator** (FR-086): the Python validator of `benchhand_contracts` applies `x-dimension`. The
generated TypeScript (Ajv) validators register it as an annotation keyword and accept the value. A prior-valid
fixture with a thickness in `N` records both verdicts: one `record.unit_dimension_mismatch` in Python, valid in Ajv.

**Conversion and comparison** (`record/units.py`; FR-055, FR-056):

| Case | Outcome |
| --- | --- |
| `to_canonical(q)` | `value \* factor + offset`, or both ends of an interval, in order; the stored quantity is unchanged |
| conversion is not finite (overflow) | UNKNOWN with `record.unit_overflow`; no exception |
| a reversed interval (lower > upper) | UNKNOWN with `intent.schema`, naming the field; no exception |
| two values | `less`, `equal` or `greater`; equal when they differ by at most `1e-12 + 1e-12 \* max(abs(a), abs(b))` in the canonical unit |
| an interval and a quantity that share no value | `less` or `greater` |
| touching or overlapping intervals, or a value inside an interval | `overlap`, which no check reads as a pass alone |
| two equal intervals | `equal` |
| different dimensions | UNKNOWN with `record.unit_incomparable` |

The SC-011 round trip uses a fixed vector per unit (0, 1, -1, 1e-9, 1e6, and 1e-9 for `deg_C`), with the same
combined tolerance in the unit stated.

### Product identity

Source: `contracts/record/product.tsp`, model `Product`, new optional property `identity`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `identity` | the product's identity group | optional; absent means every field is unknown | FR-023, FR-024 |
| `identity.title` | the product's title | optional; `Common.line` | FR-023, FR-025 |
| `identity.maker` | the manufacturer or author | optional; `Common.line` | FR-023, FR-025 |
| `identity.contact` | how to reach the maker | optional; `Common.line` | FR-023, FR-025 |
| `identity.licensor` | who grants the `license` terms | optional; `Common.line`; separate from `license` and `id` | FR-023, FR-026 |

`Common.line` is new in `record/common`: one line of text with at least one non-blank character, the pattern of
`Records.Decision.title` (`contracts/record/decision.tsp:28`). The reader `identity.read(product)` returns each of
the four as known with its value, or unknown. It never returns a placeholder (FR-024).

### Product storage (FR-087)

| Field | Change | Rule |
| --- | --- | --- |
| `storage.sealed_binaries` | spec 003's field (`bhn-1lo4`): `ignored`, `lfs` or `git`; absent means `ignored` | the storage question writes it |
| `flow.profile.storage_results_in_git` | leaves `required`; its description says spec 003's field replaces it | recording never writes it |
| `storage.results_in_git` | unchanged in shape; its description says the same | recording never writes it |

The profile check gives `profile.storage_superseded` (warning) for a product that holds either boolean and no
`sealed_binaries`, naming both fields. The documented migrate rule maps `true` to `git` and `false` to `ignored`.
Nothing applies it (owner 003-Q4). The booleans leave the contract only in a 2.0.0 `record/product`.

`Common.public_url` is new in `record/common`: the pattern of `Common.url` with no userinfo before the host, so a
URL cannot carry credentials. The URL fields this spec adds use it (FR-082).

### Bought-part geometry

Source: `contracts/record/part.tsp`, model `Part`, new optional property `bought_geometry`, allowed only when
`make_buy` is `buy`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `dimension_source.kind` | `datasheet`, `measurement` or `customer` | required in `dimension_source` | FR-011 |
| `dimension_source.reference` | the document, measurement or statement | required; `Common.text` | FR-011 |
| `dimension_source.url`, `accessed` | where a datasheet is published, and when it was read | `Common.public_url`; `url` needs `accessed`; a datasheet needs `url` or `artifact` | FR-011, FR-082 |
| `dimension_source.artifact`, `sha256` | a frozen copy of the document | `artifact` needs `sha256` | FR-011 |
| `dimension_source.by`, `date` | who measured or stated it, and when | required for `measurement` and `customer` | FR-011 |
| `step.origin` | `supplier` or `generated` | required in `step` | FR-014 |
| `step.sha256` | the STEP file's sha256, which identifies it with or without an artifact | required | FR-014, FR-015 |
| `step.url`, `accessed` | where a supplier STEP was downloaded | `Common.public_url`; `url` or `artifact` required | FR-015, FR-082 |
| `step.artifact` | the committed file, when the terms allow it | optional; when present, the bytes must exist and match | FR-015 |
| `step.verified` | for a generated STEP: the maker's verification, as a `Common.source` | required when `origin` is `generated` | FR-014 |

**Derived, never stored** (FR-016, FR-085): the fidelity basis of a bought part. The envelope is the part folder's
`model.py`, a regular file inside the record (FR-080), which the core never runs. A STEP *counts* when it names no
`artifact`, or when its artifact is in the record and matches `step.sha256`. Naming an `artifact` freezes the bytes
as required evidence. A STEP that names none is never checked for bytes (FR-015).

The decision table is normative, and lives in the spec after FR-017: each row gives the basis, the findings of
`fidelity.check` and whether the part counts as a pass. A STEP doesn't count, and adds one error to the row it falls
to, when its named artifact:

- is missing: `part.step_missing`;
- differs from `step.sha256`: `part.step_changed`;
- resolves outside the record: `record.path_refused` (FR-080);
- is not a regular file: `part.step_missing`, as it is not there to read.

History: until bhn-uoc5 a symlink or a file that isn't regular gave `record.path_refused` and the file wasn't read.

So a part with an envelope, a source and a changed STEP artifact reads as `F3-envelope`, with the envelope warning
and `part.step_changed`, and doesn't count as a pass. A part counts as a pass only when its basis is cleared and it
has no error finding. A consumer reads the findings with the basis. `fidelity.check` settles the STEP first, and opens
`model.py` only when no STEP counts. So a counting STEP gives no finding, even beside a `model.py` that is not a
regular file. The basis qualifies an F3 reading. It isn't a new value of the stage
fidelity domain `F0` to `F3` (FR-017).

### Supplier calibration

Source: `contracts/record/manufacturing-capabilities.tsp`, model `calibration`.

| Change | Rule | FR |
| --- | --- | --- |
| `result.samples` leaves `required` | it is required unless `source.kind` is `supplier` | FR-018 |
| a calibration with no `samples` | needs `source.revision`; `source.url` or `source.artifact` and `date` are already required | FR-018 |
| a supplier calibration with `samples` and no revision | stays valid, as on main | FR-018, FR-046 |

**Precedence**, applied by `calibration.select` (research R9), for one characteristic and scope (FR-022):

1. measured: a calibration with `samples` whose source kind is none of `supplier`, `estimate`, `calculation` and
   `guideline`;
2. supplier: source kind `supplier`;
3. guideline: the shipped guideline, and a calibration whose source kind is `guideline`.

A calibration whose source kind is `estimate` or `calculation` isn't selected and gives `calibration.not_measured`
(info), naming it. Within one tier the later `date` wins. Two of one tier and one date give UNKNOWN with
`calibration.ambiguous`, naming both.

The winner's basis, `measured`, `supplier` or `guideline`, goes with the figure into every result built on it, pass
and fail alike (FR-020). A `supplier_typical` fact is still never an allowable (FR-021).

### Approval manifest hash

Source: `contracts/record/decision.tsp`, model `approval`, new optional property `manifest_sha256`
(`Common.sha256`).

| Rule | Finding | FR |
| --- | --- | --- |
| a gate decision whose approval carries `manifest_sha256` has `version` | `record.schema` | FR-028 |
| the hash differs from the sealed manifest of that version | `decision.manifest_mismatch`, error, both hashes (deferred) | FR-029 |
| no sealed manifest of that version exists | `decision.manifest_unverified`, warning (deferred) | FR-030 |
| the sealed manifest's verification failed (deferred, FR-079) | `decision.manifest_integrity`, error, naming the version | FR-030, FR-079 |

**Deferred (the security cut of 2026-12-06).** FR-029, FR-030, FR-079 and SC-006 are not built: `bhn-sqtk` (the `SealedManifests`
protocol, its stub and the comparison) and `bhn-xwfx` (the real reader) are closed as will not do. The
`decision.manifest_integrity` finding, `SealedManifests` and `approval_evidence` below describe the deferred design,
and no code provides them.

`SealedManifests.read(version)` returns one of `verified(sha256)`, `absent` or `verification_failed`. The stub
returns `absent`. `approval_evidence(decision)` returns `verified` only when the hash equals a `verified` sha256,
`unverified` or `failed` otherwise, and `none` for a decision without a hash. Only `verified` counts as verified
approval evidence for a freeze, a release or a gate packet (FR-079).

A decision without `manifest_sha256` is unchanged (FR-027).

### FreeCAD environment pins

Source: `contracts/provider/manifest.tsp`, model `Manifest`, the `kind: "freecad"` branch of `environment`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `addons` | addons the provider needs | optional; at least one; unique | FR-031, FR-033 |
| `addons[].url` | the addon's repository | `HttpsUrl`, with no userinfo | FR-031, FR-082 |
| `addons[].commit` | the pinned commit | `^[0-9a-f]{40}$` | FR-031 |
| `lock` | the pure-Python dependency lock | optional; the named model `EnvironmentLock`, which spec 010's `uv` branch reuses; `path` and `sha256` both required | FR-032, FR-033 |
| `lock.path` | the lock file inside the provider package | relative; no `..`; no leading `/` | FR-032 |
| `lock.sha256` | the sha256 of exactly the file's bytes | `Provider.Protocol.Sha256`; checked by the environment builder (Phase 4) | FR-032 |

`HttpsUrl` is a new scalar in `Provider.Manifest`, with the pattern of `Records.Common.public_url`. The install-time
checks are spec 28's and spec 010's (spec, Out of scope).

### Design-parameter spec

Source: `contracts/record/part.tsp`, model `Part`, new optional property `parameters`: a map from the parameter's
name (`Common.semantic_id`) to a `parameter_spec`. Decision bead `bhn-hdy4`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `description` | what the parameter sets | required; `Common.text` | FR-063 |
| `default` | the value the part is built with | required; a single-value quantity | FR-063, spec A-14 |
| `min`, `max` | the range a user may set | required; single-value quantities | FR-063 |
| `integer` | whether the value must be whole | optional; default `false` | FR-063 |
| `role` | `editable` (the user may change it) or `derived` (the script computes it) | required | FR-063 |

**Checks** (`record/rules/parameters.py`, in `validate()`):

| Check | Finding | FR |
| --- | --- | --- |
| `default`, `min` and `max` share no dimension | `record.unit_dimension_mismatch`; the range check is UNKNOWN | FR-065 |
| the default lies outside `min` to `max` in the canonical unit | `part.parameter_out_of_range`, error, with default and range | FR-064 |
| `min` is above `max` | `part.parameter_range_reversed`, error | FR-064 |
| `integer` is true and a value isn't whole in its stated unit | `part.parameter_not_integer`, error | FR-064 |

No check compares two parameters (FR-067). A part without `parameters` is valid (FR-066). `parameters(part)` returns
each spec with its `default`, `min` and `max` also in the canonical unit, for spec 002's scope (FR-068). Each spec is
checked by itself: a bad spec doesn't hide the findings of another.

### Annotation set

Source: `contracts/record/annotations.tsp`, namespace `Records.Annotations` (new, provisional 0.1.0).

| Entity | Fields and meaning | FR |
| --- | --- | --- |
| `AnnotationEdits` | the authored document: `record_version` and `sets`, a map from a subject (a PN or an assembly id) to that subject's edits | FR-034, FR-041 |
| `AnnotationSet` | the derived set for one subject, each entry marked `origin: derived` or `edited` | FR-034, FR-041 |
| `group` | `id`, `kind` (`subassembly`, `sourcing`, `reference`, `construction`), `sourcing` (`make`, `buy` or `existing`, and the purchased-part class of spec 006 for `buy`), `members` (part and occurrence references) | FR-035 |
| `callout` | `target` (a part, or a part's feature of kind `hole`, `thread`, `slot`, `fit` or `sealing_face` by `Common.target`), `label` (part number, name, material and finish) | FR-036 |
| `material` | `body` (a part or a part's component) and `material`, copied from the record | FR-037 |
| `finish` | `target` (a part or a face), and a roughness as a quantity with `x-dimension: length`, or a named process | FR-038 |
| `note` | `scope` (the set or a group) and `text` | FR-038 |
| `weld` | `joint` (an interface or joint id) and its callout text | FR-038 |
| `assembly_step` | `number`, `step` (spec 006's step id), `adds` (occurrences), `fasteners` (occurrences, with the torque from the step) | FR-039 |

**References** resolve by the record's ids: `Common.pn`, `Common.occurrence_ref`, `Common.target`,
`Common.interface_id`, the assembly's joint ids and spec 006's step ids. An id that doesn't resolve gives
`annotations.dangling_reference`, which names the entry and the id (FR-040). A material or torque that differs from
the record gives `annotations.material_mismatch` or `annotations.torque_mismatch` (FR-037). A record without
`annotations.yaml` is valid (FR-042).

**Edit identity** (FR-084). Every entry of `AnnotationEdits` carries `id` (`Common.semantic_id`, unique in its set) and
`op`:

| `op` | Needs | Meaning |
| --- | --- | --- |
| `add` | the entry's content | a new entry, kept on every derivation |
| `replace` | `key` and the content | replaces the derived entry with that key |
| `remove` | `key` | hides the derived entry with that key |

The `key` per entry kind is the `group`'s `id`, the `callout`'s `target`, the `material`'s `body`, the `finish`'s
`target`, the `weld`'s `joint` and the `assembly_step`'s `step`. A `note` is `add` only. A `replace` or `remove` whose key names no
record entity gives `annotations.dangling_reference`. When an `AnnotationSet` is passed (the Phase 4 entry), one whose
key matches no derived entry gives `annotations.orphan_edit` (warning). Either way the edit stays in the file.

**Work bound** (FR-083): the rules do at most `ANNOTATION_REFERENCE_LIMIT` (10 000) units of work per document,
counted from its shape before any lookup: one per set's subject, and per edit the references it names or one for an
edit that names none.
Past it they give one `record.work_limit` and no other finding from that document.

### FDM print settings

Source: `contracts/record/part.tsp`, model `operation`, new optional property `print_settings`, allowed only when
`kind` is `fdm` and never on a `purchased` operation. Beads `bhn-mntz.1` and its notes.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `infill.pattern` | the infill pattern | `gyroid`, `cubic`, `grid`, `honeycomb`, `lines`, `triangles` or `concentric`; a new pattern is a minor bump | FR-069 |
| `infill.percentage` | how full the infill is | required in `infill`; a single-value quantity, `x-dimension: ratio` | FR-069, FR-073 |
| `walls` | the wall (perimeter) count | integer, at least 1 | FR-069 |
| `top_layers`, `bottom_layers` | the solid layer counts | integers, at least 0 | FR-069 |
| `ironing` | `enabled`, and `targets` (`Common.target`, at least one) | `targets` required when `enabled` is true | FR-072 |
| `basis` | `recommended` or `override` | required | FR-070 |
| `rationale` | `requirements` or `loads` (at least one id), and `text` | required | FR-070 |
| `reason` | why the user overrode the recommendation | required when `basis` is `override` | FR-070 |
| `modifiers[]` | `id`, `target` (`Common.target`), `reason`, and at least one of `infill`, `walls`, `top_layers`, `bottom_layers` | optional; ids unique | FR-071 |

**Check** (`record/rules/print_settings.py`, in `validate()`): an infill percentage, the operation's or a
modifier's, outside 0 to 100 percent in the canonical unit gives `part.print_setting_out_of_range` (error), naming
the part, the operation and the setting's location. A wrong-dimension unit gives the finding of FR-053 instead.

`print_settings(part)` (`record/print_settings.py`) returns one entry per FDM operation with its settings, for spec 9's
mass and derating and spec 36's print sheet (FR-076).

### Cosmetic faces and appearance trade-offs

Source: `contracts/record/part.tsp`, models `critical_surface` and `supports`. Bead `bhn-mntz.2`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `critical_surface.role` | gains `cosmetic`: the face is visible in use | a new enum value, additive | FR-074 |
| `critical_surface.marked_by` | `user` or `derived` | required when `role` is `cosmetic` | FR-074 |
| `supports.tradeoffs[]` | `surface` (a `critical_surface` id), `region` (a `Common.target`, the contact region it accepts), `reason` (`Common.text`), optional `decision` | optional; one entry per contact region, unique by `surface` and `region` | FR-075 |

**Check** (`record/rules/print_settings.py`, in `validate()`), for each `fdm` operation whose `orientation.status`
is `approved`:

| Case | Finding |
| --- | --- |
| a `supports.contact_regions` target lies on a cosmetic surface, and no trade-off names that surface with that target as its `region` | `part.support_on_cosmetic_face` (error), naming the operation, the surface and the target |
| a trade-off names no cosmetic surface of the part, or a `region` that is no contact region of the operation on that surface | `part.tradeoff_dangling` (error) |

A target lies on a surface when both name the same `feature`, and the same `region` where both name one. A
trade-off clears only the contact region it names, so two regions on one cosmetic face need two trade-offs. A
`proposed` orientation gets neither finding (FR-075).

## Entities without a contract of their own

### Project-start question

A row of the table in `benchhand_core/record/profile/questions.py`: its number, the prototype's wording, the profile
field it fills, and its applicability rule. The question has no default of its own: the default comes from the
`default` of that field in the product schema (research R12). The approval question is left out (FR-001).
`applicable(product, parts)` is the one applicability function (FR-004):

- the FDM questions apply only when the product plans an FDM process;
- the print-in-place clearance questions apply only while print-in-place is offered.

Applicability isn't a wire shape. The three Phase 3 tools give it a payload contract in block B11 (FR-077). The
storage question asks `storage.sealed_binaries` (FR-087).

### Project profile, as recorded

The existing `flow.profile` of `record/product` (`contracts/record/product.tsp:231`), unchanged. Recording it:

| Step | Rule | FR |
| --- | --- | --- |
| answers in | each applicable question answered or accepted, never both, never neither | FR-003 |
| decision | a new `DR-###` id, not existing, well formed; an accepted design decision listing each answer and who gave it | FR-005 |
| write | `product.yaml` edited as text (comments, order, flow style kept; strings quoted), validated, then written with the decision in one `RecordTransaction` | FR-006, FR-007 |
| refusal | a named finding, and no file changed | FR-003, FR-006 |

The check's findings are listed in research R12.

### Record transaction

A store-level unit of several file writes (FR-006, FR-080, FR-081). It is a function of the store, not a wire
shape. Spec 001's `flow/.lock` and the separate writer lock `.benchhand/record-txn/lock` of the earlier design are
superseded by ADR-0026 and 005 FR-081: the whole transaction runs under the project lock (003 FR-069).

| Step | Rule |
| --- | --- |
| lock | take the project lock; a second writer waits up to its bound, then is refused with `record.busy` (003's `storage.busy`) |
| allocate | a new decision id is chosen under the lock, the next free `DR-###` |
| resolve | each target resolves under the record root, once, when it is staged, and is a regular file or absent, else `record.path_refused` and nothing is written. A target that resolves into `.benchhand/`, the lock included, or to the same file as another target, is refused the same way. The resolved file is the one journalled, written and restored. Transaction state under `.benchhand/` is read as found; a link placed there is not guarded against (accepted) |
| journal | write the journal, format `benchhand.record-txn.journal/2`, atomically to `.benchhand/record-txn/journal`: for each target its earlier bytes (or absent) and length, and the sha256 of its after-state (or absent) |
| write | replace each target whole, through a temporary file and a rename in its folder, or unlink it |
| commit | bump the generation, rename the journal away and sync its folder, then release the lock. Success is reported only after the sync |
| fail | before the commit rename: restore every earlier byte, remove every created file, bump the generation, then retire the journal the same way |

The generation is bumped on every journal retirement, after the last write or restore and before the rename. A
transaction syncs only `.benchhand/record-txn/`, each target's own folder and the parent of each folder it creates.
A crash and a power loss together, after a killed writer created a folder and before it synced that folder's
parent, can lose the folder; nothing else is deleted then, so that is an accepted gap (ADR-0026). The next
transaction or store open that finds a `/2` journal checks every target first: each must hold its earlier bytes or its
after-state, absent counting as a state. When one holds neither, it leaves everything untouched and refuses writes with
`record.recovery_conflict`, naming the paths. It checks each target again just before it restores it. An edit saved in the instant between that check and the replace can still be overwritten; recovery runs once at open, in milliseconds, so that is an accepted gap. Otherwise it restores the earlier bytes, bumps the generation and retires
the journal, and reports `record.transaction_recovered` (info). A journal of the previous release, in format
`benchhand.record-txn.journal/1`, records no after-state: it is restored as before, without the conflict check and
without refusing it, for that one upgrade only (FR-081, ADR-0026 cut 15). A journal that doesn't parse, or an earlier copy whose
length differs, gives `record.transaction_unrecoverable`, naming the journal. A read through the store that finds a
journal reports `record.transaction_open` and reports no validity. `.benchhand/record-txn/` is recovery state, never a
cache (plan M17).

**Consistent reads** (FR-081). The generation is a counter in `.benchhand/record-txn/generation`, which only a writer
under the lock changes, on every journal retirement. A multi-file read checks for an open journal and then samples the
generation before its first file, and does the same in that order after its last. An open journal at the close, or a
changed generation, means a transaction was open or retired during the read: the reader reads once more, and a second
change gives `record.read_inconsistent` (error) and no validity. A reader needs no write access and takes no lock.

**Regular files only** (FR-080). The store and the artifact reader refuse a target that resolves outside the record
root, and read only regular files up to the fixed text cap (4 MiB), through the shared containment and bounded
regular-file read helpers (003 FR-063). A folder, FIFO or device is refused with `record.path_refused` before any
read, without blocking. The one-component-at-a-time no-follow walk of the earlier design is superseded by ADR-0026.

`save_document_text(root, spec, text)` validates the text against its contract, resolves the target as above, and
writes it through a temporary file and a rename.

### Limits and safe text

- **Work bounds** (FR-083): the bytes, depth and alias limits of each file read are the shared reader's, from
  spec 003 (`bhn-fn9s`) or spec 007 (`bhn-zbq2`). Whichever of them and this spec lands first adds them as named
  constants: 4 MiB per file, nesting depth 64, 1,000 alias expansions (FR-083, ADR-0024 amendment). `check_profile` reads at most `PROFILE_PART_FILE_LIMIT`
  (2 000) part files, counted once per read pass from the one set of part files that pass reads. Past a bound: one `record.work_limit` (error), naming the document and the bound, and no pass.
- **Finding count** (FR-083): bounded by the work bounds, with no limit of its own. No check gives two findings of
  one code at one location. Each annotation finding sits at one set, one edit or one reference an edit names, and the
  reference bound counts each of them (a set's subject, and each edit's references or one for an edit with none, by
  the document's shape before any lookup), so there are at most `ANNOTATION_REFERENCE_LIMIT` of each code. Each profile finding sits at the product, at one question or at one part
  file read, so there are at most `PROFILE_PART_FILE_LIMIT` of each per-part code.
- **Journal size** (FR-081): a transaction's journal has one fixed cap, `MAX_JOURNAL_BYTES` (64 MiB), the size a
  recovery reads. A save whose serialized journal would pass it is refused with `record.transaction_too_large`
  before the journal is written or any target touched, and a staged file past the 4 MiB text cap with
  `record.too_large`, so a recovery can always read the journal and recognise each after-state.
  `record.max_journal_entries` and `record.max_journal_bytes` stay retired (ADR-0024 amendment): no `settings.*`
  finding applies. Recovery refuses only as FR-081 says: `record.recovery_conflict`, or
  `record.transaction_unrecoverable` for a journal past the cap, one that doesn't parse, or an earlier copy whose
  length differs.
- **Safe text** (FR-082): a finding names a field by its location (a JSON Pointer), with a code and safe labels (a PN, an
  id). It may quote a rejected scalar value, cut to the quote bound, and never quotes a whole object or array or the value of a URL field. There is
  no credential-name exception and no `record.url_credentials` warning (FR-082, ADR-0026). The URL fields this spec
  adds refuse userinfo by pattern (`Common.public_url`, `HttpsUrl`).
- **No free text in the profile input** (FR-082): each answer takes its field's enum, boolean or number
  (`contracts/record/product.tsp:225` to `:300`), and the decision id its `DR-###` pattern. A string where a field
  takes none, such as a pasted credential, is refused as `record.schema` at the answer's pointer. The refusal
  may quote the rejected string, cut to the quote bound, and the recording writes nothing.

### Calibration selection result

The winning calibration, its basis (`measured`, `supplier` or `guideline`), and the figure. A result that cites the
figure states the basis (FR-020). Phase 4 process checks consume it.

## State transitions

There is no stored state machine. The fidelity basis is derived each time it is read. A recorded profile is replaced
as a whole under a new decision (FR-005).
