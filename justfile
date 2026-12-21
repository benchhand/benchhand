# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

# benchhand-next developer tasks.

default: check

# The tools pinned in mise.toml are not on PATH until mise is activated. Without this guard the recipe fails
# with a bare "command not found" (exit 127).
[private]
_need tool:
    @command -v {{tool}} >/dev/null || { echo "{{tool}} not found: run \`mise install\`, then \`mise activate\` (or prefix with \`mise x --\`)" >&2; exit 1; }

# Lint, type-check and test everything, and check the generated contract code. The git hooks
# (.pre-commit-config.yaml) and CI (.github/workflows/ci.yml) call the same recipes; docs/tooling.md maps each
# check to where it runs. `audit`, `secrets-history` and `lint-workflows-online` need the network and run in CI.
# The committed function map, inventory, issue register, catalogue and specs are checked by tests in tests/, so
# `test` covers `reference-map`, `inventory`, `issues`, `capabilities` and `specs`.
checks := "test test-fuzz test-wheel provider-conformance provider-sheet-flatmat test-go cel-conformance cel-extensions cel-crosscheck cel-spec cel-bundles-check contracts-check typecheck reuse lint spell lint-toml lint-workflows dead-code import-lint"

# Runs the recipes in `checks` side by side, each into its own log. It prints the log of each recipe that
# failed, then one line per recipe with its time, and fails if any recipe failed. The tests come first in
# `checks` because they take longest.
check:
    #!/usr/bin/env bash
    set -uo pipefail
    # The recipes run side by side, so reuse must not see bytecode the tests write mid-scan: its ignore list
    # is read once at the start, and a .pyc created after it counts as an unlicensed file.
    export PYTHONDONTWRITEBYTECODE=1
    logs=$(mktemp -d "${TMPDIR:-/tmp}/benchhand-check.XXXXXX")
    for recipe in {{checks}}; do
        (
            start=$(date +%s)
            "{{just_executable()}}" "$recipe" > "$logs/$recipe.log" 2>&1
            echo "$? $(( $(date +%s) - start ))" > "$logs/$recipe.status"
        ) &
    done
    wait
    failed=""
    for recipe in {{checks}}; do
        read -r code _ < "$logs/$recipe.status"
        if [ "$code" -ne 0 ]; then
            failed="$failed $recipe"
            printf '\n==> %s failed (exit %s):\n' "$recipe" "$code"
            cat "$logs/$recipe.log"
        fi
    done
    echo
    for recipe in {{checks}}; do
        read -r code seconds < "$logs/$recipe.status"
        if [ "$code" -eq 0 ]; then status=ok; else status=FAILED; fi
        printf '%-16s %-7s %4ss\n' "$recipe" "$status" "$seconds"
    done
    if [ -n "$failed" ]; then
        echo "check failed:$failed (logs in $logs)" >&2
        exit 1
    fi
    rm -rf "$logs"

# The Python lint (ruff) and the Go lint of tools/celcheck/ (`lint-go`).
lint: lint-go
    uv run ruff check .
    uv run ruff format --check .

# The CEL compile tool, tools/celcheck/ (ADR-0020), a Go module. GOTOOLCHAIN=local keeps `go` from fetching another
# toolchain than the one mise.toml pins.
celcheck := "tools/celcheck"

# Build the compile tool into `out` (default build/celcheck/benchhand-celcheck, which git ignores).
cel-tool out=(justfile_directory() / "build" / "celcheck" / "benchhand-celcheck"): (_need "go")
    cd {{celcheck}} && GOTOOLCHAIN=local CGO_ENABLED=0 go build -trimpath -o "{{out}}" .

# The Go tests of the compile tool.
test-go: (_need "go")
    cd {{celcheck}} && GOTOOLCHAIN=local go test ./...

# The extension proofs (spec 002, FR-042, SC-011): each function of each enabled extension checks and evaluates on
# both engines, cel-go through the compile tool's checker and cel-expr-python through the host, over the shared
# cases in tests/fixtures/cel/extensions/. An extension that fails on an engine gives a
# `cel.conformance.extension_failed` finding naming the extension, its version and the engine, and the run exits
# non-zero. The owner decides whether the extension leaves the profile.
cel-extensions: (_need "go")
    cd {{celcheck}} && GOTOOLCHAIN=local go test -count=1 -run '^TestExtensions' .
    uv run pytest packages/benchhand-core/tests/cel/test_extensions.py

# The supported-profile conformance run (spec 002, FR-035; SC-001, SC-005, SC-006): the shared case sets of
# tests/fixtures/cel/ (accept, reject, profile, presence, explanations, policy-refusals, stale) on both engines, the
# compile tool through its Go tests and the host through test_conformance.py. Each set gives one verdict per case and
# is compared with the case file's, so the run exits non-zero when a case is missing from one engine's run or gives
# another verdict there, and when a shipped scope has no case of each SC-001 reject kind. The host also evaluates
# every payload the tool compiles to the value its case gives. The generated test scopes need uv and buf.
cel-conformance: (_need "go")
    cd {{celcheck}} && GOTOOLCHAIN=local go test -count=1 -run '^TestConformance' .
    uv run pytest packages/benchhand-core/tests/cel/test_conformance.py

