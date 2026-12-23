# solver-calculix

The static-analysis provider (design-v8.7 section 6, M3.14). It runs [gmsh](https://gmsh.info/) and [CalculiX](https://www.dhondt.de/) (`ccx`) as separate programs and imports neither. Both are GPL programs, so the process boundary keeps their terms off benchhand's MPL-2.0 code (D-17).

## What it does so far

| Entry | Result |
| --- | --- |
| `probe` (CLI) | Always `unknown`, for now. With both tools there in a version the provider accepts it says `fea.solver_unverified`: a version is what a program prints about itself, and nothing has yet asked either tool to mesh or solve, so the probe never says `pass`. Otherwise `fea.solver_missing` with the reason for each tool, or `fea.timeout` for a version read that passed its bound. The output holds each tool's self-reported version (`reportedVersion`, `versionSource: "self-reported"`), the sha256 of the file that was run, where it was found, the environment key, `verified: false` and the GPL notice. |
| `solver/solve` (hook) | Always `unknown`, and never a value. With a tool missing the reason is `fea.solver_missing`. With both there it says that the solve isn't built yet. Meshing is M3.15, the deck writer and the result parser are M3.16. The capability check that lets `probe` pass comes with them. |

## Finding the tools

For each tool the lookup tries the managed folder first, then `PATH`:

1. `<managed folder>/<tool>-<version>/bin/<tool>`. `benchhand setup` fills it. `BENCHHAND_SOLVER_ROOT` replaces the folder when it is an absolute path, and the folder is `solvers` in benchhand's user data folder otherwise. A relative override isn't used, since setup and the provider run in different working folders and must name one folder. The folder is resolved, and a managed tool whose resolved path leaves it, such as a link to a program elsewhere, isn't taken.
2. The first `gmsh` or `ccx` on an absolute entry of `PATH`. An empty or relative entry is skipped: the lookup runs in the request's `outDir`, and a relative entry would name one file for the version read and another for the digest.

A candidate is taken only when the tool reports a version in `catalogue.py` (gmsh 5.0.0, CalculiX 2.24), read in full: `2.24.1` isn't `2.24`. A tool of another version is refused by name and version, and the analysis that wanted it stays `unknown`. The sha256 is that of the file that was run: the lookup hashes the file before and after the version read, and refuses a candidate whose bytes changed in between, so no environment key names a file other than the one that ran. A file that can't be read or is over 1 GiB is refused before it is run. The lookup reads the version by running the tool, so a stand-in script on `PATH` that prints a version is enough for a test, and that is why the version is only self-reported.

`benchhand setup` plans the downloads only for a project with a `[[load_case]]`, and fetches them only with the user's consent and agreement (`download_solver`). It starts each downloaded tool in its staging folder before it publishes it, and credits an existing folder only when its tool starts and reports the version. A tool setup finds or installs has only printed its version, so setup calls it installed and unverified, never available: for a project with load cases it notes `setup.solver_unverified`, and an apply names FEA in `unavailable`, even with both tools on `PATH` already. Setup reads each version under the core's job supervisor, which ends the tool's group when setup ends. Its pins are in `packages/benchhand-core/src/benchhand_core/env/solver-pins.toml`. Upstream publishes a CalculiX binary for Linux x86_64 only, so any other host puts both tools on `PATH`. Upstream's Linux programs link against libraries a stock host may lack (CalculiX wants `libgfortran.so.4`, gmsh the GL and X11 libraries), and on such a host setup refuses the download and names the fix (bead bhn-u9dh5). `tests/test_solver_calculix_pins.py` holds the pins and `catalogue.py` equal.

**The setup steps aren't callable yet.** `SetupPlanner` plans, consents and runs them, and its tests drive it directly. The registered `env.setup` body, and with it `benchhand setup`, is still the stub of bead bhn-wqqi, which answers `tool.not_built`. Until it lands nothing a user runs fills the managed folder, and the consent flow isn't tested through the tool route. bhn-wqqi is a release dependency of bhn-ni4ib.15.

## Bounded runs

`runs.run_tool` starts a tool in its own session, under `watchdog.py`, with an exact environment, one thread, no input and its output in a pipe that it reads as it goes, so a tool that writes fast blocks and writes nothing to disk. It ends the tool and everything it started when the run passes its time bound (`fea.timeout`) or its output bound (`fea.solver_failed`), or when the request is cancelled. The watchdog is the session's leader. The provider passes it its own process id at the start, and the watchdog kills the session when its parent is no longer that process, before it starts the tool, while the tool runs and once more after the tool has ended, so a crashed or killed provider leaves no solver running. A version read gets 10 s and 64 KiB. A tool gets `PATH`, `HOME`, the locale, `TMPDIR` and `LD_LIBRARY_PATH` of the provider's environment and nothing else: a credential that the host passes to the provider doesn't reach a program found on `PATH`.

## The environment key

`key.environment_key` is the sha256 of the canonical JSON of both tools' self-reported version and the sha256 of their bytes. Another binary or another version gives another key, so a cached solve is never read as the solve of a solver it wasn't made with.

## Licences

No wheel or sdist of this package holds a `gmsh` or `ccx` binary (`tests/test_wheel.py`). `notice.NOTICE` names both tools, their licences and where upstream publishes their source, and the `probe` output carries it.

## Tests

```sh
task provider-solver-calculix
```

The task runs `uv run --project providers/solver-calculix --locked pytest`. The folder is its own uv project, with its own `uv.lock`, outside the root workspace. `lock.py` writes `locks/requirements.txt` and the manifest's `sha256` of it: `uv run --project providers/solver-calculix python providers/solver-calculix/lock.py`.

## The lock and the host

The host builds the environment from the manifest's lock and accepts only exact pins and direct URLs, each with a hash. So the lock holds the hashed pins of every distribution from an index, and ends with benchhand's own distributions (this provider, `benchhand-provider` and `benchhand-contracts`, none of them published) pinned at their version and the sha256 of the empty file, which no wheel has. From a source checkout the host builds a wheel of each from its folder and pins it by its real sha256 in that pin's place (`benchhand_core.freecad.workspace`), as it does for the FreeCAD provider's lock. It does so only for the three distributions this provider's entry in `CHECKOUT_PROVIDERS` lists, and only for this manifest in the checkout: a listed provider of the same name gets its lock as it is. A release stamps the real wheels instead; that stamping isn't wired for this provider yet. `tests/test_solver_calculix_host.py`, at the repository root, runs `benchhand solver-calculix probe` from the checkout, which finds this manifest built-in and starts the provider through the real host from it and its lock: the provider's own suite starts the installed provider and never reads the lock.
