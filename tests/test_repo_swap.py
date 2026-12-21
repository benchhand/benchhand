# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The repo swap follow-ups (bhn-d4lgl): the Go module path and the dated swap note."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_celcheck_module_path_names_the_swapped_repo() -> None:
    first = (ROOT / "tools/celcheck/go.mod").read_text(encoding="utf-8").splitlines()[0]
    assert first == "module github.com/benchhand/benchhand/tools/celcheck"


def test_the_design_plan_carries_the_dated_swap_note() -> None:
    plan = (ROOT / "docs/design-plan.md").read_text(encoding="utf-8")
    assert "> **Done, 2026-12-21.** The swap happened (PR #891)" in plan