# Both checkers of record, `benchhand-celcheck check` and `CelHost.check`, on every standalone expression the flow
# ships, each against its slot's scope (spec 002, FR-036). Fails when they disagree on whether an expression checks
# or on its type, when both refuse it, and when both accept a type other than the slot's. It runs on spec 001's
# shipped flow.yaml and on the slot that flow leaves empty (reapproval_scope, refused by the loader until the
# approvals spec). Exit 1 is a failed expression, 2 a check that couldn't run.
cel-crosscheck flows="packages/benchhand-core/src/benchhand_core/flow/data/flow.yaml tests/fixtures/cel/slot-expressions.yaml": cel-tool
    PYTHONPATH=tools/cel_crosscheck uv run --all-packages --locked python -m cel_crosscheck --tool build/celcheck/benchhand-celcheck {{flows}}

# The CEL specification's simple tests on both engines, against the failure baselines beside the suite
# (tests/fixtures/cel/spec-simple/; spec 002, FR-037). It builds the compile tool first. It fails when an engine
# is missing from the run, when a test outside an engine's baseline fails and when a baseline test passes.
cel-spec: (_need "go")
    #!/usr/bin/env bash
    set -euo pipefail
    tool="${TMPDIR:-/tmp}/benchhand-cel-spec-$$"
    trap 'rm -f "$tool"' EXIT
    "{{just_executable()}}" cel-tool "$tool"
    PYTHONPATH=tools/cel_spec uv run --all-packages --locked python -m cel_spec "$tool"

# benchhand's own rule lists (spec 002, FR-032), the stems of the `*.celpolicy` files in the flow's package data. A
# stem's kind is the stem with `-` read as `_`, and its scope is `rule_list.<kind>`.
rule_lists_dir := "packages/benchhand-core/src/benchhand_core/flow/data"
rule_list_stems := "checks-by-iteration dispatch fidelity rigor"

# Compile each of benchhand's rule lists into its `<stem>.celbundle.json` beside it (spec 002, FR-021, FR-041), with
# the compile tool this checkout builds. Run it after editing a list or a scope, and commit the bundles.
cel-bundles: (_need "go")
    #!/usr/bin/env bash
    set -euo pipefail
    tool=$(mktemp -d "${TMPDIR:-/tmp}/benchhand-cel-bundles.XXXXXX")/benchhand-celcheck
    trap 'rm -rf "$(dirname "$tool")"' EXIT
    "{{just_executable()}}" cel-tool "$tool"
    for stem in {{rule_list_stems}}; do
        kind="${stem//-/_}"
        "$tool" compile --scope "packages/benchhand-contracts/src/benchhand_contracts/cel/rule_list.$kind.profile.json" \
            --kind "$kind" "{{rule_lists_dir}}/$stem.celpolicy"
    done

# Fail when a shipped rule list's bundle is stale (spec 002, FR-021, SC-007): `verify` judges each bundle as the host
# does, so an edited list, a changed scope profile and a checker other than the one of record each fail. It writes
# nothing; `just cel-bundles` repairs it. Every list is judged, and the recipe exits 1 if any failed.
cel-bundles-check dir=rule_lists_dir: (_need "go")
    #!/usr/bin/env bash
    set -uo pipefail
    tool=$(mktemp -d "${TMPDIR:-/tmp}/benchhand-cel-bundles.XXXXXX")/benchhand-celcheck
    trap 'rm -rf "$(dirname "$tool")"' EXIT
    "{{just_executable()}}" cel-tool "$tool" || exit 1
    status=0
    for stem in {{rule_list_stems}}; do
        kind="${stem//-/_}"
        if ! "$tool" verify --scope "packages/benchhand-contracts/src/benchhand_contracts/cel/rule_list.$kind.profile.json" \
            "{{dir}}/$stem.celpolicy"; then
            echo "stale bundle: {{dir}}/$stem.celbundle.json (run \`just cel-bundles\`, then commit it)" >&2
            status=1
        fi
    done
    exit $status

