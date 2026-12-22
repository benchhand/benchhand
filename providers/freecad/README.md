# benchhand-freecad

The FreeCAD provider of benchhand (spec 015, FR-026, FR-060): the built-in `cad-app` provider that runs under FreeCAD's bundled Python and speaks provider protocol 1. It is MPL-2.0, and list item 42's release workflow publishes it to PyPI at every benchhand release, at benchhand's exact version. The first publish is an owner action.

## Layout

- `pyproject.toml`: the distribution, `requires-python >=3.11` because FreeCAD 1.1.4 bundles CPython 3.11. It depends on `benchhand-provider` only. The root workspace lists it by name (`providers/freecad`), not by a `providers/*` glob, so `providers/sheet-flatmat` stays its own uv project.
- `src/benchhand_cad_app_freecad/`: the provider. `__main__.py` is the entry point, `provider.py` registers the `probe` cli entry. `hooks/` is empty: the hook specs add drawing, assembly and unfold, and no `cad-app` params or results are defined here (FR-032). Importing the package imports neither FreeCAD nor the provider runtime; `main()` loads the runtime.
- `src/benchhand_cad_app_freecad/runner.py`, `job_guard.py` and `job_main.py`: the job runner. Each hook call runs its FreeCAD work as one `freecadcmd` job of its own, led by the watchdog `job_guard.py` in a process group and session of its own, with its spec and result in a scratch folder private to the call. `job_main.py` is the job's side: a hook's job script hands it its body, and it writes the result atomically (FR-027 to FR-031, FR-062, FR-066 to FR-068). `run_job` takes the selected `freecad` environment's root explicitly. It runs the job with `PYTHONPATH` at its `site/` and `PYTHONDONTWRITEBYTECODE=1`, and links its `Mod/` (FR-069). `main(environment)` reads the runtime report's addons from that environment's `addons.json`, which the environment build writes with its key. A record whose key isn't the one in the environment's marker, or that isn't a regular file under its cap, starts no provider.
- `tests/cad_app/`: a test-only `cad-app` provider on the runner, its manifest `freecad-test.toml` and the kit inputs beside it, which never ship (FR-056). `task provider-conformance -- --manifest providers/freecad/tests/cad_app/freecad-test.toml` runs the conformance kit against it with a `freecadcmd` on `PATH`; the tests make a stand-in one (`tests/freecad_stand_in.py`). A test selects the provider's environment through `BENCHHAND_FREECAD_TEST_ENVIRONMENT`; without it the test provider makes an empty one.
- `lock/`: the lock project and its `uv.lock`: the packages `benchhand-provider` and `benchhand-contracts` bring, resolved for CPython 3.11 on Linux x86_64, Linux aarch64 and macOS arm64, each with the sha256 of every wheel.

## Manifest and lock

The manifest has one source: `packages/benchhand-core/src/benchhand_core/providers/builtin/freecad/benchhand-provider.toml`. Spec 010's built-in discovery reads it as package data from an installed `benchhand-core` wheel, so no copy lives here. It declares the kind `cli` with the entry `probe`, the environment `freecad` and `needs.freecad`, and it isn't resident (FR-043, FR-056). Its `version` is this distribution's version (FR-060).

`requirements.lock` beside the manifest is the export of `lock/uv.lock`, followed by `benchhand-freecad`, `benchhand-provider` and `benchhand-contracts`, each pinned at benchhand's exact version (FR-060). The committed version is the placeholder `0.0.0`, with the empty file's sha256, which no wheel has. A release stamps the manifest's version, and each pin's version and release wheel's sha256, beside the provider project (`tools/release/release_gate/dist.py`), and `check-dist` checks them against the built wheels. In development and CI the environment build takes wheels built from the workspace members (`FreecadEnvironment.workspace_wheels`) and puts each in place of its pinned entry, after the lock's sha256 is checked; a wheel at another version than the pin is refused.

```sh
task freecad-lock           # uv lock, export requirements.lock and set the manifest's sha256
task freecad-lock -- --check   # exits 1 when either has drifted
```
