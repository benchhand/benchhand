# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m release_eval inventory [--check | --propose]``: write or check the files of tools/eval/inventory/sources/
and its bindings, or print the proposed ``cited`` bindings. ``python -m release_eval agents <manifest>``: run the agent
suite on a round's manifest; ``agents --host-check``: check each host before the cut (spec 017 R12, FR-026)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

from .agent_hosts import DEFAULT_HOSTS, PROFILES
from .agent_runner import AgentSetup, host_check, run_suite
from .agent_tasks import TaskError, load_tasks
from .bindings import BindingError, check_bindings
from .citations import proposals_yaml
from .sources import InventoryError, build_inventory, split_inventory

REPO_ROOT = Path(__file__).resolve().parents[3]
INVENTORY_DIR = "tools/eval/inventory/sources"
SCHEMA_FILE = "tools/eval/case-inventory.schema.json"
REGENERATE = "run `just eval-inventory`"
SHOWN_DIFFERENCES = 10


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_eval", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("inventory", help=f"write the files of {INVENTORY_DIR}")
    inventory.add_argument(
        "--check", action="store_true", help="fail when the committed file or a binding drifts"
    )
    inventory.add_argument("--propose", action="store_true", help="print the proposed cited bindings (R14)")
    _add_agents(commands)
    arguments = parser.parse_args(argv)
    if arguments.command == "agents":
        return run_agents(arguments)
    try:
        if arguments.propose:
            print(proposals_yaml(REPO_ROOT, build_inventory(REPO_ROOT)["items"]), end="")
            return 0
        print(run_inventory(REPO_ROOT, check=arguments.check))
    except InventoryError as error:
        print(f"eval-inventory: {error}", file=sys.stderr)
        return 1
    return 0


def run_inventory(root: Path, *, check: bool) -> str:
    """Regenerate the inventory in memory, then write it or compare it with the committed file."""
    data = build_inventory(root)
    schema = json.loads((root / SCHEMA_FILE).read_text(encoding="utf-8"))
    problems = [error.message for error in Draft202012Validator(schema).iter_errors(data)]
    if problems:
        raise InventoryError(f"the inventory breaks {SCHEMA_FILE}: {problems[0]}")
    files = split_inventory(data)
    target = root / INVENTORY_DIR
    total = data["summary"]["total"]
    if not check:
        target.mkdir(parents=True, exist_ok=True)
        for stale in target.glob("*.json"):
            if stale.name not in files:
                stale.unlink()
        for name, text in files.items():
            (target / name).write_text(text, encoding="utf-8")
        report = check_bindings(root, data["items"], schema)
        return "\n".join(
            [f"eval-inventory: wrote {len(files)} files to {INVENTORY_DIR}, {total} items", *report.lines()]
        )
    committed = _read_committed(target, files)
    if committed != files:
        raise InventoryError(f"{INVENTORY_DIR} is out of date{_differences(committed, data)}; {REGENERATE}")
    report = check_bindings(root, data["items"], schema)
    if report.drifted:
        raise BindingError("the bindings drift from the sources (FR-009)\n" + "\n".join(report.lines()))
    return "\n".join([f"eval-inventory: {INVENTORY_DIR} is current, {total} items", *report.lines()])


def _read_committed(target: Path, expected: dict[str, str]) -> dict[str, str]:
    """The text of each entry in the folder. Every entry name counts, not only ``*.json``, so a stray
    ``001.json.bak`` fails the check before any file is read. A file that cannot be read or decoded raises
    InventoryError with its path."""
    names = sorted(entry.name for entry in target.iterdir()) if target.is_dir() else []
    extra = [name for name in names if name not in expected]
    if extra:
        raise InventoryError(
            f"{INVENTORY_DIR} is out of date: unexpected {', '.join(extra)}; {REGENERATE}"
            " (it removes stale .json files only; delete any other file by hand)"
        )
    committed: dict[str, str] = {}
    for name in names:
        try:
            committed[name] = (target / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise InventoryError(f"cannot read {INVENTORY_DIR}/{name}: {error}") from error
    return committed


def _differences(committed: dict[str, str], fresh: dict) -> str:
    """The ids that differ, as ': id, id, ...'; empty when no file holds an inventory. A file that is missing,
    stale or not JSON is named by its file name."""
    if not committed:
        return ""
    old: dict[str, dict] = {}
    broken: list[str] = []
    for name, text in committed.items():
        try:
            old.update({item["id"]: item for item in json.loads(text)["items"]})
        except (ValueError, KeyError, TypeError):
            broken.append(name)
    new = {item["id"]: item for item in fresh["items"]}
    changed = sorted(id_ for id_ in old.keys() | new.keys() if old.get(id_) != new.get(id_))
    if not changed and not broken:
        return ""
    more = f" and {len(changed) - SHOWN_DIFFERENCES} more" if len(changed) > SHOWN_DIFFERENCES else ""
    return ": " + ", ".join([*broken, *changed[:SHOWN_DIFFERENCES]]) + more


def _add_agents(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    agents = commands.add_parser(
        "agents", help="run the agent suite on a round's manifest, or check the hosts"
    )
    agents.add_argument("manifest", nargs="?", type=Path, help="the round's manifest.json")
    agents.add_argument("--host-check", action="store_true", help="check each host headless, then exit")
    agents.add_argument("--hosts", default=",".join(DEFAULT_HOSTS), help="comma-separated: claude, codex, pi")
    agents.add_argument("--task", action="append", dest="tasks", help="run only this task id; repeatable")
    agents.add_argument("--runs", type=int, default=3, help="runs per task and host (FR-024: 3)")
    agents.add_argument("--benchhand", type=Path, help="the candidate's benchhand; default: the one on PATH")


def run_agents(arguments: argparse.Namespace) -> int:
    """The ``agents`` command: the host check, or the suite under ``<round>/agents/``. The manifest and the
    executable are resolved here, so a path relative to the caller's folder keeps working in each run's folder."""
    hosts = [name.strip() for name in arguments.hosts.split(",") if name.strip()]
    unknown = [name for name in hosts if name not in PROFILES]
    found = arguments.benchhand or (Path(found) if (found := shutil.which("benchhand")) else None)
    found = None if found is None else found.resolve()
    manifest = None if arguments.manifest is None else arguments.manifest.resolve()
    if unknown or found is None:
        problem = (
            f"unknown hosts {', '.join(unknown)}" if unknown else "no benchhand on PATH; pass --benchhand"
        )
        print(f"eval-agents: {problem}", file=sys.stderr)
        return 2
    profiles = [PROFILES[name] for name in hosts]
    if arguments.host_check:
        scratch = Path(tempfile.mkdtemp(prefix="benchhand-host-check-"))
        try:
            setup = AgentSetup(found, scratch, dict(os.environ))
            checks = [host_check(profile, scratch / profile.name, setup) for profile in profiles]
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        for check in checks:
            print(check.line())
        return 0 if all(check.benchhand_only and check.resume == "delivered" for check in checks) else 1
    if manifest is None:
        print("eval-agents: name the round's manifest.json, or pass --host-check", file=sys.stderr)
        return 2
    try:
        tasks = [task for task in load_tasks() if not arguments.tasks or task.id in arguments.tasks]
    except TaskError as error:
        print(f"eval-agents: {error}", file=sys.stderr)
        return 1
    setup = AgentSetup(found, manifest.parent, dict(os.environ))
    verdicts = run_suite(manifest, tasks, profiles, setup, arguments.runs)
    return 0 if all(verdict.status == "pass" for verdict in verdicts) else 1
