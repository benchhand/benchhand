# solver-calculix

The static-analysis provider (design-v8.7 section 6, M3.14). It runs [gmsh](https://gmsh.info/) and [CalculiX](https://www.dhondt.de/) (`ccx`) as separate programs and imports neither. Both are GPL programs, so the process boundary keeps their terms off benchhand's MPL-2.0 code (D-17).

## What it does so far

| Entry | Result |
| --- | --- |
| `probe` (CLI) | `pass` when both tools are there in a version the provider accepts. Otherwise `unknown` with `fea.solver_missing` and the reason for each tool. The output holds each tool's version, the sha256 of its bytes and where it was found, the environment key and the GPL notice. |
| `solver/solve` (hook) | Always `unknown`, and never a value. With a tool missing the reason is `fea.solver_missing`. With both there it says that the solve isn't built yet. Meshing is M3.15, the deck writer and the result parser are M3.16. |

## Finding the tools

For each tool the lookup tries the managed folder first, then `PATH`:

1. `<managed folder>/<tool>-<version>/bin/<tool>`. `benchhand setup` fills it. `BENCHHAND_SOLVER_ROOT` replaces the folder, which is `solvers` in benchhand's user data folder otherwise.
2. The first `gmsh` or `ccx` on `PATH`.

A candidate is taken only when the tool reports a version in `catalogue.py` (gmsh 5.0.0, CalculiX 2.24). A tool of another version is refused by name and version, and the analysis that wanted it stays `unknown`. The lookup reads the version by running the tool, so a stand-in script on `PATH` that prints a version is enough for a test.

`benchhand setup` plans the downloads only for a project with a `[[load_case]]`, and fetches them only with the user's consent and agreement (`download_solver`). Its pins are in `packages/benchhand-core/src/benchhand_core/env/solver-pins.toml`. Upstream publishes a CalculiX binary for Linux x86_64 only, so any other host puts both tools on `PATH`. `tests/test_solver_calculix_pins.py` holds the pins and `catalogue.py` equal.

## Bounded runs

`runs.run_tool` starts a tool in its own session with an exact environment, one thread, no input and its output in an unnamed file. It ends the tool and everything it started when the run passes its time bound (`fea.timeout`) or its output bound (`fea.solver_failed`), or when the request is cancelled. A version read gets 10 s and 64 KiB.

## The environment key

`key.environment_key` is the sha256 of the canonical JSON of both tools' version and the sha256 of their bytes. Another binary or another version gives another key, so a cached solve is never read as the solve of a solver it wasn't made with.

## Licences

No wheel or sdist of this package holds a `gmsh` or `ccx` binary (`tests/test_wheel.py`). `notice.NOTICE` names both tools, their licences and where upstream publishes their source, and the `probe` output carries it.

## Tests

```sh
task provider-solver-calculix
```

The task runs `uv run --project providers/solver-calculix --locked pytest`. The folder is its own uv project, with its own `uv.lock`, outside the root workspace. `lock.py` writes `locks/requirements.txt` and the manifest's `sha256` of it: `uv run --project providers/solver-calculix python providers/solver-calculix/lock.py`.
