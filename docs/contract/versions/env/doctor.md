# `env/doctor` version history

`env/doctor.schema.json` (version `0.1.0`) is provisional. Its root, `DoctorInput`, holds the arguments of `env.doctor`, which `benchhand doctor` and the MCP tool share (spec 009, FR-019 to FR-031). The root carries the `envDoctorTool` descriptor, and the payload is `DoctorReport`. The report's `status` is `pass`, `fail` or `unknown`, and it covers the required checks only (FR-022):

- `fail` when a required check fails;
- otherwise `unknown` when a required check is unknown, or when every required check is skipped;
- otherwise `pass`. A required check that warns or is skipped counts toward `pass`.

An optional check never changes the status, and FreeCAD's check is optional (FR-028). An aggregate that couldn't be assessed is `unknown`, the envelope's shared verdict, and never `not_assessed`. Each `DoctorCheck` has a status from `CheckStatus`. An `if` and `then` ask a `skip` or an `unknown` for its `reason`, and a second pair asks a `warn`, a `fail` or an `unknown` for its `fix`. A check's `id` follows the finding code's segments, so `doctor.<id>.<status>` is a finding code. The doctor service maps a provider name's hyphens to underscores. Version `0.1.0` holds no warm-up state, because spec 010's state model hadn't merged; `0.2.0` adds it. The generated Python model leaves out the conditionals. Migration note: none, because the contract is new.

`env/doctor.schema.json` 0.2.0 adds the optional `warm` to `DoctorCheck`, the warm-up state of a provider environment (spec 009, FR-024; ledger 009-M6; bead `bhn-84ii`). It is a `$ref` to `provider/warm-state.schema.json`'s `WarmState`, which spec 010 owns, and no field of it is copied here. Only an environment check (`provider.environment.<name>`) carries it. A check without `warm` is valid as before, so the schema accepts every instance that `0.1.0` accepted. This is an additive minor change. Migration note: none, because the field is optional and no reader of `0.1.0` needs it.
