# `record/selection-assessment` version history

`record/selection-assessment.schema.json` (version `0.2.0`) is provisional. It is the payload of `selection.assess`, which the tool computes from the record and never stores (spec 013, FR-007, FR-008 and FR-050). It requires `input_sha256`, `report_sha256`, `recorded`, `use_case`, `decisions` and `findings`, and refuses any other key. The parts:

- `recorded` is the recorded selection's status (`absent`, `not_assessed`, `assessed` or `confirmed`), its digest and decision when it has them, and `current`.
- `use_case` holds `ready`, each `missing` fact with its question and its `material_to_choice` and `safety_relevant` flags, and the ids of the open questions material to the choice or to safety.
- A decision names one `part`, its `candidates` and its `recommendation`. A candidate holds `id`, `route`, `material`, `evaluations` and `status` (`final`, `conditional` or `eliminated`).
- An evaluation judges a `subject`, which is a `requirement` or a hard `constraint`. A requirement's `id` must be a requirement id. Its `outcome` is `pass`, `fail`, `unknown` or `not_applicable`, and an `unknown` requires its `reason`. The item isn't `record/manufacturing-selection`'s evaluation item: that one allows `not_assessed`, requires `method` and refuses a reason on an unknown.
- The recommendation holds an optional `primary`, `conditional`, `reason` and `families_not_considered`, from the closed list `additive`, `hybrid`, `machined`, `purchased` and `sheet`.

The tool sorts decisions by part, candidates by id and evaluations by subject id; the schema doesn't check the order. Spec 013 owns it. Migration note: none, because no message of this shape existed before.
