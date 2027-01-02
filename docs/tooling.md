# Tooling

What the repo runs to keep code, config and workflows clean, where each check runs, and what is left for the owner to decide. The survey behind it covers the owner's other repos (slopvac, astro-up, platevault, harness-plugins) and the `toolchain` and `lang-python` steering skills. `docs/testing.md` covers the tests themselves.

## How it fits together

- `mise.toml` pins every tool by exact version, and `mise.lock` holds the checksum of each release asset. `mise install` installs them. A tool is on `PATH` only after `mise activate` (or run it as `mise x -- <command>`). The tasks that call one check for it first and fail with that hint instead of "command not found". CI installs the same set with `MISE_LOCKED=1`, so an install fails if a checksum is missing.
- The Python tools (pyright, vulture, import-linter, pytest-cov, pytest-xdist) are exact pins in the `dev` group of `pyproject.toml`, locked in `uv.lock`.
- Every check is a task in `Taskfile.yml`. The git hooks in `.pre-commit-config.yaml` and the CI jobs call the same tasks, so they can't drift apart.
- `task hooks-install` installs the hooks. `task hooks` runs all of them on every file except seven, and the hooks step of the CI `lint` job runs that task. CI skips these seven:
  - `reuse`: it is its own step, `task reuse`, in the `lint` job.
  - `gitleaks`: it scans the staged diff, and a CI checkout stages nothing. The `lint` job scans the commits of a pull request or merge group, and the `secrets` workflow scans the history nightly.
  - `prose`: it reads the staged Markdown, and a CI checkout has none. The `lint` job's own step runs `task prose -- FETCH_HEAD` on a pull request.
  - `contracts` and `contracts-drift`: `contracts-check` covers both.
  - `tests`: the `tests` jobs run the whole suite.
  - `hygiene-deps`: the `hygiene` job is that check.
- `task check` runs every check that works offline, the tests included, side by side. The section on layers below maps each check to where it runs.

