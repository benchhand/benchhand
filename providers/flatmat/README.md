# sheet-flatmat

The sheet provider. It serves one hook, `cad-app/unfold`, and unfolds a folded sheet-metal part with [flatmat](https://pypi.org/project/flatmat/), pinned to exactly 0.2.1 ([CAD-libraries](../../docs/design/cad-libraries-2026-11-27.md) D-44, amended 2026-12-16).

- **Input:** `CadAppUnfoldInput`. It names the part's STEP, the K model, where the DXF goes beneath the request's `outDir`, and optionally a `check` block.
- **Output:** `CadAppUnfoldOutput`. It holds the thickness, the flat size and area, a bend table with each bend's id, flatmat's warnings, the K model's name, the DXF readback and, with a `check` block, the check's output. Every number is rounded to 6 decimal places.
- **Artifact:** the DXF, with role `dxf`.

## The K model

The input gives exactly one of `kFactor` (a scalar), `kTable` (rows of `rOverT` and `k`, ascending, at most 64) and `kStandard: "din6935"`. A request with none, or with two, is refused with `invalid-params`, as is a table whose rows don't ascend strictly. A table is interpolated linearly between its rows. A bend whose r/t lies outside it gets the nearest row's K and flatmat's `K_EXTRAPOLATED` warning; a bend under DIN 6935's range gets `K_OUTSIDE_STANDARD`. Either warning makes the call `unknown`, never a pass. A bend exactly on the lowest or highest row isn't outside the table. DIN 6935's `k` is halved to K.

## The check block

With `check`, the provider runs `flatmat.check` on the flat pattern, and `plan_bends` when `sequence` is true and `tooling` names the press brake's tools. Without `tooling` the bend order isn't searched. flatmat would fold the part against generic tools of its own, and a plan against tools the machine may not have is no evidence about it. `check` gives the material's figures (the provider has no table of its own), and may give the press brake's `tooling` (flatmat's catalogue names), `maxForceKn`, `rollingDirectionDeg`, `ruleOverrides` (flatmat's rule figures, in camelCase) and `disabledRules`. A name or code flatmat doesn't have is refused with `invalid-params`. The output's `check` holds:

- `findings`: flatmat's findings with their code, severity, message, bend and place;
- `bends`: for each bend, the die's V, the air-bent radius, the force, the shortest flange asked for and the two flanges measured;
- `sequence`: the bend plan, with its order and steps, the collisions that block a bend (bend, tool and angle), the bends it left unchecked (hems, joggles and lances) and the node count. At flatmat's limit of 2000 nodes the search was cut short;
- `notRun`: each rule that lacked an input (`check.maxForceKn` for tonnage, `check.tooling` for the tool angle and length rules, `check.sequence` or `check.tooling` for collisions) or that `disabledRules` named, with what it needed. A finding list is no evidence for a rule listed here.

The check doesn't change the call's coverage: the plugin judges the findings.

## The DXF readback

The provider reads its own DXF back with ezdxf before it answers, and compares it with the flat pattern:

- `$INSUNITS` is millimetres;
- every entity is on one of flatmat's layers, of a type flatmat draws there: a polyline on `OUTER`, or a line on a layer of its own, is a problem;
- every point lies on the drawing plane, z = 0, with arcs and circles read through their object coordinate system, so a flipped extrusion moves the hole it belongs to;
- `OUTER` and `INNER` hold one curve per segment of the pattern's loops, so a duplicated cut shows;
- on `OUTER` and on `INNER`, no two lines run along one line and no two arcs along one circle for more than 0.0005 mm. This is checked before the line work is joined. A pattern edge of lines from 0 to 6 and 6 to 10, drawn as lines from 0 to 6 and 4 to 10, keeps its count and its union, but a cutter would cut 4 to 6 twice;
- the `OUTER` layer closes into one ring within 0.0005 mm of the pattern's outline, and the `INNER` layer holds the pattern's holes and slits within the same;
- the outline's box is the flat size within 0.001 mm, and its area less the holes' is the flat area within 0.01 %;
- every bend line is on the right layer at the right place, and every bend has its label at the middle of its first line.

The result is the output's `readback`, `{agrees, problems}`. Any problem makes the call a `fail`, whatever flatmat said, and the DXF is still listed so a reviewer can open it. The readback is bounded. A DXF over 64 MiB (`MAX_DXF_BYTES`) isn't read back. One over 50,000 entities, 2,000,000 sampled points or 2,000,000 pairs of curves looked at for an overlap is one problem, `too-complex`. Neither is published, because the provider couldn't compare it with the pattern. A DXF whose geometry can't be sampled is one problem too. The form and engraving layers and the feature text are checked for their layer and type only.

Cancel: flatmat has no cancel point. So each phase (the unfold and check, the DXF's write, its readback) runs with the request's cancel flag watched at every Python call of its thread. A cancel ends the phase within one call (`cancel.py`). The hook looks at the flag again before it publishes the DXF, so a cancelled call writes no artifact.

flatmat's answer sets the coverage:

| flatmat | Coverage | Output | DXF |
| --- | --- | --- | --- |
| refuses the part, for example because it isn't sheet metal | `fail`, with flatmat's code and message | none | none |
| unfolds it with warnings, such as a sharp bend with an assumed radius | `unknown`, with the warning codes | yes | yes |
| unfolds it with no warnings, and the DXF reads back as the pattern | `pass` | yes | yes |
| the DXF's readback disagrees with the flat pattern | `fail`, with the first problem | yes | yes |
| the DXF is over the read cap or the readback's budget | `fail`, with that problem | yes | none |

The provider refuses a request with `invalid-params` before flatmat or OCP reads anything, in these cases:

- The input breaks `CadAppUnfoldInput`, or doesn't name exactly one K model. The provider drops the properties that the definition doesn't name, as a receiver does (protocol section 9), and then checks the rest. The error names the violation's schema path in `data.detail.schemaPath`.
- The input names a `flatStep`. flatmat 0.2.1 has no flat STEP export, and the provider doesn't extrude one yet.
- `dxf` isn't a plain path beneath `outDir`, or a part of it beneath `outDir` is a symbolic link. The host doesn't follow a link when it reads an artifact.
- `step` isn't a readable regular file, or is over 256 MiB (`MAX_STEP_BYTES`). A link, a pipe or a device is refused.

flatmat writes the DXF to a new file under `outDir`, created with `O_EXCL`. The provider reads that file back, deletes it and puts the DXF's bytes in their canonical order. Then it writes the bytes to a second new file beside the destination, and renames that file onto the destination.

The provider requires the `artifacts` feature. A host that doesn't offer it gets `required-feature-missing` from `initialize`. The provider takes one request at a time, because OCP's STEP reader keeps global state.

## Negotiation

The provider lists the optional feature `rich-unfold` in its `initialize` reply (design-v8.7 §6 Sheet metal, C-24). The host sends `kTable`, `kStandard` and `check` only to a provider that lists it. To an older provider it sends only a scalar-K request without a check. It doesn't send any other request, and the call is UNKNOWN with `sheet.provider_outdated` and the fields that needed the feature in `detail.needs` (`benchhand_core/providers/unfold.py`). An older provider would drop those fields and unfold with a K of its own, and its missing findings list must never read as zero findings. The provider needs nothing from a host that doesn't offer the feature. An older host sends `step`, `kFactor` and `dxf`, and the provider unfolds them as before. It checks the session's negotiated features too: a `kTable`, `kStandard` or `check` from a host that didn't offer `rich-unfold` is refused with `invalid-params` before flatmat runs, since such a host can't read the evidence the reply would carry.

## Why its own package

This is a small, single-purpose provider rather than a hook of the build123d kernel provider. That keeps flatmat's exact pin, and the OCP build that flatmat brings, out of every other environment. The folder is its own uv project with its own `uv.lock`. It isn't a member of the root workspace, so `uv sync --all-packages` never installs OCP.

It ships as the wheel `benchhand-flatmat`, the owner's PyPI name, and the provider id stays `sheet-flatmat` (C-15). Its version is its own, in `pyproject.toml`, not benchhand's, so an older provider can meet a newer host.

## Packaging

`requirements.txt`, beside the built-in manifest, is the lock the host builds the environment from. It holds an exact, hashed pin of every distribution. benchhand's own three come last: `benchhand-flatmat` at its own version, and `benchhand-contracts` and `benchhand-provider` at benchhand's, the placeholder `0.0.0`. Each is pinned at the empty file's sha256, which no wheel has.

- **A release** (`release.yml`, on a candidate or a stable tag) stamps the release version into `benchhand-contracts` and `benchhand-provider`, and sets each of the three pins to the sha256 of its release wheel, then the manifest's lock sha256 to the stamped lock's (`tools/release/release_gate/dist.py`, `stamp_own_lock`). It builds `benchhand-flatmat` by path, `uv build providers/flatmat`, because it is outside the workspace. `check-dist` checks the built `benchhand-core` wheel's manifest and lock against the built wheels. The release publishes the wheel and sdist with the others.
- **An installed candidate** of rc.1 to rc.9 has the three wheels on no index; from rc.10 an approved candidate upload puts them on PyPI (docs/release/candidates.md, PyPI). The host's wheel folder, `BENCHHAND_WHEELHOUSE`, names the downloaded wheels, and the build passes it to `uv pip sync --require-hashes` as `--find-links`, so each pin installs the wheel its sha256 names (docs/release/candidates.md, Install a candidate). The host's own environment never holds `benchhand-flatmat`, flatmat or OCP. `tests/test_release_providers.py` stamps and builds a copy of the checkout as the release does, installs the host outside it with fresh caches and unfolds BRK-0001 through the installed host.
- **From a source checkout** the host builds those three wheels from the checkout and pins each by its sha256 in place of the placeholder (`benchhand_core/freecad/workspace.py`, `uv_lock_with_workspace_wheels`). Only the lock of a built-in provider that `CHECKOUT_PROVIDERS` names, at the manifest it names in the checkout, is rewritten, and only its pins at the empty file's sha256 of the distributions that entry lists: a listed or installed provider's lock reaches the builder as it is, whatever version it pins. A lock without placeholder pins, such as a release's, is built as it is. An installed release refuses a placeholder pin, so it never installs an unchecked wheel.
- **The supply-chain audit** reads `uv.lock` in this folder, which names every distribution the lock pins: pip-audit leaves out benchhand's own path packages, which have no version, and audits the rest. The built-in `requirements.txt` is derived from it, a test keeps the two in step, and the audit leaves it out, since its pins of benchhand's own distributions are on no index (`.github/workflows/security.yml`).

## Layout

- `packages/benchhand-core/src/benchhand_core/providers/builtin/sheet-flatmat/benchhand-provider.toml`: the manifest, a built-in one that discovery reads as package data. Its command is `python -m benchhand_flatmat`, and its environment is `uv` with a hashed lock, `requirements.txt` beside it, written by `lock.py` from `uv.lock`. The lock pins benchhand's own three distributions as the Packaging section says.
- `src/benchhand_flatmat/provider.py`: the hook. `kmodel.py` reads the K model, `check.py` runs flatmat's rules and bend search, `readback.py` reads the DXF back (`overlap.py` finds curves cut twice) and `cancel.py` stops flatmat's work on a cancel.
- `tests/`: the provider process run through the conformance kit, with STEP parts that OCP writes at test time. `tests/fixtures/BRK-0001.step` is `sheet-bracket`'s part, as CadQuery builds it from `tests/fixtures/sheet-bracket/parts/BRK-0001/model.py`. `tests/test_plugin_recordings.py` unfolds the parts of the sheet plugin's cases (`tests/fixtures/`, written by `make_variants.py`) with the plugin's own requests and holds each reply equal to the one `packages/benchhand-core/tests/process/sheet_unfolds.json` hands the plugin's tests; `BENCHHAND_RECORD_UNFOLDS=1` rewrites them. `tests/test_wheelhouse.py` builds the three wheels into a wheelhouse, stamps a copy of the lock with the release's function, installs it into a venv in an empty folder and unfolds BRK-0001 from there.

## Tests

```sh
task provider-flatmat
```

The task runs `uv run --project providers/flatmat --locked pytest`. `task check` and CI run it too. `task provider-conformance` lists this provider as skipped, because flatmat and OCP exist only in its own project; `tests/test_kit_cases.py` runs every case of the kit against it there, with the inputs of real parts. CI runs the suite on Linux x86-64 in the `provider-conformance` job and on macOS arm64 in `macos.yml`. `packages/benchhand-core/tests/api/test_sheet_flatmat_host.py`, a `wheel` test, starts the provider through the real provider host from the shipped manifest and lock. CI's `wheels` job and `macos.yml` run it.

## Bumping flatmat

1. Read flatmat's changelog between the pinned release and the new one. Look for changes to refusal and warning codes (`flatmat.Code`), to the bend kinds (`flatmat.model.BendKind`), to `FlatPattern`, and to `write_dxf`.
2. In `pyproject.toml`, change `flatmat==0.2.1` to the new exact version. `git grep -n '0\.2\.1' providers/flatmat docs` lists the other places that name the version.
3. Run `uv lock --project providers/flatmat`.
4. Run `uv run --project providers/flatmat python providers/flatmat/lock.py`. It rewrites `requirements.txt` beside the manifest and the manifest's `sha256`.
5. Bump `version` in `pyproject.toml`, in `benchhand-provider.toml` and in `provider.py` (`VERSION`), so the provider's stamp shows the change. Run `uv lock --project providers/flatmat` and `lock.py` again, because the lock pins `benchhand-flatmat` at that version.
6. Run `task provider-flatmat`. Each expected value in `tests/test_unfold.py` is flatmat's own answer. When one changes, check the new value against the analytic flat length of the part (`tests/parts.py`). Change the test only when the new value is the right one, and give the reason in the commit.
7. If the bend kinds changed, change the `CadAppUnfoldBend` kind enum in `contracts/provider/protocol.tsp` and run `task contracts`. `test_the_contracts_bend_kinds_are_flatmats_bend_kinds` fails until they agree.

## Not built yet

- The flat STEP, extruded from the pattern's outline and holes.
- The golden fixtures for the five trial parts and a vendor STEP, with FreeCAD SheetMetal as the oracle.
- A probe of formed features.
