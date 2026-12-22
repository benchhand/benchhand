<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: Build kernel interface

How a reviewer checks that the spec is met once its blocks have landed. The shapes are in [data-model.md](data-model.md) and the order is in [plan.md](plan.md). Every fixture is synthetic or the public lamp-arm example.

## Prerequisites

- A checkout with `uv sync --all-packages` done.
- For the kernel suites, the two kernel environments, built by `task kernel-env -- cadquery` and `task kernel-env -- build123d` from each provider's lock.
- For the end-to-end run, the flag `kernel-tools` turned on: `benchhand --flag kernel-tools=on mcp`.

## 1. The contracts (K1)

```sh
task contracts-check
uv run pytest -q tests/test_kernel_contracts.py
```

Expected: no drift, and every example of the ten changed or new contracts validates, the internal child-job contracts of `kernel/build-jobs` included. `kernel/build` accepts its `parts` and `assemble` stages, and `kernel/inspect` accepts each of its seven operations and refuses an unknown one.

## 2. The part SDK (K2)

```sh
task kernel-test -- cadquery packages/benchhand-sdk/tests
task kernel-test -- build123d packages/benchhand-sdk/tests
```

Expected:

- a guarded cut whose tool misses the host is refused, and so is a guarded fuse that leaves two solids. The same calls unguarded pass (SC-007);
- a refused functional fillet raises, and a cosmetic one reports its smaller radius;
- a small valid intersection of a large solid is kept;
- the thread helper exists in the build123d run only.

## 3. The provider package (K3)

```sh
uv run pytest -q providers/kernel/tests/unit
task provider-conformance -- kernel-cadquery
task provider-conformance -- kernel-build123d
```

Expected: both providers pass spec 010's kit (SC-001). A model with no header, or two headers, is refused before any kernel runs.

## 4. A build (K4)

```sh
task kernel-test -- build123d providers/kernel/tests/kernel/test_build.py providers/kernel/tests/kernel/test_assemble.py
uv run pytest -q packages/benchhand-core/tests/kernel/test_coordinator.py packages/benchhand-core/tests/kernel/test_keys.py
uv run pytest -q packages/benchhand-core/tests/api/test_model_tools.py -k build
```

Expected:

- a two-part synthetic record, one part per kernel, gives a staged build with each part's STEP, GLB and `PartBuildRecord`, and `build.json` last;
- a deliberate fillet failure fails that part alone, and its first finding names the part number, the model file and the line;
- two builds of the same inputs, cold with 1 and 4 workers and then warm, give byte-identical STEP and GLB files, part build records and `build.json` input and output maps. `build.json` itself carries each job's id and time, so its digest is not compared (SC-002);
- a one-part change rebuilds exactly that part (SC-003);
- stderr holds no OCCT banner byte and no ANSI escape (SC-006);
- the product and scene trees of the synthetic assembly, with one context part, one tool and one kit item, match spec 006's expected trees (SC-004);
- a two-kernel build returns one handle, sends one request on each provider's connection and one assembly request, and its progress sums the parts of both children;
- cancelling that build cancels both children and leaves no file in staging, and so does a failing child (SC-010);
- an assembly that mixes parts from both kernels with reused parts writes product and scene files byte-identical to a cold build (SC-010);
- a provider whose code has no wheel hash in its environment key reuses nothing and reports `kernel.reuse_unkeyed`, for its parts and for an assembly it writes;
- a build whose estimate is under 30 s waits and returns the parent job's finalised result, with the parent's `job_id`, and its staging folder is named by that id. The choice is made before the parent starts;
- `jobs.result` on a child's id returns a chain-finalised envelope that names artifacts by role and digest, not by path;
- `jobs.start` refuses `model/build`, `kernel/build_parts` and `kernel/build_assemble` with `jobs.kind_requires_own_tool`, and no surface lists or dispatches `kernel.build_parts` or `kernel.build_assemble`;
- a failing part's build ends `failed` with an `error` envelope that lists each part's state, the same bytes from the waiting call and from `jobs.result` (FR-064; needs spec 011's finaliser change);
- with `jobs.max_running_jobs` at 2, a two-kernel build fails at once with `jobs.too_many_running` and stages nothing;
- a restart during a build, before `build.json` is written, leaves the parent and its children `interrupted`, the next start removes the staging folder, and each next action is the original `model.build` call. A death just after it leaves a complete staged build (FR-071).

Until spec 010's preflight accessor lands on `bhn-cy83`, the build reuses nothing, and the reuse cases run against a fake of that accessor.

## 5. Export, inspect and diff (K5 to K7)

```sh
uv run pytest -q providers/kernel/tests/unit/test_threemf.py providers/kernel/tests/unit/test_mesh.py
task kernel-test -- build123d providers/kernel/tests/kernel/test_inspect.py providers/kernel/tests/kernel/test_diff.py
uv run pytest -q providers/kernel/tests/unit/test_diff_budget.py packages/benchhand-core/tests/api/test_model_tools.py -k diff
```

Expected:

- every 3MF validates against the 3MF Consortium schemas, and two writes of one mesh are byte-identical (SC-005);
- `model.inspect` on a synthetic STEP file gives its faces, bounds and a distance, the record is unchanged, and a malformed query gives one finding;
- a diff of two versions that differ in one part returns status ok, no verdict, that part as its only `changed` row and the others `unchanged`. A diff past a 1 s budget reports no unreached part as unchanged (SC-008);
- a diff whose exact operation on one slow part runs past a 1 s budget stops that operation, reports the part `unknown` with the reason `budget`, and keeps the rows already completed;
- with the `kernel/inspect` deadline lowered to 8 s and the headroom at 5 s, the diff's `budget_s` is at most 3 s, the completed rows are kept, and the reply comes with no `provider-timeout`;
- with the deadline lowered to 4 s, below the 5 s headroom, no diff request is sent and every part it would have sent is `unknown` with the reason `budget`.

## 6. The standalone script (K8)

```sh
task kernel-test -- standalone
```

Expected: a synthetic build123d part rebuilds in a fresh environment that holds only build123d and the `benchhand-sdk` version its header pins. Until list item 42 publishes the SDK, in Phase 7, that version is a locally built wheel (spec A-11), and the rc.9 gate repeats it with the candidate's prerelease wheel. An out-of-range parameter is refused (SC-009).

## 7. End to end

```sh
uv run pytest -q tests/e2e/test_lamp_arm_build.py
```

Expected: lamp-arm builds, seals with spec 003's `version.seal`, builds again with one change and seals again, then exports, inspects and diffs the two versions through MCP. `sdk.describe` and `sdk://describe` return the same listing.
