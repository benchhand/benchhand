---
title: Evidence
description: How check results become the evidence of a version, and how a requirement is credited from them.
sidebar:
  order: 2
---

The evidence of a version is its check results.
benchhand records no separate evidence file, ledger or assessment: a requirement is credited only by the results of checks that ran on a build of that version.

## Check results

Each check gives one [check result](/reference/contracts/process/check-result/) for each subject it ran on, such as a part number, a pair of occurrences or a joint.
A result has:

- `milestone`: `save`, `build` or `release`;
- `check` and `subject`;
- `status`: `pass`, `fail`, `warn`, `unknown` or `not_applicable`;
- `reason`, the code that says why, which a `not_applicable` result always has;
- `basis`, where a limit came from: `calibrated`, `machine` or `generic`;
- `measured`, the quantity, value and unit a check established, and `limit`, the bound it compared them with.

The results are kept in two places:

- **The save checks**, `schema`, `references` and `assembly_lint`, run at `version.save`, which returns them. The version holds them in `.benchhand/version/checks.json`.
- **The build checks** run in the build job, and the build holds them in its own `checks.json`. The agent reads a finished build with `jobs.result`. Only an `attach.outcome` of `attached` means that job attached a new build to the version; `kept` means an earlier build of the version is still the one in place.

The [checks contract](/reference/contracts/store/checks/) gives the file's shape.

## The expected set

Before it dispatches anything, a build works out every (check, subject) pair that applies to the version, whatever `flow.toml`'s lists say:

- a pair that ran gets its result;
- a pair that the `[build]` list leaves out is never credited. It usually reads `unknown` with `check.excluded`, but a pair that the registry declares inapplicable still reads `not_applicable` with its reason, and a `fail` stays a `fail`;
- a pair with no result reads `unknown` with `check.not_run`, or with `check.not_built` for an expected check that this benchhand doesn't build yet;
- a pair with two results is a `fail`.

Only a pair that the registry declares inapplicable, with its reason, can read `not_applicable`.
A check that returns `not_applicable` for any other pair reads `unknown`.
A summary over passes and unknowns is never a pass.
Read the status and reason that the build returns for each pair rather than inferring them, or a waiver, from `flow.toml`.

## What counts

| Status | Counts as |
|---|---|
| `pass` | evidence that the check's criterion holds for that subject |
| `fail` | evidence that it doesn't. A failed check is a fact about the design, and no waiver clears it. It doesn't by itself stop the build from being attached: only an `attach.outcome` of `attached` says this job attached a new build |
| `warn`, `unknown` | no evidence. The release can go ahead only with a waiver for that pair |
| `not_applicable` | nothing to show, with the reason. It needs no waiver |

A waiver turns an unknown into *waived*, never into a pass or a measurement.
[Process checks](/concepts/manufacturing/process-checks/#unknown-is-not-a-pass) lists the common reasons a process check reads unknown.

## How a requirement is credited

A requirement in `requirements.toml` says what a check measures, the bound, and which results verify it:

```toml
[REQ-001]
text = "The head weighs at most 50 g"
priority = "must"
quantity = "mass"
limit = { max = 50, unit = "g" }
verified_by = [{ check = "mass_target", subject = "LMP-0004" }]
```

The [requirements contract](/reference/contracts/project/requirements/) lists the fields.
`status = "met"` is your own statement, and the report shows it as asserted. Only the check results credit a requirement.

Each check declares the quantity it establishes:

| Check | Quantity | Kind |
|---|---|---|
| `mass_target` | `mass` | scalar |
| `fea.strength` | `safety_factor` | scalar, failure only |
| `fea.stiffness` | `displacement` | scalar |
| `joint_sweep` | `travel` | scalar |
| `motion.hold` | `drift` | scalar |
| `no_interference` | `interference` | predicate |
| `fdm.fits_build_volume` | `print_volume` | predicate |

A scalar check reports a measured value, which the requirement's `limit` bounds.
`fea.strength` is never `pass`, because it reads no stress inside its excluded zones. Its `fail` shows that a region fails, and it never credits a requirement.
A predicate check's own pass is the criterion.
Checks such as `readback`, `drawing.sheet` and the `sheet.*` checks establish no quantity, so a requirement can't be verified by them.

At release, `requirements_met` judges each `must` requirement on the build's results alone:

- **Measured, met** (`pass`): `verified_by` isn't empty, every pair is `pass` and establishes the requirement's `quantity`, and for a scalar every measured value lies within the limit.
- **Measured, not met** (`fail`, `requirement.not_met`): a pair fails, or a measured value lies outside the limit. A 60 g head that passes its own 60 g mass target still fails a requirement of at most 50 g.
- **Unknown**, in each of these cases:
  - the requirement has no `quantity`, or one that no check establishes;
  - `verified_by` is empty, or names a check that doesn't establish the quantity;
  - a scalar has no `limit`, or its limit is in a unit of another dimension;
  - a `min` on a value that its check reports only as an upper bound, or such a bound above the `max`, `requirement.bound_one_sided`. The nominal solid mass of a part printed below 100 % infill is such a bound. A bound below the `min` still fails the requirement, and the part's own target band doesn't decide it;
  - a pair is `unknown` or `warn`, or has no result.

The value and the limit are compared exactly, in the dimension's canonical unit.
A project with no `must` requirement gets one `not_applicable` result, with `requirement.no_must`.

The save check `references` reads the same bindings earlier, when you save: a pair whose check doesn't establish the quantity, a scalar with no limit, or a unit of another dimension shows there first.

## Facts the record states

Some facts aren't measured by any check:

- **Bought parts** are orderable by a `manufacturer` with its `mpn`, or by a `designation` that names a commodity item. `supplier` is optional metadata and sources nothing on its own: a part with only a `supplier` fails `references` with `part.sourcing_missing`, which blocks the release. A part with neither states `sourcing`: `status = "to_drawing"` orders it against its own `[drawing]` table, and `status = "unresolved"` with a `reason` says it can't be ordered yet. The `references` save check reads an unresolved part as `unknown` with `part.sourcing_unresolved`, so the release needs a waiver for it.
- **Existing parts**, the equipment the product fits to, are never made or bought. They default to the occurrence role `context`, stay out of the product's STEP, GLB and BOM, and are still in the scene that interference and sweeps run on.
- **A declared mass**, `[mass]` in `part.toml` with its value and source, is what the motion checks use for that part instead of one calculated from the geometry.

A physical test, such as an insert's pull-out, has no check in 0.3.0, so no requirement can be credited by one, and it has no pair to waive. `release.approve` refuses a waiver for a pair that `release.prepare` doesn't list, with `waiver.not_needed`.
Record the result in a decision. When `release.prepare`'s `waivable` lists the requirement's own `requirements_met` pair, waive that pair and cite the decision in the reason.
