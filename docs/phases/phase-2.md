# Phase 2: hold cost of a save (M2.8)

Bead `bhn-v5uvu`, design-v8.7 section 14, M2.8 "Hold cost" and the lock-cost condition of section 21. Written against `origin/main` at `1c6925897`.

## What the instrument is

- **`BENCHHAND_HOLD_LOG`**, read in `project/git_locks.py` when a lock is taken. With it unset the save reads one environment variable and writes nothing. With it set to a file, each lock this process releases appends one JSON line `{"lock": "HEAD.lock", "link_ns": ..., "unlink_ns": ...}`, the two `time.monotonic_ns()` readings. The first is read just before the `link()`, the second just after the unlink, and the line is written after the unlink, so the log adds nothing to the hold and the hold is never understated.
- **`tests/test_hold_cost.py`** (`pytest -s -m hold_cost`, also marked `wheel`) builds and installs every workspace wheel in a clean venv, runs the installed `benchhand mcp` on a copy of `tests/fixtures/lamp-fdm` with the variable set, saves once, then 20 times, each after one change of LMP-0004's `knuckle_r` (9.0 to 9.1, and so on). It asserts that the log holds one `HEAD.lock` hold for the first save and one for each of the 20, each positive, and prints a `HOLD COST` line with the median and the maximum of the 20. It asserts no duration.
- **macOS** runs the same test as a step of `.github/workflows/macos.yml`, which the lead dispatches; the `HOLD COST` line is in that step's log.

## Numbers

Hold of `HEAD.lock`, from the `link()` to the unlink, of 20 saves, each after one parameter change.

| Host | Median | Maximum | Run |
|---|---|---|---|
| Linux x86-64 (w1, a shared development host, ext4 or xfs not recorded) | 244.2 ms | 264.6 ms | first run of `tests/test_hold_cost.py`, from wheels built at the branch head |
| Linux x86-64 (same host) | 253.5 ms | 300.7 ms | a second run, to show the spread between runs |
| macOS arm64 | not run | not run | dispatch the macos workflow and record its `HOLD COST` line here |

The Linux host ran other lanes at the same time, and the hold is dominated by the syncs a save does while it holds the lock (the sync of the git dir and of the files it writes), so the number depends on the disk. It is not a figure for another machine.

## Known gaps

- The macOS row is empty until the workflow is dispatched. Until it is filled, no doc or reply states a macOS hold duration.