# Compile each shipped rule list from a temporary copy and require the result to match the committed bundle byte for
# byte (spec 002, FR-021, FR-041). Unlike `cel-bundles`, it writes nothing into the checkout. CI runs it beside
# `cel-bundles-check`, so the pinned tool both compiles and verifies the lists. Every list is judged, and the recipe
# exits 1 if any differed.
cel-bundles-recompile dir=rule_lists_dir: (_need "go")
    #!/usr/bin/env bash
    set -uo pipefail
    work=$(mktemp -d "${TMPDIR:-/tmp}/benchhand-cel-bundles.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    "{{just_executable()}}" cel-tool "$work/benchhand-celcheck" || exit 1
    status=0
    for stem in {{rule_list_stems}}; do
        kind="${stem//-/_}"
        mkdir -p "$work/$stem"
        if ! cp "{{dir}}/$stem.celpolicy" "$work/$stem/" \
            || ! "$work/benchhand-celcheck" compile --scope "packages/benchhand-contracts/src/benchhand_contracts/cel/rule_list.$kind.profile.json" \
                --kind "$kind" "$work/$stem/$stem.celpolicy" \
            || ! cmp -s "$work/$stem/$stem.celbundle.json" "{{dir}}/$stem.celbundle.json"; then
            echo "bundle differs from a fresh compile: {{dir}}/$stem.celbundle.json (run \`just cel-bundles\`, then commit it)" >&2
            status=1
        fi
    done
    exit $status

# The CEL rules pipeline's smoke (spec 002 Phase 2 review gate, bead bhn-b52q) in `dir`, a fresh folder: a copy of
# the record under `dir/project/design/` with one project rule list, benchhand's four lists loaded by their bundles,
# the project list compiled once and then a cache hit, the lists evaluated on the record migrated and on the example
# record, and FR-048's sizes. It builds the compile tool into `dir/celcheck/` and selects it with
# BENCHHAND_CELCHECK. `args` go to the tool (`--record`, `--example`). It exits 1 on any unexpected outcome.
cel-smoke dir *args: (_need "go")
    #!/usr/bin/env bash
    set -euo pipefail
    dir=$(cd "{{dir}}" && pwd)
    "{{just_executable()}}" cel-tool "$dir/celcheck/benchhand-celcheck"
    BENCHHAND_CELCHECK="$dir/celcheck/benchhand-celcheck" PYTHONPATH=tools/cel_smoke \
        uv run --all-packages --locked python -m cel_smoke "$dir" {{args}}

# gofmt, go vet and a cyclomatic limit of 10 (gocyclo) on the compile tool, with golangci-lint
# (tools/celcheck/.golangci.yml).
lint-go: (_need "go") (_need "golangci-lint")
    cd {{celcheck}} && GOTOOLCHAIN=local golangci-lint run ./...

# Licence and copyright data on every file (SPDX headers, REUSE.toml, LICENSES/).
# `uvx` runs the REUSE tool at the version that .pre-commit-config.yaml pins for the hook (move them together). It is
# not a mise tool: mise's pipx backend failed on the self-hosted pool. The extra is the encoding detector reuse needs.
# It takes a subcommand and its arguments, `lint` by default (the tests run `lint-file` through it, so the pin lives here only).
reuse +args='lint':
    uvx --from 'reuse[charset-normalizer]==6.3.0' reuse {{args}}

# Spelling in source, docs and config (_typos.toml lists what is left out and why).
spell: (_need "typos")
    typos --force-exclude

# TOML formatting (.taplo.toml).
lint-toml: (_need "taplo")
    taplo fmt --check

# Workflow syntax, security and action pins, offline: the hook's check. A pin is checked for being a full
# SHA; `lint-workflows-online` also checks that it matches its version comment and runs zizmor's online audits.
lint-workflows: (_need "actionlint") (_need "zizmor") (_need "pinact")
    actionlint
    zizmor --offline --min-severity medium .github
    pinact run --fix=false --no-api

# CI only: needs GITHUB_TOKEN (the rate limit without one is too low for the pin check).
lint-workflows-online: (_need "zizmor") (_need "pinact")
    zizmor --min-severity medium .github
    pinact run --check --verify-comment
    bash tools/ci/verify-git-pins.sh

# Code that nothing uses, at the confidence and with the whitelist set in pyproject.toml ([tool.vulture]).
dead-code:
    uv run vulture

# The import contracts of [tool.importlinter] (spec 010 FR-040, spec 011 FR-022): the core reaches no CAD kernel,
# FreeCAD or provider package, and the edge reaches a tool body only through the gate. No cache: it would write
# `.import_linter_cache/` into the checkout, which `reuse` flags.
import-lint:
    uv run lint-imports --no-cache --no-logo

# Secrets in the staged changes: the pre-commit hook's check. Offline.
secrets: (_need "gitleaks")
    gitleaks git --pre-commit --staged --redact --no-banner

# Secrets anywhere in the history: CI, and on demand. Offline.
secrets-history: (_need "gitleaks")
    gitleaks git --redact --no-banner

# Secrets in the commits after `base` only: the pull request or merge group range in CI's `lint` job. Offline.
# `--diff-merges=remerge` scans what a merge's resolution added, and not the other side's changes again; it handles
# two-parent merges only, so an octopus merge in the range is refused.
secrets-range base: (_need "gitleaks")
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -n "$(git rev-list --min-parents=3 '{{base}}..HEAD')" ]; then
        echo "secrets-range: an octopus merge in the range; its resolution can't be scanned" >&2
        exit 1
    fi
    gitleaks git --log-opts="--diff-merges=remerge {{base}}..HEAD" --redact --no-banner

# Known vulnerabilities in the locked dependencies. Queries osv.dev, so it fails on a new advisory against a
# dependency that did not change: CI runs it nightly (security.yml). It audits the three product and workspace
# lockfiles only, not the tools pinned in mise.toml or the reuse install.
audit: (_need "osv-scanner")
    osv-scanner scan source --lockfile uv.lock --lockfile ui/pnpm-lock.yaml --lockfile contracts/pnpm-lock.yaml

# Pinned downloads (a provider manifest's `files`, freecad-versions.toml): Renovate bumps a URL but can't recompute
# its sha256 (tools/pins, docs/tooling.md "Dependency updates"). `pins-check` downloads each pin and fails, naming
# `just pins-refresh`, when a hash is stale; `pins-refresh` rewrites those hashes from the downloaded bytes.
# `since` is a git ref: only the pins that differ from the files at that ref are downloaded (CI passes the PR's
# base). Without it every pin is downloaded. Both need the network, so `check` doesn't run them; CI does.
[positional-arguments]
pins-check since="":
    PYTHONPATH=tools/pins uv run --locked python -m pins check ${1:+--since "$1"}

