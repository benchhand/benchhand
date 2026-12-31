# benchhand-kernel

The kernel providers of benchhand: `kernel-cadquery` and `kernel-build123d` (spec 016, FR-006, FR-063). One distribution holds the code of both, and two manifests make two providers from it. Each provider serves the hooks `kernel/build`, `kernel/export` and `kernel/inspect` over provider protocol 1, and runs in its own environment, so CadQuery (OCP 7.9) and build123d (OCP 8.0) never share a process.

benchhand-kernel is MPL-2.0. List item 42's release workflow publishes it to PyPI at every benchhand release, at benchhand's exact version.

## Layout

- `pyproject.toml`: the distribution. It names no kernel, so `uv sync --all-packages` installs it into the workspace environment without one.
- `src/benchhand_kernel/`: the provider code. `python -m benchhand_kernel`, each manifest's command, serves the three hooks as the provider of the one kernel installed beside it (`provider.py`). The `parts` and `assemble` stages of `kernel/build` are served so far (`build.py`, `assemble.py`): every other valid request answers coverage unknown, with a reason that names the provider, its kernel and that kernel's version, and a request that breaks its input contract gets `invalid-params`. `build.py` runs each part in the worker pool (`pool.py`), and each worker runs `part.py`, which loads the model, writes STEP AP242 through `step.py` (a fixed header, and the sha256 of the data section), reads it back and writes the part's `PartBuildRecord`. `glb.py` writes the part's GLB, one primitive per B-rep face and an edge layer, and `readback.py` checks that it depicts the STEP shape (`agree`, `disagree` fails the part, `unknown` passes and is recorded) and that the shape is valid with the declared solid count. `manufacture.py` builds a declared different manufacturing state from the model's `build_manufacture` hook and checks the hook's own shape before its STEP export. `fonts.py` copies the pinned font, which must lie beneath the project root, once per request into the request's own scratch, passes that copy to every hook and binds each kernel's text calls to it, so a text call that names another font file fails the part. `assemble.py` writes each model's `product.step`, `scene.step` and the GLB files with the same occurrences from the host's trees and each part's verified geometry (`assembly_step.py`, `assembly_glb.py`, `inputs.py`); the committed mixed-kernel fixture of FR-073 is under `tests/fixtures/mixed-kernel-ap242/`. `quiet.py` silences OCCT's printers in each worker and collects its messages, and `capture.py` sends them, and what a part prints, to the job's log under the part's number as `$/log` lines. `model.py` loads a part's `model.py` and calls its `build(params)`, and `adapters/` holds the CadQuery and build123d adapters, which each import their own kernel and are imported only for a part that names it. `threemf.py` writes and reads a part's 3MF package and `mesh.py` checks a mesh (open, cracked, wound inward) and holds a 3MF against an STL, both on the standard library only. The header parser is on the host, in `benchhand_core.kernel.header`: the provider only checks that a part's kernel is its own. `drawing/` is the `draw_sheet` operation of `kernel/inspect`, which only kernel-build123d serves: a part sheet's painted list from the part's STEP and its `features.json` (design-v8.7 §10 Part sheets; ported from `research/drawing-layer/`).
- `conformance/<kernel>/`: the conformance kit's `conformance-inputs.json` for that kernel's manifest, with the `model.py` it builds; `conformance/geometry/` holds the STEP and GLB files both kernels' export and inspect cases read.
- `manifests/kernel-cadquery.toml` and `manifests/kernel-build123d.toml`: the two manifests, each of kind `kernel` with the hooks `build`, `export` and `inspect`. Each pins `benchhand-kernel==<version>` beside its kernel pins. Neither is resident (FR-052).
- `manifests/locks/`: one hash-pinned lock per provider. Each manifest names its lock relative to its own folder, as spec 010's loader reads it. The wheel ships each manifest as `benchhand_kernel/<kernel>/benchhand-provider.toml`, with its lock at the same path relative to it (FR-063), and registers each under the `benchhand.providers` entry point that names that folder, so an installed host discovers both. The sdist ships `manifests/` as it is.
- `locks/`: the lock project and the test lock of each suite (below).
- `tests/unit/`: the tests that need no kernel (the 3MF writer and the mesh checks). They run in the workspace environment with the rest of `uv run pytest`, and their `fixtures/3mf-schema/` holds the 3MF Consortium's schemas as test data.
- `tests/kernel/`: the suite that runs in a kernel environment. `tests/standalone/`: the suite that runs with build123d and benchhand-sdk alone (FR-050).

## Locks

Each lock is exported from a small uv project under `locks/<suite>/`, whose `uv.lock` pins every distribution with the sha256 of each of its files, for CPython 3.12:

| Suite | Project | Lock | Test lock |
| --- | --- | --- | --- |
| `cadquery` | `locks/cadquery/` | `manifests/locks/kernel-cadquery.txt`, the manifest's lock | `locks/kernel-cadquery.test.txt` |
| `build123d` | `locks/build123d/` | `manifests/locks/kernel-build123d.txt`, the manifest's lock | `locks/kernel-build123d.test.txt` |
| `standalone` | `locks/standalone/` | none | `locks/standalone.test.txt` |

