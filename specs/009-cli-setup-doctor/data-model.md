<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: CLI, setup and doctor

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that
[plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape
may be copied from here into code (ADR-0017). Field names below are the planned TypeSpec names.

## Wire entities, which have contracts

### Configuration file

Source: `contracts/config/benchhand.tsp`, namespace `Config.Benchhand`, model `BenchhandConfig`. One instance is
the merged content of the user's and the project's `benchhand.toml`.

| Table | Model | Owner | FR |
| --- | --- | --- | --- |
| `audit` | `Tool.Audit.AuditSettings`: `retention_days`, default 30 | spec 011 | FR-062 |
| `jobs` | `Jobs.Job.JobSettings`: `journal_retention_days`, default 30 | spec 004 | FR-062 |
| `providers` | spec 010's provider settings model: the provider list, the selection (`select`) and the deadline overrides | spec 010 | FR-062 |

Rules:

- Every table is optional. A missing table, or a missing file, gives that owner's defaults (FR-063).
- The object is closed: an unknown table or key fails the contract, so a typo is a finding.
- Each file is validated on its own as a partial config before the merge, so a valid project value can't hide
  a broken user value (FR-063).
- The project's file overrides the user's, per key within a table (FR-061).
- The project's file may narrow the providers it uses with `providers.select`, a list of provider names, and
  override their deadlines. No key means every authorized provider; an empty list selects none; a refused item
  is dropped and the key still counts as set, so a refusal never widens the selection. Selection only narrows:
  it authorizes nothing. A manifest location that only the project's file names stays unstarted until the
  user's file authorizes it (FR-061). Spec 010's discovery enforces it, and applies the selection by manifest
  name.
- A later spec adds its table as a minor version, such as spec 42's `container`.
- Each finding names the file, the line, the key and the expected type, and never copies the value (FR-063,
  FR-065, research R6).
- Superseded by ADR-0026: `load_config` no longer checks links. It reads each file once, as a regular file up to
  the fixed text cap, and raises no `settings.outside_roots` finding. The text below stays as history. `load_config` checks each path, links followed, before the read. A file that leads outside the folder that
  holds it is never read. The finding is `settings.outside_roots` (provisional wording). Its fix says to
  replace the link with the file, or to move the file inside that folder. The refused file contributes no
  settings, and the values of the other valid layer still apply, so its keys take their defaults only where no
  other layer sets them (FR-058, FR-061, FR-063, FR-065).
- A field that is a registered limit takes its default and its minimum from its owner's model. The registry
  adds its ceiling. A layer's value outside the range is refused per layer. Precedence is plain, so a project's
  value overrides the user's within the range (FR-071 to FR-074, research R16; superseded by ADR-0026: the
  `project_may_raise` field and the ignoring of a project's raise).
- `config set` writes a file through `tomlkit`, which keeps its comments and layout
  (FR-075).

### Limit list

Source: `contracts/config/limits.tsp`, namespace `Config.Limits`. `LimitListInput` carries `config.list`;
`LimitGetInput` adds `name` and carries `config.get`; `LimitSetInput` adds `name`, `value` and `target`
(`user` or `project`) and carries `config.set`. The payload of all three is `LimitList`, whose `limits` field
holds one `LimitReport` per limit, sorted by name. `get` and `set` return the one limit.

`LimitReport`:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `name` | `<table>.<field>` | the segment pattern, joined by one dot | FR-071 |
| `owner` | the spec that registered it | non-empty | FR-071 |
| `value` | the value in force | integer | FR-072 |
| `default`, `minimum`, `ceiling` | the entry's range | integers; `minimum` at most `default`, and `default` at most `ceiling` | FR-071 |
| `unit` | `bytes`, `entries`, `levels`, `seconds`, `milliseconds` or `days` | enum | FR-071 |
| `source` | `default`, `user`, `project` or `cli` | enum | FR-075 |
| `file` | the file that set it | for `user` and `project` only; shown by FR-065 | FR-075 |
| ~~`project_may_raise`~~ | Superseded by ADR-0026; see FR-074: no such field exists. A project's value overrides the user's within the range. | removed | FR-074 |

**The envelope**: `ok` with the list. `config.set` with a name no entry has, or a value out of range, gives
`refused` with `settings.limit_unknown` or `settings.limit_out_of_range`, and the file is unchanged (FR-075).
`settings.limit_project_raise` is superseded by ADR-0026; see FR-074.

### Provider trust (Removed, ADR-0026)

`benchhand provider trust`, the `provider.trust` descriptor and `contracts/config/trust.tsp` (`Config.Trust`,
`ProviderTrustInput`, `ProviderTrustResult`) are gone. A `PinnedManifest` entry in `providers.manifests` is read as
its path, its SHA-256 is ignored, and `settings.provider_pin_ignored` (info) appears once per process (FR-078). The
`Config.Trust` schema is deleted before the `v0.3.0` tag.

### Doctor input and report

Source: `contracts/env/doctor.tsp`, namespace `Env.Doctor`.

`DoctorInput`, which carries the `env.doctor` descriptor:

| Field | Meaning | Rule |
| --- | --- | --- |
| `allow_unsupported` | accept a FreeCAD that isn't on the supported list | optional boolean, default false; FR-029 |

`DoctorReport`, the payload:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `status` | `pass`, `fail` or `unknown` | folded from the required checks (below) | FR-022 |
| `checks` | the `DoctorCheck` list | in source order (research R7) | FR-019 |
| `results_unknown` | the run accepted an unsupported FreeCAD | true only with `allow_unsupported` and an unlisted version | FR-029 |
| `benchhand_version` | the running version | non-empty | FR-027 |
| `elapsed_ms` | the run's duration | integer, at least 0 | FR-027 |

`DoctorCheck`:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `id` | the check's stable id, such as `uv` or `provider.environment.kernel_cadquery` | the finding code's segment pattern | FR-019 |
| `title` | a short human name | non-empty | FR-026 |
| `owner` | the component that owns the check | non-empty, such as `provider-runtime` | FR-030 |
| `required` | whether the check counts toward the report | boolean | FR-020 |
| `status` | `pass`, `warn`, `fail`, `skip` or `unknown` | `CheckStatus` | FR-020 |
| `reason` | why it was skipped, or why it couldn't be assessed | required for `skip` and `unknown` | FR-020 |
| `fix` | the step that resolves it | required for `warn`, `fail` and `unknown`; never names mise | FR-021, FR-010 |
| `facts` | what the check found, as `{name, value}` text pairs, such as the FreeCAD version, its location and the supported versions | optional; names from the check's own list, and a location under the home folder shown as `~` | FR-028, FR-065 |
| `warm` | the environment's warm-up state, for environment checks | optional; spec 010's state model (plan M6) | FR-024 |

The conditional rules are `if`/`then` branches in the contract, as the envelope's are
(`contracts/envelope/envelope.tsp:22`).

**The fold** (FR-022): the report folds the required checks only. It is `fail` when a required check fails;
otherwise `unknown` when a required check is unknown, or when every required check is skipped; otherwise `pass`.
A required check that warns or is skipped counts toward `pass`. An optional check never changes the status,
whatever its own status, and still carries its finding and fix. The contract's doc comment says that the status
covers the required checks. The envelope's verdict is the report's status, so the exit code follows FR-006.

| Required checks | Optional checks | `status` |
| --- | --- | --- |
| one `fail` | any | `fail` |
| no `fail`, one `unknown` | any | `unknown` |
| all `skip` | any | `unknown` |
| each `pass`, `warn` or `skip`, at least one not `skip` | any, `unknown` and `fail` included | `pass` |

The FreeCAD check and the viewer's three.js check are optional (FR-028; research R7).

**The envelope**: status `ok`; verdict as above; payload the report; one finding for each check that isn't `pass`
or `skip`. The finding's code is `doctor.<check id>.<status>`, its severity is `error` for a failed required
check and `warning` otherwise, its `subject` is the check id, and its `action` is the check's fix. Spec 008's
builder orders them. Until spec 008's finding takes a `subject` with neither `path` nor `argument` (plan M1),
the checks stay in the payload only.

### Setup input and result

Source: `contracts/env/setup.tsp`, namespace `Env.Setup`.

`SetupInput`, which carries the `env.setup` descriptor:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `apply` | run the plan, not only report it | boolean, default false | FR-032 |
| `consent` | the user agreed to the plan | boolean, default false; `apply` without it is refused | FR-033 |
| `download_freecad` | the user agreed to the FreeCAD download | boolean, default false; needs `consent` | FR-033, FR-035 |
| `plan_sha256` | the digest of the plan the user reviewed | required with `apply`; `Provider.Protocol.Sha256` | FR-067 |

`SetupResult`, the payload:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `applied` | whether any step ran | boolean | FR-032 |
| `steps` | the `SetupStep` list, in plan order | empty when nothing is missing | FR-032 |
| `unavailable` | what stays unavailable, such as drawings, assemblies and FEA without FreeCAD | list of text, empty when nothing is | FR-035 |
| `project_root` | the project root the plan was made for, by its resolved path | shown by FR-065; the digest binds this resolved path | FR-067 |
| `plan_sha256` | the digest of the resolved project root path and the planned steps | spec 011's canonical digest of those two fields; `Provider.Protocol.Sha256` | FR-067 |

`SetupStep`:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `id` | the step's stable id, such as `freecad.download` | segment pattern | FR-032 |
| `title` | what the step does | non-empty | FR-032 |
| `reason` | why it is needed | non-empty | FR-032 |
| `downloads` | what it would fetch: a name, the source URL, the pinned SHA-256 and the size when known | optional list; each field shown before approval | FR-032, FR-067 |
| `destination` | where the step writes | shown by FR-065 before approval; absent for a manual step | FR-067 |
| `branch` | the branch that the main-line step records | required for the main-line step only | FR-067 |
| `kind` | `automatic` or `manual` | a manual step is printed, never run | FR-037 |
| `needs_freecad` | whether the step needs FreeCAD | boolean | FR-035 |
| `state` | `planned`, `done`, `skipped` or `failed` | see the state rules below | FR-035 |
| `skip_reason` | why it was skipped | required for `skipped` | FR-035 |
| `fix` | what to run next | required for `failed`; distinct per failure kind | FR-036 |

**Step states**: every step starts `planned`. With `apply` and `consent` it moves to `done` or `failed`. A step
moves to `skipped` when it needs FreeCAD and the download was declined, failed, or refused on its SHA-256, and when
its precondition doesn't hold, such as the main line step outside a git repository. A `manual` step stays
`planned`. Without consent, every step stays `planned`.

**The envelope**: `ok` for a plan or a run with no failed step. A declined download adds a warning finding. A
failed step gives `error` with its finding first. `apply` without `consent` gives `refused` with reason
`setup.consent_missing` and a next action whose text names `benchhand setup --yes`, with `needs_user: true`
(FR-033). An apply whose `plan_sha256` differs from the recomputed plan gives `refused` with reason
`setup.plan_changed` and the new plan as its payload, and no step runs (FR-067). A dry run, a decline and a
refusal make no setup change; the chain still writes its audit entry for each call (FR-070).

**Provisional setup findings** (from PR 134, bead bhn-yvp5; wording under owner review on bhn-xb05). The
planner adds these codes beyond the two above, until the owner settles them:

| Code | When | Message |
| --- | --- | --- |
| `setup.source_failed` | A step source raised while making its plan, or gave a step the contract refuses. The planner refuses the planning call and any apply, and keeps none of that source's steps. | A setup step source couldn't plan its steps (errno or exception name), so the plan isn't complete. |
| `setup.step_failed` | A step's source raised while it ran, or gave an outcome the planner doesn't know. Only that step fails. | The step (step id) failed (errno or exception name). |
| `setup.root_unreadable` | Superseded by ADR-0026; see FR-067: the digest binds the resolved project root path and the steps, so no identity read exists and this finding is not raised. | Not shown. |
| `setup.freecad_declined` | The user declined the FreeCAD download. This warning's action names both ways to add FreeCAD later. | The FreeCAD download was declined, so drawings, assemblies and FEA stay unavailable until a supported FreeCAD is present. |

### Warm-up (Phase 4)

Source: `contracts/env/warm.tsp`, namespace `Env.Warm`. `WarmInput` is `Tool.Descriptor.NoArguments` and carries
the `env.warm` descriptor. `WarmReport` holds `environments`, one entry per provider environment:

| Field | Meaning | Rule |
| --- | --- | --- |
| `environment` | the provider whose environment this is | `Provider.Manifest.ProviderName` |
| `warm` | the environment's warm-up state and progress | spec 010's `Provider.Warm.WarmState` (plan M6): `state` is `missing`, `running`, `stopped` or `finished`; `progress` is optional, one line, and only for a running warm-up |
| `reused` | the call found the warm-up already running and started no second one | boolean, a separate flag beside `warm`; FR-024. A reused entry's `warm.state` is never `missing` |

### Rules compile

Source: `contracts/rules/compile.tsp`, namespace `Rules.Compile`.

`RulesCompileInput`, which carries the `rules.compile` descriptor:

| Field | Meaning | Rule |
| --- | --- | --- |
| `root` | the directory that holds the rule lists: a policy provider's package, benchhand's own `flow/`, or a project's `design/rules/` | non-empty |

`RulesCompilePayload`:

| Field | Meaning | Rule |
| --- | --- | --- |
| `bundles` | one compile result per list compiled, each spec 002's `Cel.Bundle.RuleListCompile` with reason `requested` | sorted by list; no field copied from spec 002 |

A list that fails gives a finding and no entry (FR-043). A missing or wrong-version compile tool gives
`infra.celcheck.missing` or `infra.celcheck.version` (research R9). A link out of `root`, or a run past the
limits of FR-069, gives a named finding and no bundle for the list or the run. A root under a project's
`design/rules/` runs spec 002's host compile, with origin `project`: each bundle goes under the
project's `.benchhand/rules/`, with no MAC and no key (FR-043). The command adds no finding code of its own for a project's list.

### Descriptors

Each input model carries its descriptor as a `const` typed by `Tool.Descriptor.ToolDescriptor`, with
`@extension("x-tool", …)` and `@extension("x-tool-payload", …)` (spec 011, R2). The values are in
[plan.md, Spec 011 conformance](plan.md#spec-011-conformance).

### Stub bodies (provisional)

Until each tool's bead builds its body, `benchhand_core/tools/wiring.py` binds a stub, so the registry loads
(011 FR-070). The stub ends the call in status `error` with one `tool.not_built` finding, "<tool> isn't built
yet", provisional wording. A refusal can't carry it: the envelope requires a next action on `refused`, and no
tool call fits. The stub reads and writes nothing. Each owner replaces its stub: `env.doctor` (bhn-95yf),
`env.setup` (bhn-wqqi), `rules.compile` (bhn-iby0).

## Runtime entities, which have no contract

| Entity | What it holds | Rule |
| --- | --- | --- |
| `Edge` | the flag decisions, the loaded configuration, the `--limit` values, the project root or none, the registry and the chain | built once in `main()`, before any command runs; a command that works on a project, run outside one, is refused with finding `cli.project_required`, exit 1, and a fix that names `--project`. Superseded by ADR-0026: configuration is read once, so a call never gets finding `cli.config_changed`; FR-011, FR-013, FR-058, FR-072 |
| `LimitEntry` | one registered limit: name, owner, settings field, ceiling, unit | declared once by its owner, in its `LIMITS` tuple; a name declared twice is refused at the registry's first read, and nothing is published; FR-071 |
| `LimitValue` | a limit's value for one command and its source | from `resolve_limits()`, with a finding per refused or ignored value; FR-072 to FR-074 |
| Command table | each fixed command with its role: launcher, admin, read-only, provider or dev | the names of FR-001; provider names that collide are refused; FR-053 |
| `READ_ONLY_COMMANDS` | the command words of FR-049 and the tool name of each | names only; checked against the catalogue and the registry; research R3 |
| Exit mapping | an envelope to 0, 1 or 2 | one function, to be documented in `docs/cli.md` (bhn-dgsa); `ok` with verdict `not_assessed` is 1, never a pass; 2 for an `error` whose first finding is under `infra.`; research R4 |
| Output rows | the stream, envelope and exit for each kind of outcome | the table of FR-064 |
| `CheckSource` | one owner's doctor checks | returns `DoctorCheck` results and never raises. An error inside it becomes `unknown` with the reason. It declares passive inspection or one named probe with its limits (FR-030, FR-066) |
| `StepSource` | one owner's setup steps | plans and runs its steps; reports each file it writes; adds its destinations and download identities to the plan digest; FR-067 |
| Consent | the answers at the prompt, or `--yes` | not stored; passed as `consent` and `download_freecad`, with the reviewed `plan_sha256` |

Every body reports the files it reads and the providers it calls to spec 011's `ToolReport` (FR-058):

- `env.doctor`: `benchhand.toml`, the provider manifests, the supported FreeCAD list, the host configurations, and
  `product.yaml` for the FEA gate;
- `env.setup`: the same, plus the managed files and `product.yaml` that it writes through spec 003;
- `env.warm`: the provider manifests and the providers whose environments it builds;
- `rules.compile`: each rule list and the environment profile manifest;
- `config.list`, `config.get` and `config.set`: each `benchhand.toml` read, and the one `set` writes;

A file outside the project, such as the user's `benchhand.toml`, is stamped under spec 011's named roots
`user-config`, `package` and `provider`, whose folders the edge sets in the call context (spec 011, FR-065).