# Rewrite the sha256 of each pinned download from its downloaded bytes. Review the diff: the new hash is whatever
# the URL serves now.
[positional-arguments]
pins-refresh since="":
    PYTHONPATH=tools/pins uv run --locked python -m pins refresh ${1:+--since "$1"}

# Type-check the Python (pyright, [tool.pyright]) and the TypeScript in ui/, the generated contract types included.
typecheck: typecheck-python typecheck-ui

typecheck-python:
    uv run pyright

typecheck-ui:
    pnpm --dir ui typecheck

# The tests, in parallel (pytest-xdist). Each test writes only below its own tmp_path.
test:
    uv run pytest -n auto

# The unit and API tests under packages/, in parallel: the pre-push hook's subset. `test` also runs tests/, the
# contract, diagram and function-map tests, which regenerate and render.
test-fast:
    uv run pytest packages -n auto

# The tests, in parallel, with line coverage of packages/ and tools/ ([tool.coverage]). A report, not a gate:
# there is no threshold. CI puts the table in the job summary.
test-coverage:
    uv run pytest -n auto --cov --cov-report=term-missing:skip-covered --cov-report=xml

# The pytest-randomly seed every shard and the completeness check use. A shard's membership comes from the order
# pytest-split sees the tests in, and tests of equal recorded duration tie on that order. A fixed seed gives every
# separate pytest session (each CI job) the same order, so the shards neither share a test nor drop one. Local
# runs of the other recipes keep a random seed each time.
shard_seed := "0"

# One shard of the tests, in parallel, with line coverage data and no report: CI runs one per `test-shard` matrix job
# outside pull requests, and the `check` job merges the data. pytest-split deals the tests out by the durations in
# tests/.test_durations. The shards together run exactly the tests `test` runs.
test-shard group splits:
    uv run pytest -n auto --randomly-seed={{shard_seed}} --cov --cov-report= --splits {{splits}} --group {{group}} --splitting-algorithm least_duration --durations-path tests/.test_durations

# One shard of the tests as `test-shard` deals them, without coverage: the merge queue's `test-shard` matrix job.
test-shard-no-cov group splits:
    uv run pytest -n auto --randomly-seed={{shard_seed}} --splits {{splits}} --group {{group}} --splitting-algorithm least_duration --durations-path tests/.test_durations

# The marks the default `addopts` leaves out, plus `heavy`: the tests a pull request does not run. A second `-m` replaces
# the one in `addopts`, so the whole expression is repeated here.
pr_marks := "not wheel and not eval and not agent and not fuzz and not bench and not freecad_compat and not gate_run and not heavy"

# One shard of a pull request's tests: the default tests without the `heavy` ones (tests/heavy-tests.txt), without
# coverage. The merge queue, the nightly run and a release candidate run `test-shard-no-cov` or `test-shard` instead.
test-shard-pr group splits:
    uv run pytest -n auto --randomly-seed={{shard_seed}} -m "{{pr_marks}}" --splits {{splits}} --group {{group}} --splitting-algorithm least_duration --durations-path tests/.test_durations

# Fail unless the `splits` shards of `test-shard` together collect exactly the tests `test` collects: every test
# in one shard, none in two. A mismatch would mean a test CI never runs. CI runs it in the `shards` job, for the
# shard count the `changes` job of ci.yml sets.
test-shards-complete splits:
    #!/usr/bin/env bash
    set -euo pipefail
    work=$(mktemp -d "${TMPDIR:-/tmp}/benchhand-shards.XXXXXX")
    trap 'rm -rf "$work"' EXIT
    # addopts in pyproject.toml already holds one -q; a second turns the node ids into per-file counts.
    collect() { uv run pytest --collect-only --randomly-seed={{shard_seed}} "$@" | grep '::' | sort; }
    collect > "$work/full"
    : > "$work/union"
    for group in $(seq 1 {{splits}}); do
        collect --splits {{splits}} --group "$group" --splitting-algorithm least_duration --durations-path tests/.test_durations > "$work/shard-$group"
        cat "$work/shard-$group" >> "$work/union"
    done
    sort -o "$work/union" "$work/union"
    full=$(wc -l < "$work/full" | tr -d " ")
    union=$(wc -l < "$work/union" | tr -d " ")
    if [ "$full" -eq 0 ] || ! cmp -s "$work/full" "$work/union"; then
        echo "shards: {{splits}} shards collect $union test ids (duplicates counted) but the full run collects $full" >&2
        diff "$work/full" "$work/union" | head -20 >&2 || true
        exit 1
    fi
    echo "shards: {{splits}} shards collect the $full tests of the full run, each once"

# Refresh the durations `test-shard` splits by, after tests are added or slowed down. A stale file only costs
# balance between the shards, never a test. The echo ends the file with a newline, which the pre-commit
# end-of-file fixer requires.
test-durations:
    uv run pytest -n auto --store-durations --clean-durations --durations-path tests/.test_durations
    echo >> tests/.test_durations

