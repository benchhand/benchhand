# sheet-flatmat

The sheet provider. It serves one hook, `cad-app/unfold`, and unfolds a folded sheet-metal part with [flatmat](https://pypi.org/project/flatmat/), pinned to exactly 0.2.1 ([CAD-libraries](../../docs/design/cad-libraries-2026-11-27.md) D-44, amended 2026-12-16).

- **Input:** `CadAppUnfoldInput`. It names the part's STEP, the K-factor and where the DXF goes, beneath the request's `outDir`.
- **Output:** `CadAppUnfoldOutput`. It holds the thickness, the flat size and area, a bend table and flatmat's warnings. Every number is rounded to 6 decimal places.
- **Artifact:** the DXF, with role `dxf`.

flatmat's answer sets the coverage:

| flatmat | Coverage | Output | DXF |
| --- | --- | --- | --- |
| refuses the part, for example because it isn't sheet metal | `fail`, with flatmat's code and message | none | none |
| unfolds it with warnings, such as a sharp bend with an assumed radius | `unknown`, with the warning codes | yes | yes |
| unfolds it with no warnings | `pass` | yes | yes |

The provider refuses a request with `invalid-params` in three cases:

- the input breaks `CadAppUnfoldInput`;
- `dxf` isn't a plain path beneath `outDir`;
- the input names a `flatStep`. flatmat 0.2.1 has no flat STEP export, and the provider doesn't extrude one yet.

It takes one request at a time, because OCP's STEP reader keeps global state.

## Why its own package

This is a small, single-purpose provider rather than a hook of the build123d kernel provider. That keeps flatmat's exact pin, and the OCP build that flatmat brings, out of every other environment. The folder is its own uv project with its own `uv.lock`. It isn't a member of the root workspace, so `uv sync --all-packages` never installs OCP.

## Layout

- `benchhand-provider.toml`: the manifest. Its command is `python -m benchhand_sheet_flatmat`, and its environment is `uv` with a hashed lock.
- `src/benchhand_sheet_flatmat/provider.py`: the hook.
- `locks/requirements.txt`: the lock that the manifest names, written by `lock.py` from `uv.lock`.
- `tests/`: the provider process run through the conformance kit, with STEP parts that OCP writes at test time.

## Tests

```sh
just provider-sheet-flatmat
```

The recipe runs `uv run --project providers/sheet-flatmat --locked pytest`. `just check` and CI run it too.

## Bumping flatmat

1. Read flatmat's changelog between the pinned release and the new one. Look for changes to refusal and warning codes (`flatmat.Code`), to the bend kinds (`flatmat.model.BendKind`), to `FlatPattern`, and to `write_dxf`.
2. In `pyproject.toml`, change `flatmat==0.2.1` to the new exact version. `git grep -n '0\.2\.1' providers/sheet-flatmat docs` lists the other places that name the version.
3. Run `uv lock --project providers/sheet-flatmat`.
4. Run `uv run --project providers/sheet-flatmat python providers/sheet-flatmat/lock.py`. It rewrites `locks/requirements.txt` and the manifest's `sha256`.
5. Bump `version` in `pyproject.toml`, in `benchhand-provider.toml` and in `provider.py` (`VERSION`), so the provider's stamp shows the change.
6. Run `just provider-sheet-flatmat`. Each expected value in `tests/test_unfold.py` is flatmat's own answer. When one changes, check the new value against the analytic flat length of the part (`tests/parts.py`). Change the test only when the new value is the right one, and give the reason in the commit.
7. If the bend kinds changed, change the `CadAppUnfoldBend` kind enum in `contracts/provider/protocol.tsp` and run `just contracts`. `test_the_contracts_bend_kinds_are_flatmats_bend_kinds` fails until they agree.

## Not built yet

- The flat STEP, extruded from the pattern's outline and holes.
- The conformance kit's `call`, `coverage`, cancellation and timeout cases. These need the kit to name `outDir` in its inputs, and a slow input. Once the kit can do that, the manifest moves under `benchhand_core/providers/builtin/`, where `just provider-conformance` runs it.
- The golden fixtures for the five trial parts and a vendor STEP, with FreeCAD SheetMetal as the oracle.
- A probe of formed features.
