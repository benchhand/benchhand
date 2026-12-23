# solver-calculix

The static-analysis provider (design-v8.7 section 6, M3.14). It runs [gmsh](https://gmsh.info/) and [CalculiX](https://www.dhondt.de/) (`ccx`) as separate programs and imports neither. Both are GPL programs, so the process boundary keeps their terms off benchhand's MPL-2.0 code (D-17).

## What it does so far

| Entry | Result |
| --- | --- |
| `probe` (CLI) | Always `unknown`, for now. With both tools there in a version the provider accepts it says `fea.solver_unverified`: a version is what a program prints about itself, and nothing has yet asked either tool to mesh or solve, so the probe never says `pass`. Otherwise `fea.solver_missing` with the reason for each tool, or `fea.timeout` for a version read that passed its bound. The output holds each tool's self-reported version (`reportedVersion`, `versionSource: "self-reported"`), the sha256 of the file that was run, where it was found, the environment key, `verified: false` and the GPL notice. |
| `solver/solve` (hook) | Always `unknown`, and never a value. With a tool missing the reason is `fea.solver_missing`. With both there it says that the solve isn't built yet. Meshing is M3.15, the deck writer and the result parser are M3.16. The capability check that lets `probe` pass comes with them. |

## Finding the tools

gmsh and CalculiX come from the pinned FreeCAD install, which `benchhand setup` manages, and `PATH` is the fallback. benchhand never downloads either tool on its own (bead bhn-u9dh5): upstream's own Linux programs need system libraries that a stock host can lack (CalculiX 2.24 wants `libgfortran.so.4`, which no current Ubuntu ships; gmsh 5.0.0 wants libGLU, libGL, the X11 libraries and fontconfig), so setup refused them on such a host. FreeCAD 1.1.4 ships gmsh 4.15.0 and CalculiX 2.23 in the `bin` folder of its `freecadcmd`, with their libraries in the `lib` folder beside it. Those bundled tools have run on Linux aarch64 only, and not yet on Linux x86-64 or macOS arm64. FEA therefore needs gmsh 4.15.0 or 5.0.0 and ccx 2.23 or 2.24 on `PATH`, or FreeCAD 1.1.4 installed, about 1 GB, on a platform where its tools start.

For each tool the lookup tries, in this order:

1. Each managed FreeCAD install, newest version first: `<install>/<dir of freecadcmd>/<tool>`. An install counts only when its `install.json` is a regular file within 64 KiB that the generated `env/freecad-install` schema accepts, its `freecadcmd` is an executable file inside it, and its version, platform, archive kind, URL and sha256 are those of one of `catalogue.BUNDLES` for this machine's platform: the archives `freecad-versions.toml` pins for FreeCAD 1.1.4. The installed tree isn't hashed again. Any other folder with a record is skipped, and the probe names it and why in `skippedInstalls` and in its reason, so `PATH` is tried next. The record is opened without waiting, so a FIFO in its place can't hang the lookup. `BENCHHAND_FREECAD_ROOT` replaces the folder of the installs, and it is `freecad` in benchhand's user data folder otherwise, as in the FreeCAD lookup. No library path is set: the bundled tools carry an RPATH of `$ORIGIN/../lib`, which finds the bundle's libraries, and a library path set for the tool would reach the Python watchdog that starts it too. A tool whose resolved path leaves its install isn't taken.
2. The first `gmsh` or `ccx` on an absolute entry of `PATH`. An empty or relative entry is skipped: the lookup runs in the request's `outDir`, and a relative entry would name one file for the version read and another for the digest.

A candidate is taken only when the tool reports a version in `catalogue.py` (gmsh 5.0.0 or 4.15.0, CalculiX 2.24 or 2.23), read in full: `2.24.1` isn't `2.24`. CalculiX exits with 201 after it prints its banner for `-v`, so a version read of `ccx` accepts 0 and 201, and of `gmsh` only 0. A tool of another version is refused by name and version, and the analysis that wanted it stays `unknown`. The sha256 is that of the file that was run: the lookup hashes the file before and after the version read, and refuses a candidate whose bytes changed in between, so no environment key names a file other than the one that ran. A file that can't be read or is over 1 GiB is refused before it is run. The lookup reads the version by running the tool, so a stand-in script on `PATH` that prints a version is enough for a test, and that is why the version is only self-reported.

`benchhand setup` plans one manual step, `solver.freecad`, only for a project with a `[[load_case]]` that lacks a tool. It names the accepted versions on `PATH`, or FreeCAD 1.1.4 (about 1 GB), and which platforms its bundled tools have run on. The doctor's `fea.solver` check says the same, with `PATH` as its fix, since `benchhand setup` isn't callable yet. Setup takes an install only as the provider does, and names each one it skipped in its `setup.solver_unverified` note. Setup runs nothing for it. A tool setup finds has only printed its version, so setup calls it installed and unverified, never available: for a project with load cases it notes `setup.solver_unverified`, and an apply names FEA in `unavailable`, even with both tools found already. Setup reads each version under the core's job supervisor, which ends the tool's group when setup ends. `tests/test_solver_calculix_pins.py` holds setup's tools, versions, version reads and FreeCAD folder equal to `catalogue.py`.

**The bundles on each platform.** FreeCAD 1.1.4's Linux aarch64 AppImage was unpacked and both tools were started on a stock Amazon Linux 2023 host with an empty environment, through the provider's lookup and the real host: gmsh 4.15.0 and ccx 2.23. The Linux x86_64 AppImage and the macOS arm64 dmg were inspected, not run, since the host that did it was aarch64 Linux: both hold `gmsh` and `ccx` beside `freecadcmd`, every library either tool links is in the bundle's `lib` folder (apart from glibc, at most 2.17, on Linux, and `libSystem` and OpenGL on macOS), and each has an RPATH of `$ORIGIN/../lib` (`@loader_path/../lib` on macOS). `.github/workflows/freecad-qualification.yml` runs the real tools on each platform's runner (`providers/freecad/tests/test_solver_tools_freecad.py`).

**The setup steps aren't callable yet.** `SetupPlanner` plans and runs them, and its tests drive it directly. The registered `env.setup` body, and with it `benchhand setup`, is still the stub of bead bhn-wqqi, which answers `tool.not_built`, and the FreeCAD download is not yet one of its sources (`STUB(bhn-unr7)`). Until they land nothing a user runs installs FreeCAD. bhn-wqqi is a release dependency of bhn-ni4ib.15.

## Bounded runs

`runs.run_tool` starts a tool in its own session, under `watchdog.py`, with an exact environment, one thread, no input and its output in a pipe that it reads as it goes, so a tool that writes fast blocks and writes nothing to disk. It ends the tool and everything it started when the run passes its time bound (`fea.timeout`) or its output bound (`fea.solver_failed`), or when the request is cancelled. The watchdog is the session's leader. The provider passes it its own process id at the start, and the watchdog kills the session when its parent is no longer that process, before it starts the tool, while the tool runs and once more after the tool has ended, so a crashed or killed provider leaves no solver running. A version read gets 10 s and 64 KiB. A tool gets `PATH`, `HOME`, the locale, `TMPDIR` and `LD_LIBRARY_PATH` of the provider's environment and nothing else, and nothing is added to its library path: a credential that the host passes to the provider doesn't reach a program found on `PATH`.

## The environment key

`key.environment_key` is the sha256 of the canonical JSON of both tools' self-reported version and the sha256 of their bytes. Another binary or another version gives another key, so a cached solve is never read as the solve of a solver it wasn't made with.

## Licences

No wheel or sdist of this package holds a `gmsh` or `ccx` binary (`tests/test_wheel.py`). The two tools reach a user only in the FreeCAD download from upstream, which the user asks for, or from `PATH`; benchhand never bundles or rehosts them. `notice.NOTICE` names both tools, their licences and where upstream publishes their source, and the `probe` output carries it.

## Tests

```sh
task provider-solver-calculix
```

The task runs `uv run --project providers/solver-calculix --locked pytest`. The folder is its own uv project, with its own `uv.lock`, outside the root workspace. `lock.py` writes `locks/requirements.txt` and the manifest's `sha256` of it: `uv run --project providers/solver-calculix python providers/solver-calculix/lock.py`.

## The lock and the host

The host builds the environment from the manifest's lock and accepts only exact pins and direct URLs, each with a hash. So the lock holds the hashed pins of every distribution from an index, and ends with benchhand's own distributions (this provider, `benchhand-provider` and `benchhand-contracts`, none of them published) pinned at their version and the sha256 of the empty file, which no wheel has. From a source checkout the host builds a wheel of each from its folder and pins it by its real sha256 in that pin's place (`benchhand_core.freecad.workspace`), as it does for the FreeCAD provider's lock. It does so only for the three distributions this provider's entry in `CHECKOUT_PROVIDERS` lists, and only for this manifest in the checkout: a listed provider of the same name gets its lock as it is. A release stamps the real wheels instead; that stamping isn't wired for this provider yet. `tests/test_solver_calculix_host.py`, at the repository root, runs `benchhand solver-calculix probe` from the checkout, which finds this manifest built-in and starts the provider through the real host from it and its lock: the provider's own suite starts the installed provider and never reads the lock.