# The fuzz targets of the release eval (spec 017) at HYPOTHESIS_PROFILE, `ci` by default: serially, without
# pytest-xdist and without pytest-randomly, so the corpus replay item (tests/fuzz/test_f00_replay.py, collected first)
# runs before any generation: a shuffled order could generate first and still pass. The other test recipes leave them out.
test-fuzz:
    uv run pytest -p no:xdist -p no:randomly --timeout=0 -m fuzz tests/fuzz

# The corpus replay of every fuzz target alone (spec 017 FR-030): the one item that runs before any generation. A pull
# request's `fuzz` job runs it.
test-fuzz-replay:
    uv run pytest -p no:xdist -m fuzz tests/fuzz/test_f00_replay.py

# The fixed cases of the fuzz targets, serially: the seeds, the matrices, the corpus replay and the harness checks,
# without the cells marked `fuzz_generation`, which spend the target's budget on generated examples. A merge group's
# `fuzz` job runs it; a heavy-tier run runs `test-fuzz`.
test-fuzz-matrix:
    uv run pytest -p no:xdist -p no:randomly --timeout=0 -m 'fuzz and not fuzz_generation' tests/fuzz

# The review-gate runs of a whole project through the gate tools (`gate_run`), which `addopts` leaves out of every
# other recipe. The heavy tier runs them: the nightly run and a release candidate (`provider-conformance` job).
test-gate-run:
    uv run pytest -m gate_run -o addopts="-q -p benchhand_pytest_env"

# The wall-time budgets of the plan's performance goals (host overhead for a 60 KiB message, spec 010 SC-002),
# serially, without pytest-xdist, so another test's load doesn't count. Run it on a quiet machine, not in `check`.
bench:
    uv run pytest -p no:xdist --timeout=0 -m bench packages

# The tests that build a wheel and install it in a fresh venv (docs/testing.md).
test-wheel:
    uv run pytest --timeout=0 -m wheel

# The conformance kit's provider half against every built-in provider (each manifest under
# benchhand_core.providers.builtin) and the reference provider, packages/benchhand-provider/examples/echo
# (spec 010 FR-060, SC-001). Prints every case of each provider. Exit 0 when each case passes or doesn't apply, 1
# when one fails, 2 when one is incomplete or a provider can't be run. With `--manifest <path>` it runs the kit against
# that one manifest instead, such as the FreeCAD runner's test manifest (spec 015):
# `just provider-conformance --manifest providers/freecad/tests/cad_app/freecad-test.toml`.
[positional-arguments]
provider-conformance *args:
    PYTHONPATH=tools/provider_conformance uv run python -m provider_conformance "$@"

# The sheet-flatmat provider's tests, in its own uv project: flatmat brings OCP, which stays out of the root
# workspace (providers/sheet-flatmat/README.md). They start the provider and drive it with the conformance kit.
provider-sheet-flatmat:
    uv run --project providers/sheet-flatmat --locked pytest providers/sheet-flatmat/tests -n 4

# The FreeCAD provider's lock (spec 015, FR-046; providers/freecad/README.md): `uv lock` providers/freecad/lock/, export
# requirements.lock beside the built-in manifest and set the manifest's lock sha256. With `--check` it writes nothing
# and exits 1 on any drift.
freecad-lock *args:
    uv run python providers/freecad/lock/freecad_lock.py {{args}}

# The kernel providers' locks (spec 016, FR-006; providers/kernel/README.md, Locks): `uv lock` each lock project
# under providers/kernel/locks/, export its lock and test lock, and set each manifest's lock sha256. With `--check`
# it writes nothing and exits 1 on any drift.
[positional-arguments]
kernel-lock *args:
    PYTHONPATH=tools/kernel_env uv run --locked python -m kernel_env lock "$@"

# Build kernel-cadquery's or kernel-build123d's environment from its manifest's lock through spec 010's environment
# builder, with the workspace packages as wheels built from this checkout, and print its folder.
kernel-env provider:
    PYTHONPATH=tools/kernel_env uv run --locked python -m kernel_env env {{provider}}

# Run a kernel suite (`cadquery`, `build123d` or `standalone`) in its environment, built from its test lock:
# `just kernel-test build123d -- providers/kernel/tests/kernel`. Without paths it runs the suite's own tests. These
# need a real kernel, so the pull request job never runs them; CI's `provider-conformance` job does (docs/testing.md).
[positional-arguments]
kernel-test suite *args:
    PYTHONPATH=tools/kernel_env uv run --locked python -m kernel_env test "$@"

# The conformance kit's registration smoke cases against kernel-cadquery or kernel-build123d (spec 016, FR-007):
# the kit's per-manifest runner, inside the provider's environment built from its manifest's lock, starts the
# provider from its manifest with the conformance-inputs.json beside it. `just kernel-conformance build123d`.
kernel-conformance provider:
    PYTHONPATH=tools/kernel_env uv run --locked python -m kernel_env conformance {{provider}}

