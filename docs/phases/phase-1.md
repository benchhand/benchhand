# Phase 1: open one project, release candidate 5

Status: awaiting the lead's Claude Code run and the owner's sign-off of rc.5. Written 2026-12-22 against `main` at `e51e5379c` (#921) plus the branch of bead `bhn-yxm1r.7` (M1.7), which adds `benchhand mcp`.

Verdict: M1 of design-v8.7 §14, "Open one project", is built when M1.7 merges. A v8 project folder opens through an installed MCP server. `benchhand mcp` lists the tools from the generated registry, and `project.open` binds the session and creates the project id. `flow.guide` names the next action, and `record.read` and `env.doctor` work on the v8 layout. `rc5` proves it from wheels installed into a clean venv, on a copy of `lamp-fdm`. The M1 gate's real record, `gate-test`, isn't in the tree yet (see [Known gaps](#known-gaps)).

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
  - The tool listing is `ToolRegistry.view(mcp)`, each tool's name, title and description from its descriptor, its schemas from the bundled schemas of the generated registry, and its hints from the descriptor's annotations. No descriptor or schema is written by hand (ADR-0017).
  - A call passes the chain the name as sent, the argument bytes as the client sent them and a context on surface `mcp` whose project root is the session's binding at that moment. The result is the chain's envelope as structured content and as one compact JSON text block, and a tool error exactly when its status is `error`.
  - `initialize` gives the bootstrap message of spec 008 FR-029 as the server instructions.
  - `record.read` reads any file of the v8 project folder by its project-relative path (`record/read.schema.json` 0.3.0). A path a link leads out of the folder, and a path into `.git/` or into `.benchhand/` other than `.benchhand/version/`, is `record.path_outside`.
  - `env.doctor`'s `fea.solver` check skips on a v8 project, which holds no FEA setting yet, instead of failing on a missing `design/product.yaml`.
  - The tool guide (C-29): the `record.read` note names the v8 files and says that the agent's own editor creates a new file, because `record.edit` changes only one that exists.
  - The macOS job, `.github/workflows/macos.yml`: the M1 suites and the `rc5` acceptance on `macos-latest`, nightly, on a release-candidate tag, on a dispatch, and on a pull request that changes the workflow. It is report-only and in no required list.

## The M1 gate's release candidate

| | |
|---|---|
| Candidate | rc.5, `rc/v0.3.0-rc.5`, cut bead `bhn-0lyy` |
| Summary | this file, `docs/phases/phase-1.md` |
| Acceptance command | `uv run --locked pytest -m rc5 -p no:cacheprovider` (`acceptance-rc5`), which runs `tests/test_acceptance_rc5.py` |
| Owner scenario | see [Owner scenario](#owner-scenario) |

`tools/release/release-gate.toml` holds the same four: rc.5's `summary` and `acceptance`, the `acceptance-rc5` command, and its trusted argv in `tools/release/release_gate/gate.py` (C-32).

`rc5` installs every workspace wheel into a fresh venv. A scripted stdio client starts that venv's `benchhand mcp` outside the checkout and speaks JSON-RPC lines to it:

1. `initialize` gives the bootstrap instructions, and `tools/list` lists exactly the M1 `mcp` view, 23 tools, with the installed contracts' bundled input schemas.
2. `project.open` on a copy of `lamp-fdm` is refused with `project.not_found` and the `init` call as its next action. `project.open` with `init` then binds the session, creates the repository and writes the project id to `benchhand.toml`.
3. `flow.guide` gives the stage `ground` and `env.doctor` as the next action. `record.read` returns `parts/LMP-0001/part.toml` as written, and `env.doctor` reports.
4. End of input ends the server with exit status 0, and nothing but replies reached stdout.

### Owner scenario

From the rc.5 wheels, the owner adds `benchhand mcp` to Claude Code and opens a copy of the M1 gate's record in it. The record is `gate-test` (O5 (a)). It runs on `gate-test` alone until the owner names `gate-mount`, which stays "not run" (O5). Until `gate-test` is in the tree, the scenario runs on a copy of `lamp-fdm`.

1. Install the candidate's wheels into a fresh venv, outside any checkout: `uv venv <venv>`, then `uv pip install --python <venv>/bin/python <dist>/*.whl`.
2. Copy the record: `cp -R <record> <copy>`.
3. Add the server: `claude mcp add benchhand -- <venv>/bin/benchhand mcp --project <copy>`.
4. In `<copy>`, start `claude` and ask: "Open this benchhand project and tell me the next action benchhand names."
5. Pass: the agent calls `flow.guide` and `project.open`, follows the `init` action after asking, and reports `env.doctor` as the next action at the stage `ground`.

## Claude Code transcript

> **Placeholder.** The lead fills this in. Run Claude Code with `benchhand mcp` on a copy of `lamp-fdm`, as the owner scenario says, and paste here the command, the Claude Code and benchhand versions, the prompt, the transcript and the exit status.

## What was left out and why

Each is a spec 014 bead, which M1 doesn't need for an agent to open one project:

- The client's roots and profiles (`bhn-5c5i7`). The working directory binds at start without waiting for roots, and `project.open` reports `read_only` false for every client.
- The binding snapshot (`bhn-8c6eo`). A `project.open` after start binds the session, but the configuration, limits and provider host stay the ones the server started with: none of the project's.
- The call budgets (`bhn-l4na2`). Calls run one at a time, and no waiting call is refused with `server.busy`.
- The shutdown grace and signals (`bhn-q4i2r`). End of input exits 0; SIGTERM, SIGINT and SIGHUP end the process with the default action.
- Resources and prompts (`bhn-726en`, `bhn-5xset`), and `--http` (`bhn-soroj`).

## Known gaps

- **`gate-test` isn't in the tree.** §14 says M1.5 writes it by hand from the owner's test project. #917 shipped `lamp-fdm` and `lamp-cnc-link` only, so `rc5` and the owner scenario run on `lamp-fdm` until it lands.
- **The `mcp` view still lists the tools of the old layout.** `evidence.*`, `recheck.*`, `record.validate`, `record.write_decision`, `version.*` and the profile tools read `design/`. On a v8 project they fail with their own findings. `flow.impact`, `jobs.*` and `selection.assess` are listed and answer `tool.not_built` (spec 014, FR-062). The v8 beads that rebuild each tool, and M5.7's deletions, change the list.
- **The macOS job runs the M1 suites.** M2.1 widens it to the default suite, when CI runs on macOS and Linux (§14).
- **Not verified here:** the macOS job on a hosted runner before this branch's own pull request run, and the rc.5 wheels from the release workflow. No rc.5 tag exists yet.

## How it was verified

Results of 2026-12-22 on the M1.7 branch, with `BENCHHAND_RC_DIST` unset, so the test built the wheels from the checkout:

- `uv run pytest -m rc5 --timeout=0 -p no:cacheprovider`: 1 passed, exit 0.
- `uv run pytest packages/benchhand/tests/api/test_server_stdio.py`: 8 passed. It drives `serve()` over two pipes through `build_edge(server=True)`, on copies of `lamp-fdm`. It covers the instructions, the tool list against the bundled registry and schemas, and the open of an unbound server and of one started in the folder. It also covers a refused second folder, an unknown tool, invalid arguments, end of input and the `--project` start error.
- `uv run pytest packages/benchhand-core/tests/record/test_record_read_tool.py`: 27 passed, on a v8 project folder.
- `task lint-workflows`: exit 0, with `macos.yml`.
- The suites under `packages/benchhand/tests` and `packages/benchhand-core/tests`, with the release-gate, behaviour-inventory, capability-spec and contract tests of `tests/`: 14,549 passed, 6 skipped, 2 xfailed, exit 0.
- The fuzz targets that list tools, `pytest -m fuzz` over f01, f05, f06, f07 and f08: exit 0.
- `task contracts-check`, `task typecheck-python` and `task hooks`: exit 0 each.
