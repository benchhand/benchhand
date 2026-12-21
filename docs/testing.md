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

## Benchmarks

`benchmarks/` holds CodSpeed benchmarks of the hot paths: the flow engine, the record read, validation and assembly-order walk, the impact comparison, the record snapshot hash, the CEL host and the result envelope with the middleware chain. Each is pure Python and runs in process. It builds its inputs in a fixture, measures one call, and asserts no time. The folder is outside `testpaths`, so the default `pytest` run never collects it. It is also separate from the `bench` marker, which holds wall-time budgets (`just bench`).

`just codspeed` runs them. It needs the opt-in `bench` dependency group, which holds `pytest-codspeed` and which a plain `uv sync` leaves out. Without the CodSpeed runner, each benchmark runs for a few seconds and prints its time. CodSpeed names a benchmark by its file and test name, so keep those stable.

## Rules

- Port a prototype test case only if it guards behaviour benchhand still has. Don't port tests of prototype internals.
- List the expected accept and reject cases of a check literally in the test, one row per case, whatever the check reads. Never compute them from the production schema, enum, flow or stage order the check uses: a change there then changes the expectation with it and the test can't fail. When a doc says a check always runs, a test pins that, and the doc names each exception.
- Don't test generated code, third-party libraries, or a mock against itself.
- Prefer one API test that drives a real path over several unit tests that each mock a neighbour.
- A test that needs FreeCAD, a CAD kernel or Chromium belongs with the end-to-end tests, unless it's a provider's own conformance test.
- Keep the PR run fast: one environment sync per job, the tests split across parallel shards, and no matrix unless a check really needs another OS.
