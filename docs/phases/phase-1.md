# Phase 1: open one project, release candidate 5

Status: awaiting the lead's run of the M1 gate on `gate-test`, the lead's Claude Code run and the owner's sign-off of rc.5. Written 2026-12-22 against `main` at `e51e5379c` (#921) plus the branch of bead `bhn-yxm1r.7` (M1.7), which adds `benchhand mcp`.

Verdict: M1 of design-v8.7 §14, "Open one project", is built when M1.7 merges. A v8 project folder opens through an installed MCP server. `benchhand mcp` lists the tools from the generated registry, and `project.open` binds the session and creates the project id. `flow.guide` names the next action, and `record.read` and `env.doctor` work on the v8 layout. `rc5`, M1.7's smoke test, proves it from wheels installed into a clean venv, on a copy of `lamp-fdm`. The M1 gate itself runs on `gate-test`, the owner's test project, which is private: the lead runs it from installed wheels (see [The M1 gate](#the-m1-gate)). It stays incomplete until that run passes.

## What M1 built

Each item names its bead and pull request.

- **M1.1** (#904): ADR-0032, the git store and the v8 project format, and constitution 2.0.0 with the §17 amendment, as approved in O1.
- **M1.2** (#902): the behaviour inventory of constitution VIII, `docs/migration/behaviour-inventory.toml`, and the static check that derives its scope from the test paths and their imports.
- **M1.2b** (#919): the inventory rows the 2026-12-22 answers change (the assembly suites port to M4.8 and M4.9, the gate modules retire), and every v8.7 bead in `docs/migration/v8-beads.toml`.
- **M1.3** (#906): TypeSpec for the v8 project files, the FDM process shapes and the `benchhand.toml` tables, with generated models and a fixture for each TOML example of §§2, 6 and 7.
- **M1.4** (#909): the TOML loaders and writer: capped reads, `+++` front matter, a split assembly across `assembly/*.toml`, and named findings for every unreadable or unrepresentable file, with the f02 and f06 fuzz ports.
- **M1.5** (#917): the fixtures `lamp-fdm` and `lamp-cnc-link`, hand-written TOML from the public lamp, each with its `MAPPING.md` and a value-agreement test.
- **M1.6** (#921): project open and init: discovery, unborn `main`, the worktree id, `<W>/location` as a common ref, the store lock, and the refusals `git.unsupported_repo`, `project.moved`, `project.old_layout`, `project.pending_recovery` and `project.not_found`. Real `project.open` and `flow.guide` bodies.
- **M1.7** (this branch, `bhn-yxm1r.7`):
  - `benchhand mcp [--project DIR] [--limit NAME=VALUE]`, the launcher. It builds the edge as the server's, with a `ServerSession`, and serves the SDK's low-level server over the bounded stdio transport. A `--project` folder with no `benchhand.toml` is a start error, exit 2. Without `--project`, the working directory binds at start when it holds a `benchhand.toml`, and otherwise the session stays unbound until `project.open` binds it.
  - The server binds only a v8 project, so its registry holds only the tools that work on the v8 layout: each descriptor sets `v8_layout` (`tool/descriptor.schema.json` 0.4.0). They are `env.doctor`, `flow.guide`, `project.open`, `record.read`, `result.retrieve` and `sdk.describe`. Every other tool that isn't admin, one of the old layout or one that isn't built, is held like spec 014 FR-062's hidden placeholder: neither listed nor dispatched, and a call to it is `chain.dispatch.unknown_tool`. So a direct `record.write_decision` can't write `design/decisions/` into a v8 project, which the next open would refuse as `project.old_layout`. Admin tools stay refused with the command that runs them. The command line, which opens the old layout, keeps every tool.
  - The tool listing is `ToolRegistry.view(mcp)`, each tool's name, title and description from its descriptor, its schemas from the bundled schemas of the generated registry, and its hints from the descriptor's annotations. No descriptor or schema is written by hand (ADR-0017).
  - A call passes the chain the name as sent, the argument bytes as the client sent them and a context on surface `mcp` whose project root is the session's binding at that moment. The result is the chain's envelope as structured content and as one compact JSON text block, and a tool error exactly when its status is `error`.
  - `initialize` gives the bootstrap message of spec 008 FR-029 as the server instructions.
  - `record.read` reads any file of the v8 project folder by its project-relative path (`record/read.schema.json` 0.3.0). A path a link leads out of the folder, and a path into `.git/` or into `.benchhand/` other than `.benchhand/version/`, is `record.path_outside`. The read is M1.4's bounded one, `project.read.read_bytes`, under its 4 MiB cap and with its refusals. The text comes back as written, an empty file as the empty text, and isn't checked against its contract, so the agent can read a file it means to repair.
  - `project.not_found` tells a `benchhand.toml` with no `[project] id` ("benchhand.toml has no [project] id, so this folder isn't a project yet") from a folder with none ("this folder has no benchhand.toml, so it holds no project"). The lead's Claude Code run read the old single message as a missing file.
  - `env.doctor`'s `fea.solver` check skips on a v8 project, which holds no FEA setting yet, instead of failing on a missing `design/product.yaml`.
  - The tool guide (C-29): the `record.read` note names the v8 files and says that the agent's own editor creates a new file, because `record.edit` changes only one that exists.
  - The macOS job, `.github/workflows/macos.yml`: the M1 suites and the `rc5` acceptance on `macos-latest`, nightly, on a release-candidate tag, on a dispatch, and on a pull request that changes the workflow. It is report-only and in no required list.

## The M1 gate's release candidate

| | |
|---|---|
| Candidate | rc.5, `rc/v0.3.0-rc.5`, cut bead `bhn-0lyy` |
| Summary | this file, `docs/phases/phase-1.md` |
| Acceptance command | `uv run --locked pytest -m rc5 -p no:cacheprovider` (`acceptance-rc5`), which runs `tests/test_acceptance_rc5.py` |
| Owner scenario | `env BENCHHAND_GATE_TEST=<gate-test folder> uv run --locked pytest -m m1_gate -p no:cacheprovider` (`gate-m1`), which runs `tests/test_gate_m1.py`; see [The M1 gate](#the-m1-gate) |

`tools/release/release-gate.toml` holds all four: rc.5's `summary`, `acceptance` and `owner_scenario`, the `acceptance-rc5` command and the `gate-m1` scenario, each with its trusted argv in `tools/release/release_gate/gate.py` (C-32). Only the full gate, `task release-gate -- rc/v0.3.0-rc.5`, runs the scenario; CI's `--commands-only` run doesn't, because CI never has the record.

`rc5` installs every workspace wheel into a fresh venv. A scripted stdio client starts that venv's `benchhand mcp` outside the checkout and speaks JSON-RPC lines to it:

1. `initialize` gives the bootstrap instructions, and `tools/list` lists exactly the v8 `mcp` view, generated from the installed registry (each tool that isn't admin and sets `v8_layout`), with the installed contracts' bundled input schemas.
2. `project.open` on a copy of `lamp-fdm` is refused with `project.not_found` and the `init` call as its next action. `project.open` with `init` then binds the session, creates the repository and writes the project id to `benchhand.toml`.
3. `flow.guide` gives the stage `ground` and `env.doctor` as the next action. `record.read` returns `parts/LMP-0001/part.toml` as written, and `env.doctor` reports. `record.write_decision`, a tool of the old layout, is `chain.dispatch.unknown_tool`, and no `design/` appears.
4. End of input ends the server with exit status 0, and nothing but replies reached stdout.

## The M1 gate

The M1 gate runs from installed wheels on `gate-test` (design-v8.7 §14, "The M1 gate's records"; O5 (a)): a TOML copy of 3 to 5 parts of the owner's test project, the GEM harness anchor. It is private: its records and geometry are never committed, and the lead writes and keeps it outside this repository. `gate-mount`, the same project's mount, isn't named yet (O5), so the gate runs on `gate-test` alone and `gate-mount` stays "not run".

The lead runs the gate from the rc.5 wheels, naming the record's folder in `BENCHHAND_GATE_TEST`:

```
env BENCHHAND_GATE_TEST=<gate-test folder> BENCHHAND_RC_DIST=<rc.5 dist> uv run --locked pytest -m m1_gate -p no:cacheprovider
```

or, with every other item of the gate, `env BENCHHAND_GATE_TEST=<gate-test folder> task release-gate -- rc/v0.3.0-rc.5`. `tests/test_gate_m1.py` copies the record outside the checkout, without its `.git/` and `.benchhand/`, so the record itself is never written. A scripted stdio client starts the installed `benchhand mcp`, checks the v8 tool list, opens the copy (with `init` when `project.not_found` names it), takes the guide, reads `benchhand.toml` and every `parts/*/part.toml` as written, and runs `env.doctor`. Without `BENCHHAND_GATE_TEST` the test fails as "not run": it never skips or passes, so the gate gives no credit without the real record.

### Owner scenario in Claude Code

From the rc.5 wheels, the owner adds `benchhand mcp` to Claude Code and opens a copy of `gate-test` in it.

1. Install the candidate's wheels into a fresh venv, outside any checkout: `uv venv <venv>`, then `uv pip install --python <venv>/bin/python <dist>/*.whl`.
2. Copy the record: `cp -R <gate-test folder> <copy>`.
3. Add the server: `claude mcp add benchhand -- <venv>/bin/benchhand mcp --project <copy>`.
4. In `<copy>`, start `claude` and ask: "Open this benchhand project and tell me the next action benchhand names."
5. Pass: the agent calls `flow.guide` and `project.open`, follows the `init` action after asking when the copy has no project id yet, and reports the next action `flow.guide` names.

## Claude Code transcript

The lead ran it on 2026-12-22 at 18:55Z, with Claude Code 2.1.353 against benchhand from this PR's wheels at a69d820a, installed into a clean venv. The gate-test copy sat outside any checkout. Because gate-test is private, its part details are left out here.

- **The command:** `claude -p --mcp-config mcp.json --strict-mcp-config --allowedTools mcp__benchhand --output-format stream-json`. The `mcp.json` runs `<venv>/bin/benchhand mcp --project <copy of gate-test>`.
- **The prompt:** "Open this benchhand project and tell me the next action benchhand names. Use only the benchhand tools. If it asks to initialise the project, do it, then tell me the next action after that."
- **The session:** the server `benchhand` connected and offered 6 tools: flow.guide, project.open, env.doctor, record.read, result.retrieve and sdk.describe.
- **The calls:**
  1. `project.open` on the copy was `refused`, with `project.not_found`: "benchhand.toml has no [project] id, so this folder isn't a project yet". Its next action was `project.open` with `init: true`, which needs the user.
  2. `project.open` with `init: true` was `ok`.
  3. `flow.guide` was `ok`. Its next action: `env.doctor`, "check that the environment is ready before any build".
- **The answer:** Claude reported `env.doctor` as the next action, and said the stage is `ground`. Exit status 0.
- **What the run found, filed as bhn-sixqf for M2:**
  - the ground-stage guide names `record.add_requirement`, `record.write_decision`, `flow.transition` and `record.edit`, none of which a v8 session offers;
  - it still asks about a service class, which O28 dropped;
  - its needs-user step says to quote the reply in a field that project.open lacks.

An earlier run on a copy of `lamp-fdm` (at f93094e8) gave the same open, refusal and init flow. Its ambiguous `project.not_found` message, read as a missing file, is fixed here.

## What was left out and why

Each is a spec 014 bead, which M1 doesn't need for an agent to open one project:

- The client's roots and profiles (`bhn-5c5i7`). The working directory binds at start without waiting for roots, and `project.open` reports `read_only` false for every client.
- The binding snapshot (`bhn-8c6eo`). A `project.open` after start binds the session, but the configuration, limits and provider host stay the ones the server started with: none of the project's.
- The call budgets (`bhn-l4na2`). Calls run one at a time, and no waiting call is refused with `server.busy`.
- The shutdown grace and signals (`bhn-q4i2r`). End of input exits 0; SIGTERM, SIGINT and SIGHUP end the process with the default action.
- Resources and prompts (`bhn-726en`, `bhn-5xset`), and `--http` (`bhn-soroj`).

## Known gaps

- **The M1 gate hasn't run.** `gate-test` is private and never in the tree, so no run here gives gate credit. The gate is incomplete until the lead runs `gate-m1` from the installed rc.5 wheels on it and records the result.
- **The server lists six tools.** The tools of the old layout (`evidence.*`, `recheck.*`, `record.validate`, `record.write_decision`, `version.*` and the profile tools) and the unbuilt ones (`flow.impact`, `jobs.*`, `selection.assess`) are hidden from `benchhand mcp` until a v8 bead rebuilds each one and sets its `v8_layout`.
- **The macOS job runs the M1 suites.** M2.1 widens it to the default suite, when CI runs on macOS and Linux (§14).
- **Not verified here:** the macOS job on a hosted runner before this branch's own pull request run, and the rc.5 wheels from the release workflow. No rc.5 tag exists yet.

## How it was verified

Results of 2026-12-22 on the M1.7 branch, with `BENCHHAND_RC_DIST` unset, so the tests built the wheels from the checkout:

- `uv run --locked pytest -m rc5 -p no:cacheprovider`: 1 passed, exit 0. It now checks the v8 tool list generated from the installed registry, the `project.not_found` text of a `benchhand.toml` with no id, and that `record.write_decision` is an unknown tool that writes no `design/`.
- `uv run --locked pytest -m m1_gate -p no:cacheprovider` with `BENCHHAND_GATE_TEST` unset: 1 failed, "not run". With it naming a copy of `lamp-fdm`: 1 failed, "not run", because the gate requires 3 to 5 parts and refuses the lamp smoke fixture's LMP- parts. The run on `gate-test`, from installed wheels: 1 passed (the lead's run, 2026-12-22).
- `packages/benchhand/tests/api/test_server_stdio.py`: it drives `serve()` over two pipes through `build_edge(server=True)`. A direct `record.write_decision` on an opened copy of `lamp-fdm` is `chain.dispatch.unknown_tool`, the tree is unchanged but the call logs, no `design/` appears, and a second server reopens the project with the same id. On the reviewed head that call returned `ok`.
- `packages/benchhand-core/tests/record/test_record_read_tool.py`, `packages/benchhand-core/tests/project/test_open.py` and `tests/test_release_gate.py` pass, and their new cases fail on the reviewed head.
- The suites under `packages/benchhand/tests` and `packages/benchhand-core/tests`, with the release-gate, behaviour-inventory, tool-contract and descriptor tests of `tests/`: exit 0.
- The fuzz targets that list tools, `pytest -m fuzz` over f01, f05, f06 (both files), f07 and f08: exit 0.
- `tests/test_kernel_contracts.py`, `test_findings_catalogue.py` and `test_codes.py`: exit 0.
- `task contracts-check`, `task typecheck`, `task lint` and `task hooks`: exit 0 each.
