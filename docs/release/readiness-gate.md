# Release-readiness gate

`tools/release/release_gate/` checks that a tag may be cut, and prints one row of evidence per item. It reads `tools/release/release-gate.toml`, uses the standard library only, and runs from any directory.

```sh
just release-gate rc/v0.3.0-rc.1   # every item, before the tag is pushed
just release-gate-ci               # the command items, as CI runs them; the tag is optional
PYTHONPATH=tools/release uv run python -m release_gate gate --json --commands-only --tag v0.3.0
```

| Exit | Meaning |
| --- | --- |
| 0 | Every item passed. |
| 1 | At least one item failed. |
| 2 | An item could not run: a program such as `uv`, `bd` or `gh` is missing, the tracker output is empty or malformed, the repository's rulesets can't be read, or a command reports that this runner can't observe what it checks. This is never a pass. |

A failed item and an item that could not run together exit 1.

The gate checks stable tags as well as candidates, but no workflow publishes a stable release yet. A `vX.Y.Z` tag starts `release-candidate.yml`, whose `validate` job fails and creates no release, published or unpublished. Stable publication is tracked in the bead `bhn-bn3w.1` and ships before 0.3.0 final ([candidates](candidates.md#stable-releases)).

## Items

| Item | Mode | How it is checked |
| --- | --- | --- |
| Every pinned command is configured as trusted | Both | Each `[[command]]` in `release-gate.toml` equals its argv in `TRUSTED_COMMANDS` in `gate.py`, and no other command is listed. See [Pinned commands](#pinned-commands). |
| The tag's candidate is configured | Both | See [The tag of a run](#the-tag-of-a-run). |
| Each pinned command | Both | It runs from the repository root and passes on exit 0. A missing program makes it incomplete. So does exit 77 (`UNKNOWN_EXIT`) with a `release-gate unknown: <code>: <detail>` line whose code is one of `UNKNOWN_REASONS` in `gate.py`; exit 77 without one fails. |
| All rc.N beads closed but the cut bead | Full, on `rc/vX.Y.Z-rc.N` | No bead labelled `release:X.Y.Z` and `rc.N` is open, except the candidate's `cut` bead and the ids in `[beads] allowed_open`. |
| All `release:X.Y.Z` beads closed | Full, on `vX.Y.Z` | No bead labelled `release:X.Y.Z` is open, except the ids in `allowed_open`. |
| No open stub bead in the release | Full | On a stable tag, no open bead carries both `stub` and `release:X.Y.Z`. On a candidate the row lists them and passes. |
| The owner signed off an earlier candidate | Full | One row per candidate before this one, or per candidate before a stable tag. See [Recorded sign-offs](#recorded-sign-offs). |
| Release tags can't be moved or deleted (tag ruleset) | Full | See [The tag ruleset](#the-tag-ruleset). |

The tracker items run one query, `bd list --all --label release:X.Y.Z --json --limit 0`. `--all` lists every status, so a bead that the default filter of `bd list` hides still counts. The output must be a JSON array of objects that each carry a non-empty `id`, a `status` and a `labels` list of non-empty strings. Anything else makes the item incomplete: a label that isn't a string would never match `release:X.Y.Z`, and the open bead it belongs to would drop out unseen. The gate then keeps only the records that carry the label and whose status isn't `closed`.

### The tag ruleset

The release workflows check that the tag still points at the commit they validated just before they publish a release ([candidates](candidates.md#prerequisites)). That check and the publication are two API calls, and only a ruleset nobody can get around keeps the tag there in between. So publication needs one. `release-candidate.yml` runs this item (`python -m release_gate check-rulesets`) right before it publishes a candidate, and stops on any exit but 0. It runs in a step of its own with the job's `GITHUB_TOKEN`: reading a ruleset needs only the Metadata read permission, which every `GITHUB_TOKEN` has, and no secret. The gate reads the rulesets of the repository that `release.toml` names: `gh api repos/OWNER/NAME/rulesets?includes_parents=true&targets=tag`, then each tag ruleset in full (`/rulesets/{id}`), because the list leaves out the conditions and the bypass actors.

- It passes when at least one tag ruleset has the known-safe shape:
  - enforcement `active`;
  - an include list that holds both `refs/tags/rc/v*` and `refs/tags/v*`, or `~ALL`;
  - an empty exclude list, and an empty `bypass_actors` when the API returns it;
  - rules that include both `update` and `deletion`.

  The repository's ruleset `release-tags` (id 28763779) has this shape.
- Nothing else passes, however close it comes. These fail (exit 1), and the evidence names what each tag ruleset lacks: an exclusion of any kind, a bypass actor in any mode in a returned `bypass_actors`, a missing rule, or `evaluate` or `disabled` enforcement. So do an include such as `refs/tags/**` that covers the patterns without naming them, and two rulesets that hold one rule each.
- It is incomplete (exit 2) when `gh` is missing or fails, an answer isn't what the API returns, or a tag ruleset's detail lacks a field the check needs.
- CI does not verify bypass actors; the repository admin keeps the `release-tags` ruleset's bypass list empty (owner decision 2026-12-04). The API returns `bypass_actors` only to a token that can administer the ruleset, and `GITHUB_TOKEN` can't. A missing `bypass_actors` is therefore no error; the evidence of a pass then says the bypass actors were not checked, never that the list is empty.

## Command items in CI

`--commands-only` runs the first three rows and skips the tracker, the sign-offs and the tag ruleset, which need the bead database, the owner's evidence file and a maintainer's `gh` login. `.github/workflows/release-gate.yml` runs this mode in the job "Release gate (command items)":

- It runs on `ubuntu-latest` with `contents: read`, no secrets, no environment and no cache.
- `release-candidate.yml` calls it on every candidate tag and on a dispatch run, with the tag as its `tag` input. The job checks out the caller's commit, the tag push's `github.sha`, and takes no commit as an input. `build`, and so every later job, needs it.
- A pull request that changes the workflow, `tools/release/**`, `tests/test_release_*.py` or `tests/test_acceptance_*.py` also runs it, with no tag, so a change to the gate is tested before it merges.
- The `smoke` job of `release-candidate.yml` runs the same mode again with `BENCHHAND_RC_DIST` pointing at the built wheels, so each acceptance test installs the wheels that the release publishes.

## Pinned commands

Each command item runs one trusted argv, and passes only when it exits 0 and pytest's summary shows a test that passed: an exit of 0 where every test skipped, or with no summary, is incomplete with `pytest.none_passed`. The `run` array of its entry in `release-gate.toml` must equal the argv in `TRUSTED_COMMANDS`, word for word. The gate runs a command only when its argv matches, so an edit to the TOML file alone can't swap in another program, a looser selection or a no-op.

| Item id | Command | What it runs |
| --- | --- | --- |
| `acceptance-rc1` | `uv run --locked pytest -m rc1 -p no:cacheprovider` | `tests/test_acceptance_rc1.py`, from installed wheels: `benchhand version` prints the wheel's version. A copy of the reference lamp-arm record migrates to record version 3 and validates with no finding. A broken document gives `record.unreadable`. `benchhand record migrate` exits 1 with `feature.disabled` while its flag is off. |
| `acceptance-rc2` | `uv run --locked pytest -m rc2 -p no:cacheprovider` | `tests/test_acceptance_rc2.py`, from installed wheels, on a `design/` copy of the reference lamp-arm record: `validate()` gives no finding and still reports a broken document, `assess()` returns an assessment, a record transaction commits a document change that a re-read shows and one that raises writes nothing, and the project lock and the state database are created on first use. |
| `acceptance-rc3` | `uv run --locked pytest -m rc3 -p no:cacheprovider` | `tests/test_acceptance_rc3.py`, from installed wheels, on a copy of the reference lamp-arm `hw/` record: a synthetic tool's call through the middleware chain gives an envelope and a stamp that pass their contracts, and one audit line that passes `tool/audit`. A job service process starts a short job and a long one through a synthetic tool and is killed with SIGKILL. A new service then reports the long job `interrupted` with the call that started it and serves the short job's kept result. |
| `doctor-sandbox` | `uv run --locked pytest -m doctor_sandbox -p no:cacheprovider -n 0 -rA` | `tests/test_release_doctor_sandbox.py`, from installed wheels (spec 009, research R13): `benchhand doctor --json` runs with its real `uv` child in an `unshare` sandbox (user, network and mount namespaces) where every mount is read-only (HOME and the project among them) except the project's `.benchhand/logs` and a trace folder, with stdin `/dev/null`, and with no network. `strace -ff -y -yy -e trace=all` records every syscall of doctor and every child, and `tests/_doctor_trace.py` reads the trace against an allowlist: the run is clean only when every line parses and each call reads, touches only the process itself, creates the audit folder or opens the day's audit file `O_APPEND` by its real path and writes to it. Anything else fails with a named finding, whether or not the call succeeded: a call off the list, any socket call or data read from a socket, a child created with `CLONE_UNTRACED` or without a log of its own, a write to `/dev/null` that isn't the null character device, io_uring, a path change, a change through a descriptor, an undecoded path or descriptor, a relative path without a known base, or a trace that is missing, empty or unfinished. The test also fails on a refused call in doctor's output, on any change under HOME or the project but the day's audit file, on an earlier audit file that changed or went, on earlier audit bytes that aren't a prefix of the new ones, and on new audit lines that aren't the one `tool/audit` entry of `env.doctor` on a line of its own (after earlier bytes without a final LF, the new bytes must start with one). It first proves that the sandbox refuses a write to HOME, to the project and to a scratch folder and a connect to a local socket. A stand-in `uv` that hides a denied operation and still prints a valid version fails it, fresh and with audit entries already there. Where the runner can't observe the run it exits 77, which the gate reports incomplete: `doctor.sandbox.unavailable` without `unshare` or where user namespaces are denied, `doctor.sandbox.untraced` without a working `strace` 5.15 or later, and always on macOS. The gate runs it without an inherited `PYTEST_ADDOPTS` or `PYTEST_PLUGINS`, and `-n 0` keeps the run serial, since pytest-xdist workers could only skip. The gate reports an exit of 0 where no test passed incomplete with `pytest.none_passed`, and one whose `-rA` lines don't show the packaged-doctor case passed, fresh and seeded, incomplete with `pytest.required_not_passed`. The runner needs util-linux `unshare`, `strace` 5.15 or later, unprivileged user namespaces (on Ubuntu 24.04, `sysctl kernel.apparmor_restrict_unprivileged_userns=0`) and ptrace of its own children (`kernel.yama.ptrace_scope` at most 1). Not part of `-m wheel` or the default run. |

The full test suite isn't a command item: the candidate workflow runs all of `ci.yml` on the tagged commit instead.

The acceptance tests carry the `wheel` marker as well as their candidate's marker. The default `pytest` run skips them, and `just test-wheel` and the CI `wheels` job run them on every pull request. A change that breaks a candidate's acceptance therefore fails before any tag.

### Add a candidate's acceptance

1. Write the tests, marked `wheel` and `rcN`, in `tests/test_acceptance_rcN.py`. They install the workspace wheels into a fresh venv, and they use `BENCHHAND_RC_DIST` when it is set, as `tests/test_acceptance_rc1.py` does. They drive the candidate's components from outside the checkout.
2. Register the marker in `[tool.pytest.ini_options] markers` in `pyproject.toml`.
3. Add `"acceptance-rcN"` to `TRUSTED_COMMANDS` and a matching `[[command]]` to `release-gate.toml`, with the same argv and `rcN` as the marker.
4. Set the candidate's `[[candidate]]` entry: `n`, `summary` (its phase summary path), `acceptance` (`acceptance-rcN`) and `cut` (the bead id of "Cut X.Y.Z-rc.N"). `release-gate.toml` already lists rc.1 to rc.9 with their cut beads. From rc.4 on, `summary` and `acceptance` are `""`, which means not set yet. Every tag that covers such a candidate fails: its own tag, each later one and the stable tag. None can pass before the lead sets both.

The earlier candidates' items stay. Every candidate runs every acceptance item so far, so rc.4 still proves what rc.1 did.

## The tag of a run

`--tag` names the tag that the run is for. The forms come from `tags.py`, which the workflows' `validate` job also uses.

| Tag | The candidate item checks | Full mode |
| --- | --- | --- |
| `rc/vX.Y.Z-rc.N` | X.Y.Z is `[release] version`; candidates 1 to N are configured, each with its acceptance command configured and its phase summary in the tree | The rc.N beads, the stubs (listed), the sign-offs of rc.1 to rc.N-1, and the tag ruleset |
| `vX.Y.Z` | X.Y.Z is `[release] version`; every configured candidate, as above | Every release bead, no open stub, every candidate's sign-off, and the tag ruleset |
| None | Every configured candidate. A phase summary that isn't in the tree yet, and a `summary` or `acceptance` that isn't set yet, is listed, not failed: it is needed before that candidate's tag | Refused with exit 2: full mode needs a tag |
| Anything else | Incomplete | Incomplete |

## Recorded sign-offs

The owner gives these approvals, so the gate reads them from `tools/release/release-evidence.toml`. Git ignores the file. `--evidence PATH` in the script names another file. Record each sign-off as one table:

```toml
[[sign-off]]
candidate = "rc/v0.3.0-rc.1"
approver = "sjors"
date = 2026-12-10
evidence = ["https://github.com/benchhand/benchhand-next/pull/190#issuecomment-1"]
```

A record counts only when `evidence` holds at least one link and each link is `https://`, `approver` isn't empty, and `date` is a TOML date. The gate rejects a key it doesn't know, a file with anything but `[[sign-off]]` tables, and two records of one candidate. A missing or unreadable file fails every sign-off that is due.
