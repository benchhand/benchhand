# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parameters ci.yml's neighbours pass to the shared security workflows of srobroek/ci-workflows."""

from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def call(name: str, job: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"][job]


def test_the_dependency_audit_fails_on_an_advisory_of_any_severity() -> None:
    # `just audit`, which the shared audit replaced, failed on every unwaived osv-scanner finding.
    assert call("security.yml", "supply-chain")["with"]["severity"] == "low"


def test_the_dependency_audit_still_reads_the_product_lockfiles() -> None:
    excluded = call("security.yml", "supply-chain")["with"]["exclude-paths"].split()

    for lockfile in ("uv.lock", "ui/pnpm-lock.yaml", "contracts/pnpm-lock.yaml"):
        # The shared workflow matches with fnmatch, where `*` crosses `/`.
        assert not any(fnmatch.fnmatch(lockfile, glob) for glob in excluded)
