# Behaviour inventory

One row per test module in scope (constitution VIII), checked by `task inventory-check`. The table is a folder of TOML
files so that pull requests that add rows for different test subpackages change different files and don't conflict.

A row lives in the file its `path` names. The file is `<owner>-<subpackage>.toml`:

| Test module                                   | File                                   |
| --------------------------------------------- | -------------------------------------- |
| `packages/<pkg>/tests/<sub>/…/test_x.py`      | `<pkg>-<sub>.toml`                     |
| `packages/<pkg>/tests/test_x.py`              | `<pkg>-root.toml`                      |
| `providers/<name>/tests/<sub>/…/test_x.py`    | `providers-<name>-<sub>.toml`          |
| `providers/<name>/tests/test_x.py`            | `providers-<name>-root.toml`           |
| `tests/<sub>/…/test_x.py`                     | `tests-<sub>.toml`                     |
| `tests/test_x.py`                             | `tests-root.toml`                      |
| `tools/<tool>/tests/<sub>/…/test_x.py`        | `tools-<tool>-<sub>.toml`              |

So `packages/benchhand-core/tests/release/test_gate.py` goes in `benchhand-core-release.toml`, and
`packages/benchhand-core/tests/test_job_keys.py` in `benchhand-core-root.toml`. `[[deleted]]` entries live in
`deleted.toml`. Create the file when a subpackage has its first row.

`task inventory-check` refuses a row in another file (`row.wrong_file`, with the file to move it to), a row whose path
has no `tests/` folder (`row.no_file`) and a `[[deleted]]` entry outside `deleted.toml` (`deleted.wrong_file`). The
mapping is `row_file` in `tools/release/release_gate/inventory.py`.

The check walks `tests/` and the core storage, record and flow tests, and follows imports from `packages/` and
`providers/`. It leaves out a provider's `host_tests/`: those run only in the qualification and heavy jobs, on a host
with the provider's engine, and are not behaviour-inventory modules. `tools/eval/tests` (in `pyproject.toml`'s
`testpaths`) is outside the check's scope too; a row for one of its modules would go in `tools-eval-<sub>.toml`, and
the check names that file when the row is elsewhere.

The table must be this folder. A single file at its path makes `task inventory-check` exit 2 (incomplete), and the
check parses each file once, so the coverage and placement checks read the same rows.
