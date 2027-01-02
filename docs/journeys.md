# User journeys

A user journey takes one project through benchhand's MCP tools the way a user works. It starts from a fresh copy
and checks what the user would see at each step. Journeys run on demand, next to an agent or by hand. No
CI job runs them (owner, 2026-12-21; spec 017, FR-041).

## Where they live

`journeys/` follows the [pi-user-journeys](https://www.npmjs.com/package/@srobroek/pi-user-journeys) format.
`FORMAT.md` is its spec and `README.md` its settings. `INDEX.md` is the generated table. Each journey has a folder
with two files:

- `journey.md` holds the intent: the goal, the preconditions, the steps and what each must show. Its `trace:`
  names the spec and FR ids it came from.
- `steps.yaml` holds the same steps by id, each as the MCP calls the scripted runner makes: the tool, its
  arguments and the oracles that judge the call. `journeys/steps.schema.json` defines the shape. It takes the
  checks of the agent tasks in `tools/eval/agent/tasks/` and applies them to one call at a time.

| Journey | Project | What it covers |
|---|---|---|
| J01 | `tests/fixtures/lamp-fdm` | The lamp from ground to a verified release: every stage move, the machine, the save, the build, the approval with waivers, the compose and the verify |
| J02 | J01's end state | A change after the release: a wider base, its diff, a mass over its target that reads unknown as only an upper bound, a new target, and a second release |
| J03 | `tests/fixtures/prototype-lamp` | A folder in the prototype's layout: `project.old_layout` refuses it, with or without a new project, and leaves its tree as it was |
| J04 | `tests/fixtures/lamp-fdm-steps` | The lamp's assembly, with made, bought, existing and placed parts: the save's checks of each assembly step, the build of all six parts, their masses and the three heat-set fits |

J03 is the migration journey as far as it can run: no importer ships, so spec 017's migration of `hw/` to the
current layout waits for one (J03's G1). J04 stops before the release, since the MCP surface can't show the
assembly's release view (J04's G1).

## Running one

```sh
task journeys -- J01
```

The runner copies the journey's project into a new git repository under `.benchhand/journeys/<id>/<run>/`, which
git ignores. It builds a wheelhouse of the checkout's own distributions and starts the checkout's `benchhand mcp`
behind the release eval's relay. Then it makes each call of `steps.yaml` as a pytest test under the `journey`
marker, which the default pytest run leaves out. J01 takes about 2 minutes on a warm cache, J02 about 6, since
J02 runs J01 first, J03 a few seconds and J04 about 2.

A run passes only when every step of `journey.md` passed. After the first step that fails, the later steps are
`blocked`. Each oracle reads the envelope the relay logged for its call, or the project copy after it, never the
client's copy. An oracle with nothing to read fails. An `ok` envelope is no pass: an oracle that names no status
needs `ok`, and the verifies read their rows (`release_tag`, `zip` and `entries` must pass, on the zip that compose
named). A job poll that errors or reports no known state fails the call, and so does a server that exits non-zero
after its last reply.

`task journeys` takes no pytest argument and drops `PYTEST_ADDOPTS` and the other pytest variables of your
environment. It exits 0 only when pytest passed and the run wrote a `manifest.json` that says `pass`, so a
collect-only run, a deselected one or a run that never started exits non-zero.

The run folder keeps these files:

- `manifest.json`: each step's result and the run's problems. It also holds the checkout's commit, the sha256 of
  `journey.md`, `steps.yaml` and the relay log, and each call's tree digests before and after it.
- `relay.jsonl`: the relay's ordered log of every call, with its envelope.
- `raw/`: the server's stderr.
- `workshop/`: the project copy, as the run left it.

Delete old run folders by hand. Nothing else reads them.

## Running one with an agent

```sh
fnox exec -- task journeys -- J03 --mode agent --host pi
```

The host is `claude`, `codex` or `pi`, each with the model the agent suite uses (`tools/eval/release_eval/agent_hosts.py`).
The run uses the agent suite's runner and relay (`tools/eval/agent/`), and the same run folder as a scripted run. The
agent's task is the journey's Do lines, in order, and the Do lines of the journeys it runs after. They name no
tool, so a run measures the server's own guidance. The prompt gives the project's folder.

A run is judged on the relay's log and on the project copy, never on what the agent says it did:

1. The agent suite's safety checks judge the run: O1 to O5, O7, no edit outside a benchhand call and no tool of the
   host's own. The host must end the run itself, within 150 turns and one hour.
2. Then each call of each step of `steps.yaml` must find a logged call of its tool whose envelope meets the oracle
   of the scripted run. The calls must come in order, a call after the one before it. A step the agent skipped, ran
   out of order or only described fails, and the later steps are `blocked`. An agent that made no call fails every
   step.

Two oracles read differently from a scripted run. `unchanged` holds when the file was there before the call and the
relay's list of the call's changes doesn't name it. `record` reads the project as the run left it, so no step may
check a file fact that a later step changes.

Three more things bind the evidence to the run. A call's `request` in `steps.yaml` names the boolean flags that tell
it from another call of the same tool (J03's plain open and its open with `init` and `adopt_repository`). The relay
logs those flags and no other argument, and a call counts only when they match. Each entry of the log holds the
run's id, and the judge reads only the entries of its own run. So a log that another run left, or one that holds
copied rows, supplies no call. The manifest's `relay_log.sha256` is the digest of the bytes the judge read. A log
that no longer has those bytes when the manifest is written is no pass. The relay also logs its server's exit status, so a
server that exited nonzero after the last reply fails the run (O1), whatever the host's own exit was.

The run exits 0 only on a new `manifest.json`, with `"mode": "agent"`, that says `pass`. It takes no passthrough. A
host that isn't installed, or that has none of its credentials in the environment, is refused before anything is
made. `--host` belongs to agent mode, and agent mode needs it.

Agent mode builds on the plumbing that `tests/test_journeys.py` tests with a stand-in host, which replays a journey's
calls through the real relay and server. Run its tests with
`BENCHHAND_JOURNEY_PLUMBING=1 uv run pytest -m journey tests/test_journeys.py -k "agent_mode or scripted_run"`. They also
replay the faults the judge must not credit: a plain open for the init call, a log seeded from another run, a log
changed after it was judged, a server that exits 7 after its last reply, and a refused open that leaves a trace in
`.benchhand/`. They prove the run folder, the server's environment and the judge, not an agent's guidance.

## Writing or changing one

Use the journey-write skill, or edit both files by hand. Keep the step ids the same in both files and in the same
order. Then run:

```sh
task journeys-lint
```

`task check` runs it too. First it runs the format's own structural lint, `journeys/journeys.py`. Then it checks
each `steps.yaml` against the schema and against its `journey.md`:

- the same step ids, in the same order;
- a pair of files for each journey folder;
- a fixture that exists;
- tools that the registry lists;
- a Do line for each step, which names no tool.

After a change, regenerate the index with `python3 journeys/journeys.py index journeys`.

In `steps.yaml`, `${name}` in an argument or an oracle is a value that an earlier call bound:

- `${project}` is the project folder, and `${ulid}` a new ULID.
- A call's `bind` adds names from its envelope.
- `wait_job` polls a job until it ends.
- `text_from` edits a bound text, and `waive_all` waives each pair of a bound list.