# The release gate's command items, as CI runs them (docs/release/readiness-gate.md): every pinned command is
# configured as trusted, the tag names a configured candidate, and each candidate's acceptance passes. `tag` is
# optional: without it every configured candidate is checked. Exit 1 when an item fails, 2 when one can't run.
# The tag reaches the script as a positional argument, never as recipe text, so the validator sees it whatever
# characters it holds.
[positional-arguments]
release-gate-ci tag="":
    PYTHONPATH=tools/release uv run --locked python -m release_gate gate --commands-only ${1:+--tag "$1"}

# Every item of the release gate for `tag`, before it is pushed: the command items, the tracker items (needs bd),
# the owner's sign-offs of the earlier candidates, read from tools/release/release-evidence.toml (not
# committed; `--evidence` in the script names another file), and the tag ruleset (needs gh).
[positional-arguments]
release-gate tag:
    PYTHONPATH=tools/release uv run --locked python -m release_gate gate --tag "$1"

# The published contract schemas, generated from contracts/*.tsp.
schemas := "packages/benchhand-contracts/src/benchhand_contracts/schemas"
# Every directory `just contracts` writes.
generated := schemas + " packages/benchhand-contracts/src/benchhand_contracts/models packages/benchhand-contracts/src/benchhand_contracts/examples packages/benchhand-contracts/src/benchhand_contracts/tools packages/benchhand-contracts/src/benchhand_contracts/internal_tools packages/benchhand-contracts/src/benchhand_contracts/cel ui/shared/contracts docs/contract/generated tools/celcheck/internal/contracts"
# contracts/package.json pins the TypeSpec compiler and emitter and the Sourcemeta JSON Schema CLI.
bin := "contracts/node_modules/.bin"

# Regenerate the published schemas from contracts/*.tsp, then the models, types, validators, fixtures and
# reference docs from those (ADR-0017), and the compile tool's Go types, formatted by the pinned Go's gofmt. A TypeSpec warning fails the compile.
contracts: contracts-toolchain contracts-d2 contracts-buf (_need "go")
    PYTHONPATH=tools/gen uv run python -m contracts_gen generate

# Fail on unformatted TypeSpec, a schema that fails meta-validation or lint, generated files that differ
# from a fresh run, a breaking change without a major bump, and a changed contract without the x-version
# bump and history sentence that it needs (`contracts_gen bump`, against the base branch).
contracts-check: contracts-validate contracts-d2 contracts-buf (_need "go")
    PYTHONPATH=tools/gen uv run python -m contracts_gen check
    PYTHONPATH=tools/gen uv run python -m contracts_gen breaking
    PYTHONPATH=tools/gen uv run python -m contracts_gen bump
    uv run pytest -q -p no:cacheprovider packages/benchhand-contracts/tests/test_schema_self_contained.py

# The contract errors that need no regeneration: unformatted TypeSpec, a TypeSpec warning, a schema that fails
# meta-validation or lint. The pre-commit hook runs this; drift (a full regeneration) is `contracts-drift`.
contracts-validate: contracts-toolchain contracts-format contracts-lint

# Fail with the install command when the TypeSpec toolchain isn't installed; a skipped check passes silently.
contracts-toolchain:
    #!/usr/bin/env bash
    set -euo pipefail
    for tool in tsp jsonschema; do
        if [ ! -x "{{bin}}/$tool" ]; then
            echo "contracts: {{bin}}/$tool is missing; run \`pnpm --dir contracts install --frozen-lockfile\`" >&2
            exit 1
        fi
    done

# Fail with the install command when D2 (pinned in mise.toml) isn't on PATH; the generators lay out diagrams with it.
contracts-d2:
    #!/usr/bin/env bash
    set -euo pipefail
    if ! command -v d2 > /dev/null; then
        echo "contracts: d2 is not on PATH; run \`mise install\` (mise.toml pins it)" >&2
        exit 1
    fi

# Fail with the install command when buf (pinned in mise.toml) isn't on PATH; it builds each rule scope's
# descriptor set.
contracts-buf:
    #!/usr/bin/env bash
    set -euo pipefail
    if ! command -v buf > /dev/null; then
        echo "contracts: buf is not on PATH; run \`mise install\` (mise.toml pins it)" >&2
        exit 1
    fi

contracts-format:
    cd contracts && ../{{bin}}/tsp format --check "**/*.tsp"

# Meta-validate the emitted bundle (an unpublished intermediate, in contracts/tsp-output/) and the published
# schemas, and lint the published schemas, which are what consumers and generators read. The bundle isn't
# linted: the normaliser rewrites its emitter idioms, and the $refs written in @extension values resolve only
# once it is split into files. Rules left out, and why:
# - description_trailing_period: descriptions are sentences, and the docs render them as prose.
# - enum_with_type, enum_to_const, oneof_to_anyof_disjoint_types, unnecessary_allof_wrapper,
#   unnecessary_allof_ref_wrapper_modern: each rewrite keeps what validates but changes the generated
#   models (datamodel-code-generator makes a class of a one-value enum and a subclass of an allOf $ref), or
#   what the breaking check compares; the emitter writes `type` beside every enum.
# - orphan_definitions: record/common and record/drawing are libraries; their $defs are published API that
#   other contracts refer to, and each has a validator of its own.
# - simple_properties_identifiers: property names such as requires-python are part of the published shape.
# required_properties_in_properties runs on its own: the findings it keeps are listed by location and by the
# property name required there, each with its reason, in tools/gen/contracts_gen/lint.py; any other fails.
contracts-lint:
    #!/usr/bin/env bash
    set -euo pipefail
    (cd contracts && ../{{bin}}/tsp compile . --warn-as-error --output-dir tsp-output > /dev/null)
    {{bin}}/jsonschema metaschema contracts/tsp-output {{schemas}}
    {{bin}}/jsonschema lint --resolve {{schemas}} \
        --exclude description_trailing_period --exclude enum_with_type --exclude enum_to_const \
        --exclude oneof_to_anyof_disjoint_types --exclude unnecessary_allof_wrapper \
        --exclude unnecessary_allof_ref_wrapper_modern --exclude orphan_definitions \
        --exclude required_properties_in_properties --exclude simple_properties_identifiers {{schemas}}
    # The lint exits 2 when it reports a finding; lint-allowed decides whether that one is kept.
    report=$({{bin}}/jsonschema lint --json --resolve {{schemas}} --only required_properties_in_properties {{schemas}} || [ $? -eq 2 ])
    PYTHONPATH=tools/gen uv run python -m contracts_gen lint-allowed <<< "$report"

