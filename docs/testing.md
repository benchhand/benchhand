# Testing

A test or CI step exists to catch a real failure that someone would otherwise ship. If a check can't fail for a reason that matters, delete it.

## Kinds of test

| Kind | Covers | Where | Runs |
|---|---|---|---|
| Unit | One module's logic: flow transitions, CEL rules, record validation, fit maths, framing | `packages/*/tests/` | Every PR, and nightly on `main` |
| Contract | Schemas are valid, their examples validate, generated code matches `contracts/` | `tests/` | Every PR, and nightly on `main` |
| API | One public surface end to end in-process: an MCP tool call through the server, or a provider through the protocol host with a fake provider | `packages/*/tests/api/` | Every PR, and nightly on `main` |
| Wheel | A built wheel installs in a fresh venv and runs outside the checkout | `packages/*/tests/`, marked `wheel` | Every CI run except a pull request (the merge queue, nightly, dispatch, release candidates), and a pull request that changes packaging files (a `pyproject.toml` or `packages/*/hatch_build.py`), as its own job (`just test-wheel`); the default `pytest` run skips them |
| Kernel | A kernel provider's own suite, with its real kernel: `providers/kernel/tests/kernel/` for CadQuery and build123d, `providers/kernel/tests/standalone/` for build123d and benchhand-sdk alone | `providers/kernel/tests/` | In CI's heavy tier (docs/tooling.md): the `provider-conformance` job, nightly, on demand, on PRs labelled `ci:heavy` and in every release candidate's run, each in its environment built from its lock (`just kernel-test cadquery\|build123d\|standalone`) |
| End to end | The lamp-arm project from GROUND to RELEASE through MCP, with real kernels and FreeCAD | `tests/e2e/` | Planned, not yet built: nightly on `main`, and on PRs labelled `e2e` |

## Test tiers

| Tier | Runs | Tests |
|---|---|---|
| Pull request | Each push | The affected test directories (below) without the `heavy` tests, in the default shards without coverage; the fuzz corpus replay |
| Pull request labelled `ci:heavy`, dispatch | On demand | The heavy tier: every test with line coverage, every fuzz example, the `gate_run` tests and the kernel suites |
| Merge queue | Each merge group | Every default-run test, `heavy` ones included, in the six shards without coverage, on the tree with the pull requests ahead of it; the fixed fuzz cases |
| Nightly, release candidate | `ci.yml` on its schedule (skipped when `main` has no new commit), and on a release candidate tag | The heavy tier |

- **Selection.** `tools/ci/affected.py` picks a pull request's test directories from the files it changes (`just affected` shows them), never single test files. A change to a package runs its tests and those of each consumer in the script's `DEPENDENTS` table. The table follows the import-linter layers: contracts, then provider, then core, then `benchhand`. It adds the FreeCAD provider's tests, which compare constants with core's, and the core tests that exercise the SDK. The tests in `tests/` and `tools/eval/tests` always run. Only documentation, `reference/`, `research/`, `site/`, `ui/`, `specs/`, `*.md` and the Python files in `tests/` select nothing more. Any other path runs the whole suite without the `heavy` tests. That covers a new directory and every shared input: `uv.lock`, the root `pyproject.toml`, `contracts/`, `.github/`, the `justfile`, a `conftest.py`, `tests/fixtures/` and `tests/heavy-tests.txt`. The merge queue and the nightly run test everything, because two pull requests that are each green alone can still break one another.
- **Heavy tests.** A test of 1 s or more is off pull requests unless it has a one-line `PR-justified:` reason that names the contract it guards and why the nightly run is too late. `tests/heavy-tests.txt` lists the tests a pull request leaves out, one entry per line with its reason, and `tools/pytest_env` marks them `heavy` at collection, so moving a test between tiers edits no test file. Each entry waits for a verdict in this order: is the test needed at all, can it be made faster, then which tier. An entry that no verdict keeps has 48 hours.
- **Shard count.** A selection takes as many shards as its recorded seconds need (`tests/.test_durations`), at most six.

## Rules

- Port a prototype test case only if it guards behaviour benchhand still has. Don't port tests of prototype internals.
- List the expected accept and reject cases of a check literally in the test, one row per case, whatever the check reads. Never compute them from the production schema, enum, flow or stage order the check uses: a change there then changes the expectation with it and the test can't fail. When a doc says a check always runs, a test pins that, and the doc names each exception.
- Don't test generated code, third-party libraries, or a mock against itself.
- Prefer one API test that drives a real path over several unit tests that each mock a neighbour.
- A test that needs FreeCAD, a CAD kernel or Chromium belongs with the end-to-end tests, unless it's a provider's own conformance test.
- Keep the PR run fast: one environment sync per job, the tests split across parallel shards, and no matrix unless a check really needs another OS.