A test lock is its suite's lock plus pytest and pytest-xdist, from the same `uv.lock`. The CadQuery and build123d test locks add benchhand-core too, so a kernel suite can start the provider through the real host's handshake and artifact check.

The workspace packages, `benchhand-kernel`, `benchhand-provider`, `benchhand-contracts` and `benchhand-sdk`, are on no index. A manifest's lock ships inside the `benchhand-kernel` wheel, so it can't hold that wheel's sha256. It pins each of the four instead at the package's version and the empty file's sha256, the unpublished placeholder. A test lock leaves them out.

- From this checkout, `task kernel-env` drops those four lines and builds a wheel of each workspace package the suite needs. It adds each wheel to the lock as a direct `file:` pin with its sha256. Spec 010's environment builder then builds the environment from that text, so the environment key covers those wheels too.
- A release stamps the four pins at its version and keeps the placeholder sha256, and stamps the manifest's `version` and its `benchhand-kernel` pin to match (spec 016, FR-063). On an installed host, the `benchhand.providers` entry point registers both manifests, so the host discovers them with nothing to list. The host then gives each of the four pins the sha256 of the release's wheel of that name and version in `BENCHHAND_WHEELHOUSE`, once the release's `SHA256SUMS` in that folder lists the same sha256 for it. Without that folder, as a stable install from an index has none, it gives each pin the sha256s uv's configured index lists for that exact version's wheels, never a source archive's, and `uv pip sync --require-hashes --only-binary` checks them (bhn-l1veq). Every other pin stays as it is. The host refuses a placeholder before it builds anything when the folder has no such wheel, an empty one, or no `SHA256SUMS` as a regular file, when the index gives no sha256 for the version, and when the pin holds another hash beside the placeholder's. `release_gate check-dist` checks the built wheel's manifests and locks: each at the release version, each manifest pinning `benchhand-kernel` at it, and each lock pinning the four at it with the placeholder sha256 alone ([Install a candidate](../../docs/release/candidates.md#install-a-candidate)).

To change a pin, edit the project's `pyproject.toml`, then:

```sh
task kernel-lock            # uv lock, then export each lock and set each manifest's sha256
task kernel-lock -- --check    # exits 1 when a lock, a test lock, or a manifest's lock sha256, requires-python or pins have drifted
```

## Environments and tests

```sh
task kernel-env -- build123d                                    # build kernel-build123d's environment, print its folder
task kernel-test -- build123d                                   # its suite, tests/kernel
task kernel-test -- cadquery providers/kernel/tests/kernel   # named paths
task kernel-test -- standalone                                  # tests/standalone, with the bare environment
task kernel-conformance -- cadquery                             # the conformance kit's cases, in its environment
```

`kernel-env` builds from the manifest's lock. `kernel-test` builds from the suite's test lock and runs pytest with that environment's Python, on four xdist workers with a test module to a worker (`--dist loadscope`, because a module's fixtures compose sheets for minutes) and the 30 slowest tests listed; `task kernel-test -- SUITE --workers 1` runs one process. `kernel-conformance` builds from the manifest's lock and runs spec 010's conformance kit with that environment's Python, through the kit's per-manifest runner (`provider_conformance --manifest --inputs`), with the kernel's `conformance-inputs.json`: `initialize`, `coverage` and `call`. `call` puts each typed case twice: both stages of `kernel/build`, `kernel/export` and every `kernel/inspect` operation, `diff` included. Each of the two replies must be a result (an error on the second fails too) whose `output` exists and matches the contract's typed definition (`KernelBuildOutput`, `KernelExportOutput`, `KernelInspectOutput`), and whose coverage, artifacts and values are those of the case's `expect` entry; a `nondeterministic` result is exempt from the equality of the two replies and from nothing else. It does not run the `slow`, `overlap`, cancel or timeout cases, so a pass is not a pass of the whole kit. CI runs both tasks in the heavy `provider-conformance` job. An input names the model with `${inputsDir}` (the folder of the inputs file) and the kit's `${outDir}`. The inspect, diff and export inputs read their STEP files (and drawing its features JSON, plate export its 3MF) only from beneath the project root, without following a link; the assembly hook's GLB reader still follows links. So each inputs file declares `"$fixtures": "../geometry"`: the kit copies that folder into every session's project root as `fixtures/`, and an input names `${projectRoot}/fixtures/box.step`. The geometry's sha256 values are those of the committed files, so a changed file needs its digest changed too.

## Not built yet

- Every stage and operation of the hooks (K4 to K7), the worker pool, the quiet OCCT logs and the stdout capture: the next K3 tasks.
- The CI steps for `kernel-test` and `kernel-conformance`: `ci.yml` belongs to its owner, and the kernel-suite wiring is handed to runner-pool.