# CI: regenerate in place and fail if any generated file changed, then run the version-bump gate. Locally
# `contracts-check` compares a fresh run in a scratch directory instead, so it passes before the regenerated
# files are committed.
contracts-drift: contracts
    #!/usr/bin/env bash
    set -euo pipefail
    changed=$(git status --porcelain -- {{generated}})
    if [ -n "$changed" ]; then
        echo "contracts: generated files are out of date; run \`just contracts\` and commit:" >&2
        echo "$changed" >&2
        exit 1
    fi
    echo "contracts: no drift"
    PYTHONPATH=tools/gen uv run python -m contracts_gen bump

# The pre-push hook's drift check: a fresh generation in a scratch directory against the tree. It writes nothing
# to the working tree, so it can't erase an uncommitted file, and refuses to run while a generated directory holds
# an uncommitted change. CI's `contracts-check` runs the same comparison.
contracts-drift-push: contracts-toolchain contracts-d2 contracts-buf (_need "go")
    #!/usr/bin/env bash
    set -euo pipefail
    # What is pushed is what is committed: an uncommitted correction mustn't stand in for a stale commit.
    dirty=$(git status --porcelain --untracked-files=all -- {{generated}})
    if [ -n "$dirty" ]; then
        echo "contracts: commit or stash these generated files, then push again:" >&2
        echo "$dirty" >&2
        exit 1
    fi
    PYTHONPATH=tools/gen uv run --locked python -m contracts_gen check

# Migration evidence (ADR-0017), on demand and not a CI gate: it compares the published schemas with the
# hand-written ones at the migration base 41598c2, which a later contract change will rightly differ from.
# It compares them decoded, then judges the instances the tests validate, the fixtures, the examples and
# mutations of each accepted one, in Python (the whole list of violations) and in Ajv (the first error),
# against the hand-written schemas, the published ones, and the published ones without the Timestamp
# pattern. Takes about half an hour; writes tools/equiv/results/.
contracts-equivalence:
    #!/usr/bin/env bash
    set -euo pipefail
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    EQUIV_LOG="$work/calls.jsonl" PYTHONPATH=tools/equiv uv run pytest -q -p record_plugin packages > /dev/null
    PYTHONPATH=tools/equiv uv run python tools/equiv/cases.py "$work"
    uv run python tools/equiv/decoded.py | tee tools/equiv/results/decoded.txt
    PYTHONPATH=tools/equiv uv run python tools/equiv/replay.py "$work" | tee tools/equiv/results/python.txt
    node tools/equiv/replay.mjs "$work" | tee tools/equiv/results/ajv.txt

# List prototype PRs merged and commits landed since release.toml's reference_commit.
reference-changes:
    #!/usr/bin/env bash
    set -euo pipefail
    repo=$(sed -n 's/^reference_repo = "\(.*\)"/\1/p' release.toml)
    ref=$(sed -n 's/^reference_commit = "\(.*\)"/\1/p' release.toml)
    since=$(gh api "repos/$repo/commits/$ref" --jq .commit.committer.date)
    echo "Since $ref ($since):"
    gh pr list -R "$repo" --state merged --search "merged:>$since" --json number,title,mergedAt --jq '.[] | "  merged #\(.number) \(.title)"'
    gh pr list -R "$repo" --state open --json number,title,updatedAt --jq '.[] | "  open   #\(.number) \(.title)"'

# Check docs/architecture/reference-map.yaml, and with `--write` regenerate docs/architecture/function-map.md from it.
# Offline and fast. Set BENCHHAND_REFERENCE_DIR to a read-only copy of the prototype at release.toml's
# reference_commit to also check that every prototype script, skill, agent and harness module has an entry and
# that no entry names a path that is gone. A copy with a .git or a .reference-commit stamp must hold that commit.
# With CI=true the copy is required; CI fetches it.
reference-map *args:
    PYTHONPATH=tools/map uv run python -m reference_map {{args}}

