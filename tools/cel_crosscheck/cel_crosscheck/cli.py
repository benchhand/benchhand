# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m cel_crosscheck --tool <benchhand-celcheck> <flow.yaml>...``: check every standalone expression of the
flows with both checkers of record. Exit 0 when every expression passes, 1 when one fails FR-036, 2 when the check
can't run."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from benchhand_core.cel import ScopeRefused

from .run import (
    CrossCheckError,
    ExpressionRefused,
    cases,
    cross_check,
    host_checker,
    scope_names,
    tool_checker,
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cel_crosscheck", description=__doc__)
    parser.add_argument("--tool", type=Path, required=True, help="the built compile tool (task cel-tool)")
    parser.add_argument(
        "flows", type=Path, nargs="+", help="each flow whose standalone expressions are checked"
    )
    arguments = parser.parse_args(argv)
    try:
        scopes = scope_names()
        outcomes = cross_check(
            [case for flow in arguments.flows for case in cases(flow)],
            tool_checker(arguments.tool, scopes),
            host_checker(scopes),
        )
    except ExpressionRefused as error:
        print(f"cel_crosscheck: {error}")
        return 1
    except (CrossCheckError, ScopeRefused) as error:
        print(f"cel_crosscheck: {error}", file=sys.stderr)
        return 2
    failed = [outcome for outcome in outcomes if outcome.problems]
    for outcome in failed:
        for problem in outcome.problems:
            print(f"{outcome.case.pointer} ({outcome.case.slot.value}): {problem}")
    print(f"{len(outcomes)} expressions, {len(failed)} failed")
    return 1 if failed else 0
