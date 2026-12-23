# `record/service-scope` version history

`record/service-scope.schema.json` (version `0.2.0`) is provisional. It is the service-class table, which ships once as package data, `benchhand_core/record/evidence/data/service-scope.yaml` (spec 007, FR-032, research R2). It requires `always_in_scope`, a list of obligation family prefixes, and `classes`, which maps each service class to a `ServiceClassPolicy`. A policy requires five fields and refuses any other key:

- `families`, a list of family prefixes, or `all`
- `levels` and `claims`, each a non-empty set of `record/common`'s `evidence_level`
- `trial` and `waivers`, each a boolean

A class key must be a `record/common` `service_class`, and a `not` refuses `unknown`. That the keys are every other class is a loader rule, not a schema rule. The generated Python model drops the `not` and `uniqueItems`, so a reader checks the file with `benchhand_contracts.violations`. It is provisional because the prototype's PR #347 changes the service-class scope, and a port of that PR is expected to change the table. Spec 007 owns it. Migration note: none, because no record holds the table.
