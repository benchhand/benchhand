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
| J02 | J01's end state | A change after the release: a wider base, its diff, a failed mass target that blocks the release, a new target, and a second release |

## Running one

```sh
task journeys -- J01
```

The runner copies the journey's project into a new git repository under `.benchhand/journeys/<id>/<run>/`, which
git ignores. It builds a wheelhouse of the checkout's own distributions and starts the checkout's `benchhand mcp`
behind the release eval's relay. Then it makes each call of `steps.yaml` as a pytest test under the `journey`
marker, which the default pytest run leaves out. J01 takes about 2 minutes on a warm cache and J02 about 6, since
J02 runs J01 first.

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

The runner refuses `--mode agent`. A later slice of bhn-y884v builds an agent task from a journey's Do lines and
runs it through the same relay.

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
- tools that the registry lists.

After a change, regenerate the index with `python3 journeys/journeys.py index journeys`.

In `steps.yaml`, `${name}` in an argument or an oracle is a value that an earlier call bound:

- `${project}` is the project folder, and `${ulid}` a new ULID.
- A call's `bind` adds names from its envelope.
- `wait_job` polls a job until it ends.
- `text_from` edits a bound text, and `waive_all` waives each pair of a bound list.
- A step's `restart` starts a new session before its calls.