# The function-level inventory of the prototype: every public function, class and command line, joined to its
# reference-map entry. Writes docs/architecture/prototype-inventory.md and .json with `--write`; without it,
# checks that the committed files match. Writing needs BENCHHAND_REFERENCE_DIR (a read-only copy of the
# prototype at release.toml's reference_commit); without a copy the check covers the committed JSON against
# reference-map.yaml and the Markdown against the JSON. With CI=true the copy is required.
inventory *args:
    PYTHONPATH=tools/inventory:tools/map uv run python -m prototype_inventory {{args}}

# Check docs/migration/issue-register.yaml against tools/issues/issue-register.schema.json and the reference map, and
# with `--write` regenerate docs/migration/issue-register.md from it. Offline and fast. It refuses home-directory
# paths, and the private tokens listed one regular expression per line in tools/issues/private-patterns.txt (git
# ignores it) or in the file BENCHHAND_PRIVATE_PATTERNS names; CI has neither file.
issues *args:
    PYTHONPATH=tools/issues:tools/map uv run python -m issue_register check {{args}}

# Local only (CI has none of them): compare the register with the prototype's ledger (`--ledger` or
# BENCHHAND_PROTOTYPE_LEDGER) and the private files listed in tools/issues/tracked-sources.yaml, as globs under two
# roots: the test project's root folder (`--project` or BENCHHAND_TEST_PROJECT) and the prototype challenge's
# handover folder (`--challenge` or BENCHHAND_CHALLENGE_DIR); all three are required. It lists the files it tracks,
# then hashes each file, each tool issue, each numbered brief item and each heading section, and prints one line per
# new or changed one, with its file and section, for triage. Exits 1 when something needs triage.
# `--update-snapshot --acknowledge` records bead statuses, a date and the hashes (private names only as hashes) once
# the report is triaged; the new file must pass `just issues`, which needs every recorded tool issue and brief item
# cited, before it is written.
issues-sync *args:
    PYTHONPATH=tools/issues:tools/map uv run python -m issue_register sync {{args}}

# Check docs/architecture/capabilities.yaml against its JSON Schema and its cross references, and with `--write`
# regenerate docs/architecture/capabilities.md from it. Offline and fast. Its prototype commands are checked against
# the committed prototype-inventory.json, which `inventory` keeps current, so no copy of the prototype is needed.
capabilities *args:
    PYTHONPATH=tools/anchors:tools/catalogue:tools/inventory:tools/map uv run python -m capability_catalogue {{args}}

# Check the capability specs (docs/specs/*.md) against their front-matter schema, the catalogue and the issue
# register, and with `--write` regenerate docs/specs/phase-2.md from them. Offline and fast.
specs *args:
    PYTHONPATH=tools/anchors:tools/specs uv run python -m capability_specs {{args}}

# Regenerate tools/eval/inventory/sources.json: one source item for each user story, acceptance scenario, edge case, FR
# and SC of specs 001 to 016, each issue of the register, each bullet of the design plan's Verification section and each
# test module of the prototype's skills in reference/ (spec 017 FR-006 to FR-008), then report the binding drift against
# tools/eval/inventory/bindings/ (FR-009). With `--check` it regenerates in memory and fails on any difference from the
# committed file, a broken binding, an unbound item, an orphan binding or a changed digest. With `--propose` it prints
# the `cited` bindings that the tests' citations propose (research R14). Offline; reads only this checkout.
eval-inventory *args:
    PYTHONPATH=tools/eval uv run python -m release_eval inventory {{args}}

# Run the agent suite (spec 017 US4) on a round: `fnox exec -- just eval-agents .git/agent-scratch/eval/rcN/manifest.json`.
# Each task of tools/eval/agent/tasks/ runs three times in Claude Code and in Codex (`--hosts claude,pi` for Pi), each
# host with the relay in front of the candidate's `benchhand mcp` as its only tools and only its own credential. The runs,
# their ordered logs and raw output go to the round's agents/ folder, with results.jsonl and the finding drafts.
# `--host-check` starts each host headless and prints the tools it lists and whether a resumed reply reached it
# (research R12). `--benchhand` names the candidate's executable; default the one on PATH.
eval-agents *args:
    PYTHONPATH=tools/eval uv run python -m release_eval agents {{args}}

# Install the pi packages that .pi/settings.json lists into this checkout's .pi/npm, which git ignores and so a fresh
# worktree lacks. Without it the packages' agents (ui-ux-specialist, design-critic and so on) don't resolve there.
# `pi install -l` is idempotent: it leaves .pi/settings.json as it is when the package is listed already.
setup-worktree:
    jq -r '.packages[]' .pi/settings.json | xargs -n1 pi install -l

# Install the git hooks (.pre-commit-config.yaml) for pre-commit and pre-push. Run `mise install` first: the
# hooks call the tools pinned in mise.toml. Git keeps hooks per clone, so every worktree of it shares them.
hooks-install:
    prek install --install-hooks --hook-type pre-commit --hook-type pre-push

# Run every hook on every file, as CI does, except five: `reuse` has its own CI step (`just reuse`),
# `gitleaks` scans the staged changes, which a CI checkout has none of (`secrets-history` covers it there), and
# `contracts`, `contracts-drift` and `tests` are CI's `contracts-check` step and `tests` job.
hooks:
    SKIP=gitleaks,reuse,contracts prek run --all-files --stage pre-commit
    SKIP=tests,contracts-drift prek run --all-files --stage pre-push
