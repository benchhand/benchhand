# `flow/view` version history

`flow/view.schema.json` (version `0.2.0`) is provisional. `PhaseView` is the read-only data of one phase's view (spec 001, FR-066 and FR-067; [the flow delta](../../flow-hybrid-delta.md)). It is a `oneOf` of five variants, one per value of `flow/flow`'s `FlowPhaseView`, and `view` tells them apart. Each variant holds `phase`, a `$ref` to `flow/flow`'s `FlowPhase`. An `if`/`then` on the variant requires the phase's `view` to equal the variant's `view`, because FR-067 names one view for each phase. Each variant holds three more fields:

- `decisions_on_version`, each item a `gate_decision` or `design_decision` of `record/decision`;
- `accepted_not_verified`, each item a `flow/activation` `ResultFacts`;
- `findings_by_route`, each group naming an optional `flow/flow` `FlowActivity`, with at least one `flow/activation` `FindingFacts`. The builder groups the findings by `FindingFacts.activity`, which already holds the route table's result, and doesn't route them again. A group without an activity holds the findings that no route matches.

The obligations variant adds `record/requirements` and the rows of `record/verification-row`. The risks and options variant adds `record/requirements` and `record/manufacturing-selection`. The trials variant adds the trials of `record/trial` 0.1.0, each a `$ref` to its `trial`. Each field is a `$ref` to its owner, and every object is closed. The generated Python model drops the `if`/`then`, so a reader checks that the two tags agree with `benchhand_contracts.violations`. The Ajv validator checks it as well. The view holds record fields and the profile's labels, and no prose of its own. Several fields wait on contracts that aren't on `main` yet:

- `blockers` and `commitments` wait on `flow/transition` (`bhn-p7y1`).

Each joins in a later version. Which tool returns the view is still open. Migration note: none, because no file of this shape existed before.

`flow/view.schema.json` 0.2.0 adds the data of the iterations and coverage and packets variants, as FR-067 now names it (spec 001, FR-067 as amended 2026-12-03, and FR-072; bead `bhn-1w2n`). Each field is a `$ref` to its owner:

- The iterations and coverage variant adds `iterations`, each a `flow/activation` `ExpectedCheckFacts`, and `coverage`, each a `flow/activation` `ResultFacts`.
- The packets variant adds `packets`, each a `record/manufacturing-check-result`, at most 3,200. The packets are the ones spec 007's evidence reader validated. A refused packet stays a `packet.invalid` or `packet.unupgradable` finding in the envelope. 3,200 is the ceiling of the registry entry `flow.max_view_packets`, whose default is 200. It also adds the entry criteria, the facts FR-072 reads for an issue: `release_checks` (`ExpectedCheckFacts`), `release_results` (`ResultFacts`), `failed` (`CheckId`, each once) and `outputs` (`OutputFacts`).

The packets variant's `then` narrows each `release_checks` item to the `release` iteration, because a `$ref` takes no sibling constraint. The generated Python model drops that `then` as well. Every new field is required and may be empty. The change is breaking, made while the schema is provisional: the breaking-change check against `main` reports the newly required fields of the two variants. No builder gives the view yet, so no instance of `0.1.0` exists. Migration note: none.
