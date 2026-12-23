# `record/annotations` version history

`record/annotations.schema.json` (version `0.2.0`) is provisional. Its root, `AnnotationEdits`, is `design/annotations.yaml`, the user's annotation edits (spec 005, FR-034 to FR-042 and FR-084; critique C7). The file is optional, and a record without it is valid (FR-042). The root requires `record_version` and `sets`, a map from a subject to that subject's edits. A subject is a part number or a subassembly id. An edit set holds at least one entry kind, and each kind is a list of edits:

- `groups`
- `callouts`
- `materials`
- `finishes`
- `notes`
- `welds`
- `assembly_steps`

Every edit requires `id`, a `record/common` `semantic_id`, and `op`:

- `add` requires `entry` and refuses `key`.
- `replace` requires `key` and `entry`.
- `remove` requires `key` and refuses `entry`.

Each kind has its own key:

- a group's `id`
- a callout's `target`
- a material's `body`
- a finish's `target`
- a weld's `joint`
- an assembly step's `step`

A note takes `op` `add` only. The entries:

- A `group` holds `id`, `kind`, and `members`, each a `record/assembly` `part_ref`. The kind is `subassembly`, `sourcing`, `reference` or `construction`.
- A sourcing group requires `sourcing`, and any other group refuses it. `sourcing.make_buy` refers to `record/part`'s `make_buy`. `sourcing.purchased_class` refers to `record/part`'s `purchased_class`, and needs `make_buy` `buy`. The contract copies neither.
- A `callout` holds `target` and `label`. The target is a `PN` with an optional `feature`, a `record/common` `target`. A feature comes with its `feature_kind`: `hole`, `thread`, `slot`, `fit` or `sealing_face`.
- A callout's `label` requires `PN`, `name`, `material` and `finish`.
- A `material` holds `body`, a `PN` with an optional `component`, and `material`.
- A `finish` holds `target`, a `PN` with an optional `feature`. It holds either a `roughness` or a named `process`. The roughness is a `common/quantity` `quantity` with `x-dimension` `length`.
- A `note` holds `scope`, `set` or one `group`, and `text`.
- A `weld` holds `joint`, an interface id or a `record/assembly` joint id, and its `callout` text.
- An `assembly_step` holds `number`, from 1, and `step`, a `record/common` `assembly_operation_id`. It also holds `adds` and `fasteners`. Each fastener is an occurrence with an optional `torque` with `x-dimension` `torque`.

The `$defs` entry `AnnotationSet` is the derived set of one subject. Phase 4's tools build it, and the record never stores it (FR-041). It requires `subject` and all seven lists, which may be empty. Each entry requires `origin`, `derived` or `edited`, and its `entry`. An edited entry requires `edit`, the id of the edit that made it, and a derived entry refuses one. The set leaves out an entry that an edit removed.

The schema can't state that an edit id appears once in its set. Validation refuses a repeat as `annotations.duplicate_id`. Validation also checks each edit against the record. A part, occurrence, feature, interface, joint or assembly step that an edit names and the record doesn't hold is `annotations.dangling_reference`, and the edit stays in the file. A material or label material that differs from the part record's is `annotations.material_mismatch`. A restated torque that differs from its assembly step's is `annotations.torque_mismatch`. A group member whose sourcing or role belongs in another group is `annotations.group_member`, and a callout kind the record doesn't give the feature is `annotations.callout_kind`. A replace or remove whose key no derived entry holds is `annotations.orphan_edit`, a warning, once the Phase 4 tools pass the derived set. Spec 005 owns the contract. Migration note: none, because no file of this shape existed before.