| Where | What runs | Time on a laptop (14 cores) |
|---|---|---|
| pre-commit | On every commit: merge-conflict, private-key, large-file, YAML/TOML/JSON syntax, trailing whitespace and end-of-file (on the staged files), `reuse lint` and typos (whole project), and gitleaks on the staged diff. When the staged files match: ruff (a `.py` file or the root `pyproject.toml`), taplo (a `.toml` file), workflow lint (a file under `.github/`), the flow-citation check (a `.md` or `.yaml` file under `docs/` or `specs/` that cites `docs/contract/flow.md` by line number), and the contract checks (a file under `contracts/`, `tools/gen/`, or one of the generated directories) | About 1.2 s for a commit that touches one Python file. About 11 s when a `contracts/` file is staged, because `tsp compile` runs. |
| pre-push | By the files in the push: pyright (a `.py` file, the root `pyproject.toml` or `uv.lock`), vulture and complexipy (a `.py` file or the root `pyproject.toml`), import-linter (the same files), and the unit and API tests (`packages/`, in parallel; a change under `packages/`, to the root `pyproject.toml` or to `uv.lock`). `contracts-drift` runs on a change to a contract source, a generator, its pins or a generated directory. It generates into a scratch directory and compares, so it never touches the working tree. It refuses to run while a generated directory has uncommitted changes. A Python file outside `packages/` triggers pyright and vulture but not the tests | About 77 s: pyright 12 s, vulture 1 s, tests about 60 s; `contracts-drift` adds about a minute when it runs. |
| CI `lint` job | One step per check, so a failure names its check: REUSE compliance (`task reuse`), the pins, the prose gate on changed Markdown (pull requests only; the release-please `CHANGELOG.md` is left out), TypeScript types, the contract checks (`contracts-check`: format, lint, drift, breaking changes), the CEL compile tool (`test-go`, `cel-tool`, `cel-crosscheck`, `cel-spec`, `cel-bundles-recompile`, `cel-bundles-check`), every hook on every file except `reuse`, `gitleaks`, `contracts`, `contracts-drift` and `tests` (`task hooks`), gitleaks over the commits of the pull request or merge group (`task secrets-range`), and on the other runs the online workflow checks (`lint-workflows-online`: pin comments match their SHAs, zizmor's online audits). It runs in two parts, `hooks` and `contracts`; `contracts` also checks in a merge group that the test shards collect exactly the full run's tests (`task test-shards-complete`), and in a merge group and on a pull request that changes their inputs runs the kernel locks' drift check (`task kernel-lock -- --check`) and the golden part sheets through veraPDF (`task verapdf`) | See "CI run time" below. |
| CI `hygiene` job | The shared hygiene checks (sjors-agentic/ci-workflows `hygiene.yml`, `policy: ratchet`), Python only: vulture at 100% confidence in each package's `src`, enforced, with `.ciwf/vulture-whitelist.py`; deptry and complexipy at 15, warn-only. A pull request and a merge group fail only on a finding their base lacks, except a same-repository `release-please--*` pull request, which runs the full scan, so a finding already on `main` fails it too. deptry stays warn-only because it syncs the root without the workspace members. complexipy stays warn-only until a committed baseline covers the tests and fixtures it also measures. The `dead-code` and `complexity` tasks in `lint` remain the gates | Every run, beside `lint`. |
| CI `package-contents` job | The shared package-contents check (sjors-agentic/ci-workflows `static-checks.yml` with its other parts off, `package-contents: block`): `uv build` of the ten publishable projects, then a failure on any agent or tooling path in an sdist or wheel (`docs/package-contents.md` in ci-workflows). It is in ci.yml, so the required `check` job fails on a leak on a pull request and in the merge queue; `security.yml` has no `merge_group` trigger and its advisory scans stay outside the gate | Every run, beside `lint`, except the nightly one (the merge queue and the release candidate have checked the same tree). |
| CI `test-shard`, `test-retry-plan` and `test-retry` jobs | The full test suite, dealt out by recorded durations (`tests/.test_durations`, refreshed with `task test-durations`). The `test-shard` matrix runs on every event, in six shards: with line coverage on a heavy-tier run (`task test-shard`); without it in the merge queue (`test-shard-no-cov`, every default-run test); and on a pull request, `test-shard-pr` runs the default tests without the `heavy` ones (docs/testing.md, "Test tiers"). The `changes` job sets the count once, and the `test-shard` matrix, the `lint` job's shard check and `check` read it. Each shard runs its tests in parallel. The shards start beside `lint` as soon as `changes` ends, on every event. `test-retry-plan` retries once, on ubuntu-latest, the shards that a lost runner, the time limit or a runner wait stopped before their tests started. `check` folds the first run and the retry into the plan's `tests` key | See "CI run time" below. |
| CI `fuzz` job | The fuzz targets, serially, starting beside `lint`. An ordinary pull request runs the corpus replay alone (`task test-fuzz-replay`, seconds; a `ci:heavy` one runs everything); a merge group runs the fixed cases (`task test-fuzz-matrix`: the seeds, the matrices, the corpus replay and the harness checks, about 4.5 minutes); a heavy-tier run runs them all (`task test-fuzz` at the `heavy` profile: a fixed example count per cell from `HEAVY_BUDGETS`, no time cap, a pinned seed) | See "CI run time" below. |
| CI `wheels` and `provider-conformance` jobs | `wheels` runs on a pull request that changes anything the wheels build or their tests read (the plan's `WHEEL_INPUTS`) or has the heavy tier, and on every other event, every merge group included. `WHEEL_INPUTS` lists the root manifest, lock, `.gitignore` (hatchling applies it to a wheel's contents) and `mise.toml`, everything under `packages/`, `providers/` and `tools/`, the wheel tests of `tests/` with their helpers and fixtures, and the files that define how the job runs. The `changes` job reads the diff between the merge commit and its base; a path filter would skip the required check. `wheels` runs the wheel tests, with the mise-pinned Go installed (the tests build `benchhand-celcheck`'s wheel for the runner, which benchhand depends on): all of them on a heavy-tier run (`task test-wheel`), and without the `heavy` ones on any other run (`task test-wheel-no-heavy`), in two matrix legs: `journeys` runs `tests/test_acceptance_journey.py`, one journey on each of its four workers, and `rest` runs every other wheel test. `provider-conformance` runs in the heavy tier only: the provider conformance kit with the suites of the providers that need a real kernel: sheet-flatmat's, solver-calculix's (`task provider-solver-calculix`), topopt-scikit's with its start from its shipped lock through the real host (`task provider-topopt-scikit`), and the kernel locks' drift check and the CadQuery, build123d and standalone suites (`task kernel-lock -- --check`, `task kernel-test`) | See "CI run time" below. |
| CI `provider-unit-tests` job | The unit tests of each provider that has a uv project of its own (sheet-flatmat, solver-calculix, topopt-scikit, dynamics-mujoco), one job that runs them serially in one setup, every provider even after one fails: `uv run --project providers/<name> --locked pytest providers/<name>/tests`. It runs on a pull request that changes that provider's folder, `packages/benchhand-provider`, `packages/benchhand-contracts` or a file that defines how CI runs (all four projects depend on those two packages by path) (the `changes` job reads the diff, as for `wheels`; a path filter would skip the required check) and on every merge group, which runs all four. A heavy-tier run plans none: its `provider-conformance` runs the same suites. The providers' `host_tests/` stay in the heavy tier | Every run that plans it, beside `lint`. |
| CI `celcheck-wheel` job | Builds the `benchhand-celcheck` platform wheel and sdist from `tools/celcheck/`, with the Go that `mise.toml` pins, and a second wheel from the sdist, whose executable must be the same bytes. The package-contents scanner, at release.yml's pin and in block mode, must pass both archives and fail a copy of each with an `AGENTS.md` added: release.yml's `pypi` job runs the same scanner over the archives it uploads, those of the tool among them, one wheel for each platform and the sdist. Then, in a fresh environment with no Go and no environment `bin/` on `PATH`, only a failing decoy `benchhand-celcheck`, it installs the wheel with `benchhand`, runs `benchhand rules compile` on a synthetic policy provider and loads a sample project through `load_project_rule_lists`, against the repository build's bundles (`task celcheck-wheel`, `tools/celcheck/wheel_smoke.py`). It runs on Linux on every event, whatever a pull request changes; the same task on macOS is `macos.yml`'s `celcheck-wheel` job (see "macOS" below). It uploads and publishes nothing: the release publishes the tool's wheels (`benchhand` depends on them, and tests/test_celcheck_install.py installs it from the release's wheels), and the same test in the container image is Phase 7's | See "CI run time" below. |
| CI `changes` (plan) and `check` jobs | `changes` plans the run: one boolean per gated job (`lint`, `hygiene`, `tests`, `wheels`, `celcheck-wheel`, `provider-conformance`, `provider-unit-tests`, `fuzz`) and the `lint` steps to run (`kernel-lock`, `verapdf`), with `wheels` unless the pull request changes one of its inputs, left out of a pull request, and `provider-conformance` left out of every run without the heavy tier, the shard count, and the heavy tier. The shared plan action (sjors-agentic/ci-workflows `actions/plan`, the `tier` step of `changes`) decides the heavy tier. `check` runs the shared gate (sjors-agentic/ci-workflows `actions/ci-gate`, its last step) and fails unless every planned job passed and every other one was skipped, and on a draft pull request. A skipped heavy job therefore passes on a pull request and in the merge queue. There is no fast gate and no stage: the shards and `fuzz` need only `changes`, because a job that waits for `lint` first spends about 5 minutes of its wall time on the wait, and the gate still fails the run when `lint` did not pass. On a heavy-tier run `check` also merges the shard coverage into the job summary, and fails if a shard's coverage file is missing. The ruleset requires `check` | See "CI run time" below. |
| CI `security` workflow | The shared `static-checks.yml`, one job with the supply-chain and secrets-scan parts of the shared workflows of those names (the security part is off). The supply-chain part: osv-scanner over every lockfile, pip-audit on `uv.lock`, govulncheck on `tools/celcheck/`, zizmor on the workflows, and dependency-review on a pull request | On every pull request (the auditors of the ecosystems it changed; osv-scanner always), nightly with every auditor, and on demand. Not part of the `check` gate, because osv.dev can report a new advisory against a dependency that did not change. `contracts/osv-scanner.toml` holds the waivers for `contracts/`. `research/`, `site/`, `providers/kernel/locks/`, `providers/flatmat/`, `providers/solver-calculix/` and `providers/topopt-scikit/` are not audited: the spikes ship nothing, the site's build tools were never audited, and pip-audit cannot resolve the lock projects' path dependencies. zizmor's findings are reported only, because the hooks fail on its medium ones. The `audit` step of the CI `lint` job (`contracts` part) still runs `task audit`, which fails on any advisory in the three product lockfiles, a CVSS 0.0 score included. |
| CI `security` workflow, secrets-scan part | gitleaks over the whole history | Nightly on `main` and on demand, in the same job as the audit; off on a pull request. On a pull request and a merge group, the `lint` job scans only their own commits instead. The CLI needs no licence key or secret. |
| CI `flake-report` workflow | The shared `flake-report.yml`: the flaky tests in the `junit-shard-*` artifacts of `ci.yml`'s runs of the last 7 days | Nightly after `ci.yml`'s nightly run, and on demand. Each `test-shard` job uploads its shard's JUnit file (`--junitxml` in `test-shard`, `test-shard-no-cov` and `test-shard-pr`) on every event except a pull request. It reports in the step summary and the `flake-report` artifact and never fails the run. The scan is complete only when its `not-analysed` and `unread` outputs are 0. |
| CI `codeql` workflow | CodeQL's default query suite (`build-mode: none`, Go `autobuild`) | Nightly and on demand (`workflow_dispatch`), through the shared `codeql.yml`: actions, Go, JavaScript/TypeScript, Python and Rust. Never on a push to `main`. It replaces GitHub's default setup, which can't skip push events. |
| `license/cla` status check | Hosted cla-assistant.io, linked to the benchhand organisation: a pull request needs a signed CLA (`CLA.md`). No workflow in this repository | Not a CI job. cla-assistant.io sets the status when a pull request opens or changes. |
| `task check`, pre-commit and the CI `lint` job | `reuse lint`: every file has an SPDX licence and copyright, or a `REUSE.toml` entry | Seconds. The hook is the REUSE project's own, at a pinned rev. |

The pre-push hook runs `packages/` only. `tests/` (contract generation, diagram rendering, function map) is left to `task check` and CI.

The contracts hook runs only the checks that need no regeneration: `tsp format --check`, `tsp compile --warn-as-error`, the schema meta-validation and the schema lint (`task contracts-validate`). Drift, a full regeneration, is part of `task contracts-check`, which `task check` and CI run. A missing `contracts/node_modules` or `d2` fails with the install command.

## Layers: which check runs where

Each check is defined once, as a task in `Taskfile.yml`. Each layer calls that task; none has its own copy of the command. Pre-commit stays fast and checks the staged change. Pre-push adds the type check, dead code and the `packages/` tests. `task check` runs everything that works offline. CI runs what `task check` runs, plus the coverage report and the checks that need the network.

| Check | Task | pre-commit | pre-push | `task check` | CI |
|---|---|---|---|---|---|
| Generic file checks: merge conflicts, private keys, large files, YAML, TOML and JSON syntax, trailing whitespace, end of file | prek built-ins | Staged files | Large files, on the pushed files. The whitespace fixers carry `stages: [pre-commit]`, so a push never rewrites a file | | `lint` job, every file |
| ruff lint and format | `lint` | A `.py` file or `pyproject.toml` | | Yes | `lint` job |
| Go lint of `tools/celcheck/`: gofmt, go vet, gocyclo at 10 (golangci-lint) | `lint-go` (in `lint`) | A `.py` file or `pyproject.toml` (the `lint` hook) | | Yes | `lint` job |
| Go tests and build of the CEL compile tool | `test-go`, `cel-tool` | | | `test-go` | `lint` job |
| The supported-profile case sets on both CEL engines: accept, reject (SC-001 in every scope), profile, presence, explanations and stale bundles (FR-035) | `cel-conformance` | | | Yes | the `lint` job and the tests, which run its two halves (`test-go`, `test`) |
| Extension proofs on both CEL engines (FR-042) | `cel-extensions` | | | Yes | the `lint` job and the tests, which run its two halves (`test-go`, `test`) |
| Both checkers of record on every standalone expression of the flow (FR-036) | `cel-crosscheck` | | | Yes | `lint` job |
| The CEL specification's simple tests on cel-go and cel-expr-python, against the baselines in `tests/fixtures/cel/spec-simple/` | `cel-spec` | | | Yes | `lint` job |
| Each shipped rule list's `<stem>.celbundle.json` is current (spec 002, FR-021); `cel-bundles` rewrites them | `cel-bundles-check` | | | Yes | `lint` job |
| Each shipped rule list compiles, from a temporary copy, to its committed bundle byte for byte (spec 002, FR-021, FR-041) | `cel-bundles-recompile` | | | | `lint` job |
| Licence and copyright data | `reuse` | Yes (the REUSE hook) | | Yes | `lint` job |
| ast-grep rules (`rules/`, `sgconfig.yml`): a test counts no `parents[N]` (N of 2 or more) up from its own file; the workflows under `.github/` name no runner selector, no literal shard count and no secret but `GITHUB_TOKEN` in a nightly or smoke job. No workflow (`.yml` or `.yaml`) writes a release with `gh release` or `--clobber`, uploads to PyPI or sets `draft=false` (as a field, a block or an inline `with:` input) but `release.yml`, or checks out a `ref` from an input or an output. Each release rule has valid and invalid snippets in `rule-tests/` | `lint-ast` | A `.py` file under `packages/` or `providers/`, a YAML file under `.github/`, `sgconfig.yml`, `rules/` or `rule-tests/` | | Yes | `lint` job |
| Links and images of the generated contract pages resolve to a file (lychee, offline) | `lint-links` | A file under `docs/contract/generated/` or `contracts/` | | Yes | `lint` job |
| Spelling | `spell` | Yes | | Yes | `lint` job |
| TOML format | `lint-toml` | A `.toml` file | | Yes | `lint` job |
| Workflow lint, offline | `lint-workflows` | A file under `.github/` | | Yes | `lint` job |
| Workflow pins and zizmor, online | `lint-workflows-online` | | | | `lint` job |
| Secrets in the staged diff | `secrets` | Yes | | | |
| Secrets in the history | `secrets-history` | | | | `secrets` workflow, every ref; `lint` job on a dispatch of `ci.yml`, the dispatched commit's ancestry |
| Secrets in a pull request's commits | `secrets-range` | | | | `lint` job |
| Python types | `typecheck-python` (in `typecheck`) | | A `.py` file, `pyproject.toml` or `uv.lock` | Yes | `lint` job, pre-push stage |
| Dead code | `dead-code` | | A `.py` file or `pyproject.toml` | Yes | `lint` job, pre-push stage; the shared vulture at 100% in the `hygiene` job |
| Cognitive complexity | `complexity` | | A `.py` file or `pyproject.toml` | Yes | `lint` job, pre-push stage; the shared complexipy, warn-only, in the `hygiene` job |
| Shared hygiene checks (ci-workflows v3.8.0): complexity of the staged functions at 15, new or worse than `HEAD`; vulture at 100% in each package's `src`, new against `origin/main`. Both report only (`HYGIENE_ENFORCE: none`) | `hygiene:staged`, `hygiene:diff` (the shared Taskfile include) | A `.py` file (`hygiene-staged`) | Always (`hygiene-deps`); `task hooks` skips it | | `hygiene` job |
| Package contents (ci-workflows v3.8.0): no agent or tooling path (`.pi/`, `.beads/`, `specs/`, `AGENTS.md`, `.github/`, `Taskfile.yml`) in an sdist or wheel | `package:contents` | | | | CI `package-contents` job (the shared `static-checks.yml` with only this part on, at `block`), which `check` judges on a pull request and in the merge queue, and the `pypi` job of `release.yml` before the upload. No hook: it runs `uv build` for each of the ten projects, about 13 s |
| Import contracts | `import-lint` | | A `.py` file or `pyproject.toml` | Yes | `lint` job, pre-push stage |
| TypeScript types | `typecheck-ui` (in `typecheck`) | | | Yes | `lint` job |
| TypeScript lint and format (Biome, `ui/biome.json`) | `lint-ui` | | | Yes | `lint` job |
| The companion page's browser tests (Playwright, headless Chromium): the smoke test at 1440 px, the record-origin, check-status, replay and viewer regressions, and the build tests | `test-ui` | | | Yes | `test-ui` job: on a pull request that changes `ui/`, this workflow, the Taskfile or the setup action, and on every other event. Chromium installs on every run, with no cache, and the job summary gives the install time |
| Contract format, compile, schema lint | `contracts-validate` | A contract or generated file | | In `contracts-check` | `lint` job, in `contracts-check` |
| Contract drift and breaking changes | `contracts-check` | | | Yes | `lint` job |
| Generated contracts match their sources | `contracts-drift-push` (a scratch generation) | | A change under `contracts/`, `tools/gen/`, `ui/shared/`, a pin, `flags.json` or a generated directory | | `lint` job, as `contracts-check`; `docs-site` and `release-docs` |
| Unit and API tests (`packages/`) | `test-fast` | | A change under `packages/`, `pyproject.toml` or `uv.lock` | In `test` | `test-shard` jobs, in `test-shard` and `test-shard-no-cov` |
| Every test, the committed function map, inventory, issue register, catalogue and specs included | `test`, or `test-shard` in CI | | | Yes | `test-shard` jobs |
| Wheel tests | `test-wheel` | | | Yes | `wheels` job: on a pull request that changes the wheels' inputs or has the heavy tier, and every other event; `test-wheel-no-heavy` without the heavy tier |
| The compile tool's wheel, what it and its sdist ship, and its install smoke | `celcheck-wheel` | | | | `celcheck-wheel` job, on Linux on every event; on macOS in `macos.yml`, report-only |
| Conformance kit against every built-in provider and the reference provider | `provider-conformance` | | | Yes | `provider-conformance` job, heavy tier |
| The kernel locks match their `uv.lock` files and the manifests, and the kernel suites pass in their own environments ([providers/kernel/README.md](../providers/kernel/README.md)) | `kernel-lock --check`, `kernel-test` | | | | `provider-conformance` job, heavy tier |
| Dependency vulnerabilities | `audit` | | | | `security` workflow |
| Prose on added or changed Markdown (`uvx slopvac`; the release-please `CHANGELOG.md` is left out) | `prose` | Staged Markdown | | | `lint` job, pull requests only, as `task prose -- FETCH_HEAD` |
| Release gate, command items ([docs/release/readiness-gate.md](release/readiness-gate.md)) | `release-gate-ci` | | | | `release-gate` workflow: pull requests that change the gate. `task release-gate` is also the lead's local milestone gate before a cut, not a step of a release workflow |
| Pull request title is a Conventional Commit | none (a script step) | | | | `pr-title` workflow: each pull request, again when its title is edited |

The duplicates removed:

- `just check` ran `reference-map`, `inventory`, `issues`, `capabilities` and `specs`. Tests in `tests/` call the same functions on the committed files, so `test` covers them. The recipes stay for `--write` and for running one check on its own.
- CI ran `reference-map` and `inventory` as their own steps. CI sets `BENCHHAND_REFERENCE_DIR` before the tests, and with `CI=true` the tests that check the map's coverage and the inventory against the prototype fail instead of skipping. The steps ran the same check a second time.
- CI ran `contracts-drift` after `contracts-check`. On a clean checkout, the drift half of `contracts-check` compares a fresh generation with the same tree, so CI now runs it once.
- The CI `hooks` job ran the contracts hook (`contracts-validate`), which `contracts-check` in the `contracts` job runs too. `task hooks` now skips it.
- CI ran the wheel tests with its own `pytest -m wheel` line. It now calls `task test-wheel`.

The overlaps kept, and why:

- Pre-commit and pre-push run part of what `task check` runs, through the same task, to report a failure before a push.
- `test-fast` is the `packages/` part of `test`: the pre-push hook can't wait for `tests/`.
- `reuse` runs two ways: the REUSE project's hook, and `task reuse`, which runs the version pinned in `Taskfile.yml` through `uvx`. The hook installs its own copy of reuse, so the `Taskfile.yml` pin and the hook's `rev` have to move together. CI doesn't use `fsfe/reuse-action`: it is a Docker action, and a job that needs no Docker should not depend on one.
- `docs-site` and `release-docs` run `contracts-drift` before they build the site from the generated files. They run on a manual dispatch and on a release tag, where `ci.yml` may not have run.

## How `task check` runs

`task check` starts every task in `checks` at once, each writing its own log in a temporary directory. When they have all finished, it prints the log of each task that failed, then one line per task with its time. It exits non-zero if any task failed, and keeps the logs on a failure. `test` and `test-coverage` run under pytest-xdist (`-n auto`). A full run under `-n auto` leaves the repository tree as it was: `git status --ignored` is unchanged and no file outside `.venv/`, caches and `node_modules/` is newer. Each test writes only under its own `tmp_path`.

An injected failure of each kind, one at a time on a scratch branch, failed `just check` with exit 1 and named the recipe:

| Injected | Recipe that failed | Run |
|---|---|---|
| An unused import in `tools/gen/contracts_gen/__init__.py` | `lint` | 89 s |
| `broken: int = "not an int"` in `benchhand_core/__init__.py` | `typecheck` | 95 s |
| A hand edit to `docs/contract/generated/envelope/envelope.md` | `contracts-check` (`changed docs/contract/generated/envelope/envelope.md`) | 94 s |

## Timings

Measured on the 14-core laptop while other agents loaded it. The one-minute load average before each run is in the table, and it ranged from 24 to 65, so the times vary by a third or more between runs. Each recipe ran on its own, twice.

Before (`8b9db0cd`, `check` running its recipes one after another):

| Recipe | Run 1 | Run 2 |
|---|---|---|
| `lint` | 0.9 s | 0.4 s |
| `reuse` | 5.6 s | 4.0 s |
| `spell` | 0.5 s | 0.3 s |
| `lint-toml` | 0.3 s | 2.3 s |
| `lint-workflows` | 1.3 s | 0.8 s |
| `dead-code` | 1.3 s | 0.7 s |
| `typecheck` | 11.6 s | 7.0 s |
| `test` (serial) | 312.3 s | 249.0 s |
| `test-wheel` | 42.7 s | 14.2 s |
| `contracts-check` | 12.5 s | 14.1 s |
| `reference-map` | 0.3 s | 0.3 s |
| `inventory` | 0.4 s | 0.3 s |
| `issues` | 0.6 s | 0.5 s |
| `capabilities` | 0.7 s | 0.6 s |
| `specs` | 0.7 s | 0.7 s |
| Sum | 391.7 s | 295.2 s |
| Load average | 24.7 to 42.0 | 27.9 to 36.5 |

After (this layout):

| Recipe | Run 1 | Run 2 |
|---|---|---|
| `test` (`-n auto`) | 71.7 s | 79.6 s |
| `test-wheel` | 30.3 s | 31.5 s |
| `contracts-check` | 12.2 s | 12.2 s |
| `typecheck` | 7.8 s | 6.4 s |
| `reuse` | 3.3 s | 2.9 s |
| `lint` | 0.4 s | 0.3 s |
| `spell` | 0.3 s | 0.2 s |
| `lint-toml` | 0.2 s | 0.1 s |
| `lint-workflows` | 1.0 s | 0.7 s |
| `dead-code` | 0.6 s | 0.6 s |
| Load average | 26.0 to 43.3 | 26.0 to 57.2 |

The whole `just check`, end to end:

| | Run 1 | Run 2 |
|---|---|---|
| Before, serial | 492 s (load 27.6) | 294 s (load 39.5)¹ |
| After, side by side | 73 s (load 26.7) | 83 s (load 33.4) |

¹ The same recipes in the same order, run from a script: 292 s, plus 2 s for `reference-map`, `inventory`, `issues`, `capabilities` and `specs`, which were run again on their own after a script error.

The tests set the length of a run. Inside `just check` they take 73 to 82 s, and the wheel tests 66 to 77 s, slower than on their own because every recipe shares the cores. The longest test, `test_generation_is_deterministic_and_drift_is_reported`, generates the contracts three times and takes about 67 s on its own, most of the `test` time. The wheel tests gain nothing from `-n auto` (18 s serial, 20 s under xdist), because one test builds and installs every wheel.

## Profiling and metrics

[performance.md](performance.md) is the guide; [ADR-0035](adr/0035-local-metrics-dev-profilers.md) the decision.

- **Profilers, dev-only.** py-spy 0.4.4, pyinstrument 5.1.4, memray 1.21.1 (not on Windows) and VizTracer 1.1.1 are pinned in the `dev` group, never in a shipped package. `task profile -- [--memray] [--pyinstrument] [--viztracer] <command>` runs py-spy with `--subprocesses --idle --native` to a speedscope file and an SVG, and memray, pyinstrument or VizTracer's timeline of the host and its subprocesses when asked, into the git-ignored `profile/` (`tools/profile/profile_workload.py`). performance.md's table picks the profiler for a question.
- **Metrics.** The core records on `opentelemetry-api` (`benchhand_core.telemetry`), and `benchhand mcp` sets up `opentelemetry-sdk` (`benchhand.metrics`), which appends them to the bound project's `.benchhand/metrics.jsonl`. OTLP is opt-in (`BENCHHAND_METRICS_OTLP=1`). `task import-lint` keeps OpenTelemetry to that one core module, and the ast-grep rule `no-import-otel-sdk-in-libraries` (`task lint-ast`) keeps the SDK out of every library package.

## What CI runs, and what it doesn't

`ci.yml` runs on every pull request, on every merge queue entry (`merge_group`), nightly on `main`, and on demand (`workflow_dispatch`); a push to `main` runs no CI, because it lands a squash commit of the merge queue, which CI already ran on that tree (see "Merge queue"). Its jobs run the tests (six `tests` shards on every run, without the `heavy` tests on a pull request, docs/testing.md "Test tiers"), the wheel tests (which build a wheel of each package and install it outside the checkout), the TypeScript type check and `contracts-check`; the required `check` job gates on all of them. An ordinary pull request runs a subset, for a quick answer: six `tests` shards without coverage and without the `heavy` tests, the fuzz corpus replay and the `lint` job, with no shard coverage check or `provider-conformance` job, and no `wheels` job unless the pull request changes packaging files. The merge queue adds the shard coverage check, `wheels` and the fixed fuzz cases before a change lands. Of the last 30 runs on `main` (checked on 2026-11-28), the `check` job passed 21 times, was cancelled 8 times and failed once. For the code, CI is the full gate: it runs every recipe that `task check` runs.

### The heavy tier

The heavy tier (T3 of sjors-agentic/ci-workflows `docs/test-tiers.md`) holds the slow parts of CI that most changes don't need before they land:

- the line coverage of the six `tests` shards;
- the generated and random examples of the fuzz targets (`task test-fuzz` at the `heavy` profile: a fixed count per cell, never a time budget, and a pinned seed; the job's floor is about 26 minutes on a hosted runner, mostly the 8 to 10 s start of each F1 stdio cell's server, a follow-up candidate);
- the `provider-conformance` job, with the sheet-flatmat and topopt-scikit suites and the spec 016 kernel suites, one matrix leg per kernel suite (build123d's in two) and one for the other providers.
- the `provider-dynamics-mujoco-host` job, with the lamp's motion case through the real provider host (`task provider-dynamics-mujoco-host`), apart from `provider-conformance` so each stays inside its time budget.

It runs on these triggers:

- a dispatch of `ci.yml`;
- a pull request with the `ci:heavy` label;
- the nightly run, when `main` has a commit since the last successful nightly;

The shared plan action decides it in the `tier` step of `changes`, and `changes` passes its `heavy` output to the jobs. An unlabelled pull request runs the shards without coverage and the fuzz corpus replay; a merge group runs the shards without coverage and the fixed fuzz cases. Both skip `provider-conformance`. `check` accepts that skip. The release workflows run no tests, so a release candidate no longer reruns the heavy tier. Per merge-queue run this saves about 6 job-minutes for the fuzz examples and the kernel suites (measured on 2026-12-19), and an estimated 26 job-minutes and 4 minutes of wall time for the coverage. A break in them shows in the nightly run. Label a pull request `ci:heavy` when it touches the providers, the kernels or the fuzz targets.

### macOS

`ci.yml` runs no macOS job, so no pull request, merge group, push to `main` or release candidate waits for one or fails with one. macOS coverage is the nightly run of `macos.yml`, which is report-only: the macOS-specific suites, rc.6's and rc.9's installed-wheel acceptance, the `HEAD.lock` hold cost, the M5.6 journey and the `celcheck-wheel` task.

It runs on these triggers:

- its nightly schedule, when `main` has a commit since its last green scheduled run. Its `since-macos` job reads that with `max-age-hours: 0`, so an unchanged `main` runs no macOS job;
- a dispatch of `macos.yml` (`gh workflow run macos.yml --ref <branch or tag>`).

A red run is the report. A red or missing nightly gets a bead.

`print-oracles.yml` (nightly, without its macOS leg on an unchanged `main`, and on a dispatch) and `freecad-qualification.yml` (a dispatch) also use macOS. Both are report-only.

### CI run time

Measured on 2026-12-02 from the job timestamps of each run (`gh run view <run> --json jobs`).

| | Before: one `check` job (main, run 46803224111) | After: separate jobs (this branch, run 46816005551) |
| --- | ---: | ---: |
| Slowest job | 567 s (`check`) | 262 s (`tests (3/4)`) |
| Run, start to finish | 567 s | 282 s |
| Tests | 504 s in one step | 137 s to 220 s per shard (four shards) |
| Wheels, TypeScript, contracts, prose | 23 s of steps in the same job | 15 s to 55 s per job, setup included, beside the tests |

The cap was 15 minutes per job; each of the six test shards now has 20 without coverage and 30 with it. A shard without coverage took up to 570 s (run 50542366139). With coverage, a shard took 1133 s on a hosted runner and over 1200 s on the pool (run 50539441264, 2026-12-19). An earlier run of the single job (run 46794419314) took 890 s, 817 s of it in the tests, so the cap was close. The test shards are about 30 s of setup and 25 s of pytest start-up plus the tests. On 2026-12-03 (run 47185289637) each of four shards spent 280 s to 305 s in its tests, so CI went to eight shards. The shards are unequal because `tests/.test_durations` was recorded on a developer laptop, not on a CI runner. Refresh it with `just test-durations` when a shard drifts far from the others.

Why CI looked as if it didn't build or test:

- Every one of those 30 runs was red, because the `hooks` job failed: the whitespace fixers rewrote files under `.specify/` and `.beads/metadata.json`. A red run hides a passing `check` job.
- `just hooks` stops at its first failing command. The pre-commit stage failed, so the pre-push stage never ran, and CI ran neither pyright nor vulture in those runs.
- `ci.yml` cancels a running build when a newer commit is pushed to the same ref, `main` included. A push within about 12 minutes of the previous one cancelled that run's tests, which happened 8 times in 30 runs. Those commits were never tested in CI.
- The site is never built on `main`. `docs-site.yml` runs only on pull requests that touch its paths and on a manual dispatch, and `release-docs.yml` only on a release or a `v*` tag. Neither has run yet, because work landed by pushes to `main` (63 of the 65 `ci.yml` runs up to 2026-12-02 were pushes).

What CI doesn't run:

- The site build and its link and `$id` checks, outside `docs-site.yml` and `release-docs.yml`.
- A UI build in the wheel: `ui/companion` has a `build` script (`task companion`, into `ui/companion/dist`), and `test-ui` builds it, but nothing packages it into the wheel or mounts it in serve until M6.2a.
- The viewer bundle: `ui/viewer` bundles three.js and its page script into `packages/benchhand-core/src/benchhand_core/viewer/viewer.js` (`task viewer`), committed so a wheel needs no Node. `task viewer-check`, in `task check`, fails when it is stale. Its test opens the page in Chrome through `ui/viewer/scripts/probe.mjs`, with `PUPPETEER_EXECUTABLE_PATH` as the mermaid tests use.
- End-to-end tests of the CLI and the serve: there are none yet (`docs/testing.md`). The companion page's browser tests run on fixtures, with no server of the project.
- The vulnerability audit as part of the gate: `security.yml` reports it on pull requests, nightly and on demand, outside `check`. The `task audit` step in the `lint` job reports on a pull request (`continue-on-error`) and fails the nightly and on-demand runs.
- `issues-sync`, `contracts-equivalence` and `reference-changes`: these are on demand, and need private files, half an hour, or the network.
- Any workflow for a branch other than `main` until it has a pull request.

### Releases

The release workflows run on `main` and on tags, not on pull requests ([docs/release/candidates.md](release/candidates.md), [ADR-0027](adr/0027-release-please.md)):

- `release-please.yml` runs on each push to `main`. It keeps the release PR up to date: the next candidate's `CHANGELOG.md` entry and its version in `.release-please-manifest.json`. It acts with the release app's token, so CI runs on that PR. Merging the PR makes release-please tag `rc/vX.Y.Z-rc.N` and create an unpublished prerelease.
- `release.yml` runs on that tag. It runs no tests: CI and the merge queue test every commit. It checks that a successful `merge_group` or `workflow_dispatch` run of `ci.yml` exists at the commit (under the HEADGREEN queue a commit that landed ahead of its group's head has no `merge_group` run) and a heavy dispatch run ([Cut a candidate](release/candidates.md#cut-a-candidate)), builds the candidate, installs its wheels, adopts release-please's unpublished release, attaches the assets and publishes it as a prerelease. From rc.10 on it then uploads the candidate's wheels and sdists that PyPI lacks through trusted publishing. Until 2026-12-29 a candidate tag ran `release-candidate.yml`, which is gone.
- `pr-title.yml` fails a pull request whose title isn't a Conventional Commit, because release-please reads only those subjects. A hold goes on a label.
- `release.yml` also runs on a stable tag `vX.Y.Z`. It builds the release as a candidate is built, checks that a passed candidate has its tree (`release-provenance.yml`) and that the build holds every PyPI project, creates and publishes the GitHub release, then uploads the wheels and sdists PyPI lacks through trusted publishing.
- `release-docs.yml` checks the docs site on a `v*` tag push and deploys it when a stable release is published by a person. A release that `release.yml` publishes with its `GITHUB_TOKEN` starts no workflow, so the site isn't deployed for it yet ([docs/release/candidates.md](release/candidates.md#stable-releases)).

## Merge queue

Two pull requests that were each green broke `main` together twice (#477 with #480, and #496's rename). A "require up to date" rule would make every author rebase and wait in turn. A merge queue instead builds each entry on top of the ones ahead of it and tests that tree before it lands (owner decision 2026-12-14).

- **The ruleset:** `.github/rulesets/main.json` is the ruleset of the default branch, `main`. It has a merge queue: squash, entries grouped with `HEADGREEN`, up to 2 entries building at once and at most 4 merged together. Under `HEADGREEN` only the head entry of a group must pass its `merge_group` run: the runs of the entries ahead of it can be cancelled, so a commit that lands as one of those can have no `merge_group` run of its own. The file matches the live ruleset 29457794 (`gh api repos/benchhand/benchhand/rulesets/29457794`). The minimum group size is 1, so the 2-minute wait never holds an entry back. A required check that has not reported after 120 minutes fails the entry; the slowest queue run in the last 40 took 36 minutes. It requires three status checks: `check`, the CI gate, and `pr-title / check`, both bound to GitHub Actions, and `license/cla`. `hooks` is not required. cla-assistant.io also sets `license/cla` on the temporary commit of each queue entry: the last three `merge_group` runs on 2026-12-19 each had it. The ruleset also requires a pull request with no approvals (squash only), a linear history, and blocks force-pushes and deletion of `main`. `tests/test_main_ruleset.py` checks the file.
- **CI on the queue:** `ci.yml` has a `merge_group` trigger, so the queue's temporary branch gets the same run as a pull request. The shard coverage check runs in the merge queue and on a dispatch run (which `release.yml` takes as a candidate's CI evidence), `wheels` on a pull request that changes the wheels' inputs and on every other event, the merge queue included, `provider-conformance` in the heavy tier only, and the plan of the `changes` job tells the gate in `check` which jobs each event runs. `merge_group` takes no path filter, so the pull request trigger has none either.
- **Applying it:** a file in the repository changes nothing by itself, and the ruleset must go on only after the `merge_group` trigger is on `main`: with the queue on and no `merge_group` run, no entry ever gets its `check`. A repository admin runs `gh api --method POST repos/benchhand/benchhand/rulesets --input .github/rulesets/main.json`, or `--method PUT .../rulesets/<id>` to update the ruleset that exists. The bypass list stays empty.
- **Landing:** a pull request lands by joining the queue, not by a direct squash merge. `delivery_land` sees the queue on the base branch and enqueues the reviewed head instead of merging it; it reports `queued` until the queue merges it, then proves the merge and writes the receipt. Land through `delivery_land` only: it checks that every check on the head passed, `license/cla` included, before it enqueues. The queue requires `license/cla` on each entry as well.

## Skipping regeneration when nothing changed: not done

Option (c), no skipping and only parallelism, is the choice. A hash stamp would save little and could pass a stale tree.

- It saves no time. The regeneration in `contracts-check` takes 9 s on its own, and `contracts-check` ends 40 s or more before the tests inside `just check`. Skipping it shortens no run. The tests that regenerate build synthetic contracts in their own `tmp_path`, so a stamp over the real inputs can't skip them.
- The inputs can't all be hashed as files. The generator runs `node` (unpinned: CI installs `lts/*`, and `mise.toml` has no Node), `d2` (pinned, but the hash would cover a version string, not the binary and its layout engine), the TypeSpec compiler and emitter (`contracts/pnpm-lock.yaml`), Ajv (`ui/pnpm-lock.yaml`), datamodel-code-generator and Python (`uv.lock` and the interpreter), `tools/gen/**` and `ui/shared/scripts/gen-contracts.mjs`. An input left out of the hash gives a false pass.
- The outputs would need hashing too, so that a hand edit to a generated file still fails.
- The SVGs are committed byte for byte, and the D2 render tests run only on the pinned `d2`, because the layout is part of the output. Chrome affects only the mermaid render tests, which a stamp wouldn't skip.
- Option (a) would let a local run pass where CI fails. Option (b) adds a CI cache that can go stale, for a step that isn't on the critical path.

## Survey

"Peers" are the four repos above. "Steering" is the `toolchain-quality-observability`, `ci-github-actions` and `project-scaffold` skills and `lang-python-quality`. "Before" is benchhand-next before this change. "Now" says what this change did.

| Concern | Peers | Steering | Before | Recommendation and status |
|---|---|---|---|---|
| Formatting (Python) | slopvac ruff in hook and CI | `ruff format --check` | ruff in `just lint` and CI | Kept. Pre-commit hook and `hooks` job call `just lint`. |
| Lint (Python) | ruff | ruff; add `S` and `C901` | ruff `E F W I B UP C901 PLR*` | Kept. Ruff `S` (security) is not enabled: a recommendation below. |
| Types (Python) | none (slopvac has no Python types gate) | pyright or mypy, strict for new code | `[tool.pyright]` configured but never run; mypy in the dev group, never run; 1,800 errors when run, nearly all in `reference/` | Added pyright 1.1.414 (`just typecheck-python`), scoped to `packages/`, `tests/`, `tools/`. 0 errors. Pre-push and CI. |
| Types (TypeScript) | harness-plugins `tsc` | `tsc --noEmit` | `task typecheck` (ui) | Kept as `task typecheck-ui`. `task typecheck` runs both. |
| Tests | slopvac pytest; platevault nextest | `pytest -x` in CI | `uv run pytest`, wheel tests | Kept. `task test-fast` (`packages/` with pytest-xdist; `pyproject.toml` pins it) added for pre-push. |
| Coverage | slopvac and platevault have coverage workflows (Rust) | Python coverage reported | None | Added pytest-cov 7.1.0 (`task test-coverage`). The CI summary lists files below 100%. No threshold. |
| Dead code | none for Python | vulture at 100% confidence with reviewed exceptions | None | Added vulture 2.16 at 60% confidence, which finds unused functions, classes and variables, not just unused arguments. Config and reasons in `[tool.vulture]`. Pre-push and CI. |
| Duplicate code | none | `jscpd` as a report, not a gate | None | Recommend only. Run `jscpd` once as a report on `packages/` and `tools/` before choosing a threshold. |
| Complexity | slopvac lizard (`-C 15`) | cognitive 15 with `complexipy`; cyclomatic 10-12 | ruff `C901` at 10, `PLR0912/0913/0915`, enforced | Kept, and `complexipy` (cognitive 15, `task complexity`) added at the owner's request (bhn-drppz). It runs as a pinned `uvx` release, like `reuse`, over `packages/`, `providers/` and `tools/` with tests left out; `[tool.complexipy]` holds the limit and the one temporary exclusion. |
| Secrets | slopvac trufflehog (CI) and trivy secret scan; astro-up and platevault gitleaks (hook) | gitleaks offline in the hook, trufflehog over history in CI | None | Added gitleaks 8.30.1 on the staged diff (hook) and over the whole history (`secrets` workflow). trufflehog is the steering's pick for the history scan; gitleaks does both here to keep one tool. Trivy isn't used: see "Trivy against osv-scanner and gitleaks". |
| Dependency vulnerabilities | slopvac osv-scanner on `uv.lock`; Dependabot or Renovate | `pip-audit` or `uv audit`; osv-scanner where several ecosystems share a repo | None | Added osv-scanner 2.7.1 on `uv.lock`, `ui/pnpm-lock.yaml` and `contracts/pnpm-lock.yaml`: it covers Python and pnpm in one tool. 0 findings. Now part of `security.yml` (the shared `supply-chain.yml`), on every pull request and nightly. |
| Licences | slopvac `cargo-deny licenses`; `about.toml` | inventory against policy; REUSE for published source | None; the repo had no `LICENSE` file | The repo is MPL-2.0 (owner decision), checked by REUSE (next row). The dependency allowlist is still open: `osv-scanner --licenses` or `pip-licenses` fits. |
| REUSE | The owner's `benchhand-test-src` and `cad-agent-v6-showcase` (MPL-2.0, `REUSE.toml`) | `reuse lint` in `task check`, the REUSE hook, `fsfe/reuse-action` in a required job | None | Added reuse 6.3.0 (`uvx` in the `justfile`, with the `charset-normalizer` extra), `REUSE.toml`, SPDX headers on the hand-written sources, `LICENSES/`, `NOTICE`. See "REUSE" below. |
| CLA | platevault `cla-assistant.yml` (CLA Assistant v2.6.1, GitHub App token) | n/a | None | Hosted cla-assistant.io, linked to the benchhand organisation, with the Benchhand gist. `CLA.md` is the gist's text. No workflow and no secrets. See "CLA" below. |
| Container image scan | slopvac trivy | digest-pinned Trivy, `trivy image` on the built image | No image yet | Recommend only, for Phase 7: `trivy image` on the image the release builds, in the release workflow, SARIF to code scanning, `exit-code: 1` on HIGH and CRITICAL. |
| SAST | slopvac CodeQL, trivy fs | ruff `S`; CodeQL where supported; Semgrep or Opengrep | None | Added CodeQL (the `codeql` workflow) and ruff `S`. |
| Misconfiguration (IaC) | slopvac `trivy fs` with the misconfig scanner | `trivy config` | None | Removed under ADR-0026. The `trivy` workflow ran `trivy config` nightly and reported nothing, because the repo has no Dockerfile, Kubernetes manifest or Terraform. Add a scan with the first such file. |
| Workflow lint | slopvac actionlint and zizmor | actionlint, zizmor, pinact | None | Added actionlint 1.7.12 and zizmor 1.33.1 (offline in the hook; online audits in CI). Fixed what they found: see below. |
| Action pinning | slopvac pinact, SHA pins; harness-plugins SHA pins; astro-up and platevault use tags | pin by full SHA with a version comment; one updater owns the pins | Tags (`@v4`) | Added pinact 5.0.2. All `uses:` are full SHAs with a comment, each checked against the GitHub API. The hook checks for a full SHA; CI also checks the comment matches. |
| YAML lint | slopvac yamllint | `check-yaml` | None | `check-yaml` in the hook (syntax). yamllint left out: actionlint covers workflows, and the other YAML is small. |
| TOML lint and format | slopvac taplo | `taplo fmt --check` | None | Added taplo 0.10.0 with `.taplo.toml`. |
| Markdown lint | slopvac markdownlint-cli2, Vale, slopvac itself | `markdownlint-cli2` | slopvac on changed `.md` files in CI | Kept slopvac, on the staged `.md` files in the pre-commit hook too (`task prose`). Recommend only: markdownlint would flag the existing ADRs and plan en masse. |
| Spelling | slopvac, astro-up and platevault use typos | typos (cspell as an alternative) | None | Added typos 1.52.2 with `_typos.toml`. |
| Links | slopvac lychee (online in CI, offline option) | `lychee --offline` in a hook, online in CI | None | Recommend only: `lychee --offline` on `docs/` and `README.md`, online weekly. Needs a decision on which URLs to accept. |
| Large files | astro-up (`--maxkb=2000`), platevault | `--maxkb=512` | None | Added `check-added-large-files` at 1 MiB, generated validators excluded (the largest is 900 KiB). |
| Merge conflicts, private keys, line endings | astro-up, platevault | baseline hooks | None | Added merge-conflict, detect-private-key, trailing-whitespace and end-of-file. `mixed-line-ending` is left out: nothing has CRLF. |
| Commit messages | platevault cocogitto; astro-up `semantic-pr` | conventional-pre-commit `--strict` at commit-msg, plus a CI check over the PR range | None; the log already follows `type(scope): subject` | Recommend only: add a commit-msg hook and a CI check, once the owner confirms the scopes. |
| Supply chain and provenance | slopvac `release-provenance.yml`, SHA-checked mise installs | `actions/attest-build-provenance`, OIDC publishing, SBOM | No releases yet | `mise.lock` checksums added. Provenance and SBOM are recommend only until there is a release. |
| Dependabot or Renovate | slopvac and harness-plugins use Renovate | One updater, with cooldowns and action-pin updates | None | Added Renovate, since both peers use it. It updates the action SHAs, `uv.lock`, the pnpm lockfiles, `mise.toml` and the pins in provider manifests. See [Dependency updates](#dependency-updates). |
| Required check | astro-up and slopvac have a gate job | one `ci-gate` job as the only required check | `check` job | The `check` job is the gate, and the `main` ruleset requires it (see "Merge queue"). The `paths-ignore: reference/**` on the PR trigger is gone: a required check that a skipped run never reports would block a pull request that only changes `reference/**`. |

## Trivy against osv-scanner and gitleaks

The brief asked for `trivy fs` (vulnerabilities and secrets) and `trivy config`. Two of those concerns already have a scanner, so Trivy ran `config` only. ADR-0026 removed that workflow too, because the repo holds nothing for it to scan. One scanner per concern, after running all three tools over this tree:

| Concern | Kept | Dropped | Why |
|---|---|---|---|
| Dependency vulnerabilities | osv-scanner | `trivy fs --scanners vuln` | On `uv.lock` and `ui/pnpm-lock.yaml` both report nothing. Trivy skips development dependencies by default and listed no result for `contracts/pnpm-lock.yaml`, whose packages are all dev dependencies, while osv-scanner scans its 250 packages. The two differ only under `research/cel-neutral/`, which ships nothing: Trivy reports 2 HIGH advisories on `golang.org/x/text` and 1 on `lodash-es`, and osv-scanner reports the `lodash-es` ones only. osv-scanner is already a gate, reads every ecosystem here from one tool and uses osv.dev, which aggregates the GitHub advisories. A second scanner would report the same advisories twice and miss the dev-tool lockfile. |
| Secrets | gitleaks | `trivy fs --scanners secret` | gitleaks runs in the pre-commit hook on the staged diff and in CI over the whole history. Trivy scans the tree only: in a probe repo with a key committed and then removed, gitleaks flagged it (`generic-api-key`) and Trivy did not. |
| Misconfiguration | none | `trivy config` | ADR-0026 removed the `trivy` workflow, because the repo holds no Dockerfile or manifest to scan. Add a scan with the first one. |

osv-scanner can emit SARIF (`--format sarif`) for the Security tab; that is a possible later step and the gate doesn't need it.

`trivy config` found nothing on this tree ("Detected config files: 0"). The Phase 7 image brings the first Dockerfile, and its scan is decided then (the "Container image scan" row).

## REUSE

- **Licence:** MPL-2.0, the owner's decision (sole copyright holder). `LICENSE` and `LICENSES/MPL-2.0.txt` hold the text. `LICENSES/` also holds the three texts the third-party files need: Apache-2.0, BSD-2-Clause and the W3C Document License. `NOTICE` records where each third-party file came from.
- **Headers:** `reuse annotate --license MPL-2.0 --copyright "Sjors Robroek" --year 2026` on the hand-written Python, TypeSpec, JavaScript, shell, Go, Rust and TypeScript sources, the workflows and the `justfile`. A new source file without a header fails `reuse lint`.
- **Everything else is in `REUSE.toml`:** documents, JSON, YAML, TOML, lockfiles, SVG, D2, protobuf and the frozen `reference/` tree. YAML is listed by location, not by extension, so a workflow without an SPDX header fails `reuse lint`. Precedence is `closest`, so a header in a file wins.
- **Generated files: `REUSE.toml`, not generator headers.** The generators write Python, TypeScript, JavaScript, JSON Schema and Markdown, and `task contracts-drift` compares their output byte for byte. Headers would mean changing the emitters and every committed output, and JSON can't hold a comment. One table entry covers all of them and leaves drift clean. The cost: `reuse lint` does not object to a hand-written file added under a generated directory. `task contracts-check` does: `contracts_gen check` fails on every file in those directories that a fresh generation doesn't write (`extra`), and `tests/test_contracts_gen.py` covers that case.
- **`research/`:** our own code and recorded output carry our licence. The one third-party file is cel-spec's conformance tests (`research/cel-neutral/conformance/suite.json` and the summary derived from it), kept under Apache-2.0 with the copyright holders named and recorded in `NOTICE`.
- **`reference/`:** the prototype is the owner's, so one table entry covers it. Its 3MF and W3C schema files keep BSD-2-Clause and the W3C licence, as in the owner's `benchhand-test-src`.
- **Package metadata:** `license = "MPL-2.0"` and `license-files = ["LICENSE"]` (PEP 639) in the five package `pyproject.toml` files and the workspace root, with `hatchling>=1.27`, which supports PEP 639. Each package has its own `LICENSE`, a regular file with the root file's bytes, because hatchling reads only files inside the package directory, and a symlink turns into a text file holding its target path where `core.symlinks` is false. `tests/test_package_licences.py` checks that each copy is not a symlink and equals the root file, and (marked `wheel`) that a wheel built from each package's unpacked sdist, with no workspace around it, holds `licenses/LICENSE` with the same bytes. The whitespace fixers skip every `LICENSE`. `license` is also set in `research/cel-neutral/py/pyproject.toml` and in the four `package.json` files.
- **Enforcement:** `task reuse` runs `reuse lint` and is part of `task check`. The `reuse` hook comes from `fsfe/reuse-tool` at `v6.3.0`. CI's `lint` job runs `task reuse` (the gate `check` needs `lint`), and the `hooks` job skips the hook so the check runs once. CI doesn't use `fsfe/reuse-action`, a Docker action. `task reuse` runs reuse 6.3.0 with the `charset-normalizer` extra through `uvx`; mise's pipx backend failed on the self-hosted pool, so reuse is no longer a mise tool.
- **Required job:** the `main` ruleset requires `check` (see "Merge queue"). The REUSE step sits in `lint`, which `check` needs.

## CLA

- The CLA is checked by the hosted [CLA Assistant](https://cla-assistant.io). The benchhand organisation is linked there, with the Benchhand gist (`235173e8c3e2efb8de2ec9858e8b36a4`), so this repository is covered. It needs no workflow and no secrets.
- The service posts the `license/cla` status check on each pull request. A contributor signs once through the link in its comment, and the signature covers later pull requests.
- `CLA.md` is byte for byte the gist's text and the text in benchhand/benchhand-legacy. A change to `CLA.md` updates the gist in the same change. `CONTRIBUTING.md` explains signing, contributions from an employer and the accounts that do not sign.

## What the new tools found

- **pyright:** 1,816 errors on the default config, 1,796 of them in `reference/` and 8 in `research/`. Scoped to the code the repo owns, 6 remained. Three were `ContractValidator` used as a type, though it is a variable made by `validators.extend`: fixed by typing the three parameters as `jsonschema.protocols.Validator` (`tools/gen/contracts_gen/examples.py`). Three were in `tools/probe/probe.py`, a PEP 723 script whose `mcp` dependency the workspace doesn't install: excluded.
- **vulture:** five names nothing used, now removed: `JsonObject` (`record/model.py`), `GuidelineDigests` (`record/evidence/guidelines.py`), `RESULTS` and `RESOLVED` (`record/evidence/results.py`), `EXPORT_3MF` (a test) and `Judge` (`tools/equiv/replay.py`). The other hits were framework-called and are listed with their reasons in `[tool.vulture]`: pydantic's `model_config`, the `__exit__` arguments, `@pytest.fixture`, a typer command, a monkeypatched `Path.unlink` signature, a pydantic field a test assigns, and the reference-map `inferred` field.
- **typos:** 3,067 hits, nearly all in `reference/`, generated files and recorded output. After excluding those (`_typos.toml`) the real source flagged `PN` as `ON` (a part number, so `PN`, `Pn` and `pn` are allowed), `ded` (a process code in `contracts/record/product.tsp`) and `aproved` (a misspelling used on purpose in ADR-0020). `_typos.toml` skips `research/`, whose inputs misspell field names to see how each evaluator fails. Nothing else in the source was misspelled.
- **gitleaks:** 29 hits over 500 commits, all the `generic-api-key` rule. Two sources, both false positives and both allowlisted by path in `.gitleaks.toml`, for the `generic-api-key` rule only (`targetRules`): the minified generated validators in `ui/shared/contracts/`, and sha256 part keys in a `reference/` fixture. Another rule still fires on those paths: a probe repo with an AWS access key in `ui/shared/contracts/` was flagged as `aws-access-token`. The allowlists are path-wide because the validators change with every regeneration, so a per-match fingerprint would go stale on each one.
- **taplo:** `pyproject.toml` needed reformatting after the new config was added. Run with the repo's config it finds nothing else. Without a config it walks `reference/` and `target/`, hence `.taplo.toml`.
- **end-of-file fixer:** would have rewritten two recorded evidence fixtures (`lamp_arm_*.412b5d9.json`) and `.pi/settings.json`. The hook skips them, and the generated and verbatim files too: a fixed copy would stop matching its source or fail `just contracts-drift`.
- **actionlint:** one shellcheck finding (SC2086) in the prose-gate step: an unquoted `$files`, which is intended. Suppressed in place with a reason.
- **zizmor:** seven findings in `ci.yml`: five unpinned actions, one template injection (`${{ github.base_ref }}` inside a `run:` script, now passed through `env`), and `actions/checkout` persisting credentials (now `persist-credentials: false`; the repo is public, so the later `git fetch` needs none). Plus an unpinned `just` version: now 1.59.0.
- **pinact:** pinned all six actions. Each SHA was checked against the GitHub API: the tag in the comment resolves to the same commit. The major versions are unchanged (`checkout` v4, `setup-uv` v6, and so on); newer majors exist and are left to the updater.
- **osv-scanner:** no vulnerabilities in 347 locked packages.

## Left for the owner

- ruff's `S` rules, for SAST; they are free. CodeQL runs: first as GitHub's default setup, now as the `codeql` workflow, nightly.
- Semgrep or Opengrep. The container image scan (`trivy image`) waits for the Phase 7 image.
- Mutation testing. The steering puts it in a scheduled job. It would be slow on this suite.
- An SBOM and OIDC publishing, with the Phase 7 publishing steps. Release candidates attest their build provenance already (`actions/attest` in `release.yml`, [docs/release/candidates.md](release/candidates.md)).
- Code scanning must be enabled on the repository for CodeQL's results. The API reports it as configured.
- The dependency licence allowlist (`osv-scanner --licenses` or `pip-licenses`), now that the repo's own licence is set.
- A commit-msg hook and a PR-range commit check.
- A markdown link check (lychee) over `docs/` and `README.md` (`task lint-links` covers `docs/contract/generated` only; `docs/specs/selection-change-impact.md` links a missing `approvals.md`), and markdownlint.
- `jscpd` as a duplication report.
- `mypy` is in the dev group and unused since pyright is the gate; drop it if the owner agrees.
- Hooks live in the clone's `.git/hooks`, which the worktrees share. This machine's `core.hooksPath` points at a system-wide directory, so `prek install` refuses without `--force`. `task hooks-install` doesn't pass it: it is the owner's call whether to chain the system hooks.

## Dependency updates

Renovate owns every version pin. The config is `renovate.json` at the repo root, and the Renovate app is installed on the `benchhand` organisation.

- **What it updates:**
  - the Python workspace (`pyproject.toml` and `uv.lock`);
  - the pnpm workspaces (`contracts/`, `ui/`, `site/`);
  - the CEL compiler's Go module (`tools/celcheck/go.mod`, with `go mod tidy` after a bump);
  - the mise tools in `mise.toml`;
  - GitHub Actions, pinned by full SHA with a version comment;
  - the uv version that `setup-ci` installs, through a regex manager that reads the `# renovate:` comment above `version:` in `.github/actions/setup-ci/action.yml`;
  - the lockfiles, refreshed monthly.
- **Provider manifests:** in `benchhand-provider.toml`, a FreeCAD addon pin (`url` and a 40-digit `commit`) moves to the head of the addon's default branch, and an exact uv dependency such as `build123d==0.13.0` moves to the next PyPI release. Each addon gets its own PR, with `FreeCAD addon <name>` in the title, because each needs its geometry comparison test (design D-8).
- **Pinned downloads:** a download pinned by URL and sha256, in a provider manifest's `files` or in `freecad-versions.toml` (`pins-refresh` rewrites its `sha256`, not its `size_bytes`, so a changed size is edited by hand), is checked by `task pins-check`; one from a GitHub release has a regex manager for a GitHub release URL: Renovate moves the tag in the URL (and in the file name when it holds the tag), in its own PR, with `pinned download <name>` in the title. Renovate can't recompute the sha256 (renovatebot/renovate discussions 22183 and 26022), so the PR fails CI until someone runs `task pins-refresh` on its branch and commits the result. The task downloads each pin, hashes the bytes and rewrites the `sha256` line, keeping the file's comments; `task pins-refresh -- <ref>` downloads only the pins that differ from the files at `<ref>`. Review its diff, because the new hash is whatever the URL serves now. The CI `pins` job runs `task pins-check`, which downloads the pins and fails with a message naming `task pins-refresh` when a hash is stale. A pull request checks the pins that differ from its base, and the nightly run checks them all. A download from a host with no Renovate datasource (CalculiX's `www.dhondt.de`, say) gets no bump PR, but the nightly `pins-check` still notices a changed file. Each pin must be its own TOML table with `url` and `sha256` on separate lines; the tool refuses any other layout instead of skipping it.
- **Dependabot:** security alerts stay on. Version updates are not used, so there is no `.github/dependabot.yml`.
- **D2 and buf:** the contract generators refuse any version other than the one they name (`domain_d2.py`, `cel_proto.py`). Renovate moves those constants together with `mise.toml`. These PRs change committed generated output, so each waits for approval on the Dependency Dashboard. D2 and buf each get their own group, and D2 minors, patches and majors get separate groups, so a tool's `mise.toml` pin and generator constant move in one PR and a D2 0.x minor never shares a PR with a patch.
- **When:** updates run before 06:00 on Mondays, with at most 6 PRs open at a time. A new release waits 7 days. Security fixes skip both the wait and the schedule.
- **Grouping:** minor and patch updates are grouped per ecosystem. A major update, and a minor on a 0.x package (a break under semver item 4), wait for approval on the Dependency Dashboard.
- **Titles:** every PR title has the form `chore(deps): …`, which passes the `pr-title` check that release-please reads.
- **Pinned by hand:** the reuse version in `Taskfile.yml` (`task reuse`) is not a mise tool, so Renovate doesn't move it. Move it together with the `rev` of the `fsfe/reuse-tool` hook in `.pre-commit-config.yaml`.
- **Not covered:** `reference/`, `research/`, `.specify/` and `tests/fixtures/` are ignored. A `mise.toml` bump also needs `mise.lock` regenerated. The hosted app can't run `mise lock`, so that is done on the PR before it merges.

## Worktrees

- Pi packages (`.pi/settings.json`) install into `.pi/npm/`, which git ignores, so a fresh worktree has none and its agents (`ui-ux-specialist`, `design-critic` and the rest of the design plugin) don't resolve. Pi must trust the worktree's project first; on an untrusted checkout `pi install -l` refuses. Then run `task setup-worktree` in each new worktree: it runs `pi install -l` for every listed package. Don't symlink `.pi/npm` from another checkout.
- The design plugin's Playwright server (`.pi/mcp.json`) needs `~/.cache/pi-design-playwright` to exist, `npx` on PATH and Google Chrome. The server's `--browser chrome` flag takes precedence over `PLAYWRIGHT_MCP_BROWSER`, so Chromium is no fallback. The impeccable detector needs `mise use -g npm:impeccable` (4.10.0 or later); its skill pack comes from `impeccable install -y --providers=pi --scope=project --no-hooks`.
