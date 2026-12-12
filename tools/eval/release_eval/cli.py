# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m release_eval inventory [--check | --propose]``: write or check tools/eval/inventory/sources.json and
its bindings, or print the proposed ``cited`` bindings."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

from .bindings import BindingError, check_bindings
from .citations import proposals_yaml
from .sources import InventoryError, build_inventory, dump_inventory

REPO_ROOT = Path(__file__).resolve().parents[3]
INVENTORY_FILE = "tools/eval/inventory/sources.json"
SCHEMA_FILE = "tools/eval/case-inventory.schema.json"
REGENERATE = "run `just eval-inventory`"
SHOWN_DIFFERENCES = 10


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="release_eval", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("inventory", help=f"write {INVENTORY_FILE}")
    inventory.add_argument(
        "--check", action="store_true", help="fail when the committed file or a binding drifts"
    )
    inventory.add_argument("--propose", action="store_true", help="print the proposed cited bindings (R14)")
    arguments = parser.parse_args(argv)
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
    text = dump_inventory(data)
    target = root / INVENTORY_FILE
    if not check:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        report = check_bindings(root, data["items"], schema)
        return "\n".join(
            [f"eval-inventory: wrote {INVENTORY_FILE}, {data['summary']['total']} items", *report.lines()]
        )
    committed = target.read_text(encoding="utf-8") if target.is_file() else None
    if committed != text:
        raise InventoryError(f"{INVENTORY_FILE} is out of date{_differences(committed, data)}; {REGENERATE}")
    report = check_bindings(root, data["items"], schema)
    if report.drifted:
        raise BindingError("the bindings drift from the sources (FR-009)\n" + "\n".join(report.lines()))
    return "\n".join(
        [f"eval-inventory: {INVENTORY_FILE} is current, {data['summary']['total']} items", *report.lines()]
    )


def _differences(committed: str | None, fresh: dict) -> str:
    """The ids that differ, as ': id, id, ...'; empty when the file is missing or not an inventory."""
    try:
        old = {item["id"]: item for item in json.loads(committed or "")["items"]}
    except (ValueError, KeyError, TypeError):
        return ""
    new = {item["id"]: item for item in fresh["items"]}
    changed = sorted(id_ for id_ in old.keys() | new.keys() if old.get(id_) != new.get(id_))
    if not changed:
        return ""
    more = f" and {len(changed) - SHOWN_DIFFERENCES} more" if len(changed) > SHOWN_DIFFERENCES else ""
    return ": " + ", ".join(changed[:SHOWN_DIFFERENCES]) + more
