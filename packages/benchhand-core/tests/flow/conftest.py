# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Test-only inputs of the flow loader: a syntax-only CEL stand-in, the prototype flow's files and verified
bundles (spec 001, research R6)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.definition import RuleListKind, RulesBundle, VerifiedRuleList
from repo_support import CHECKOUT

REPOSITORY = CHECKOUT

# The packaged scope of each slot the gate machinery's tests check on the real host (spec 002; deleted with it in M5.7e).
SCOPES = {
    ScopeSlot.gate_requirement: "flow.gate",
    ScopeSlot.edge_guard: "flow.edge",
    ScopeSlot.void_scope: "flow.void_scope",
    ScopeSlot.approval_scope_selector: "flow.reapproval_scope",
}
_ACTIVATION = "https://benchhand.dev/contracts/flow/activation.schema.json"
_BUNDLE = "https://benchhand.dev/contracts/cel/bundle.schema.json"
_SLOT_MODELS = {
    ScopeSlot.gate_requirement: "GateActivation",
    ScopeSlot.edge_guard: "EdgeActivation",
    ScopeSlot.void_scope: "VoidScopeActivation",
    ScopeSlot.stage_check: "StageCheckActivation",
    ScopeSlot.approval_scope_selector: "ReapprovalScopeActivation",
}
_ERROR = re.compile(r"ERROR: <input>:(\d+):(\d+): ")


def flow_source(folder: Path) -> bytes:
    """The bytes of flow.yaml in `folder`, as the caller's confined read (bead `bhn-sbmn`) gives them."""
    return (folder / "flow.yaml").read_bytes()


def shipped_rule_lists() -> dict[RuleListKind, VerifiedRuleList]:
    """The four rule lists of the gate machinery's flow.yaml, frozen at the prototype in ``tests/fixtures/flow/
    legacy-lists/`` with the bundles the compile tool made of them. They left the package data in M2.14 (design-v8.7
    section 5: ``fidelity`` is a TOML list now, and the other three retired), and the gate machinery that reads them
    goes in M5.7e. A list is judged by no host here: the bundle is read as a ``RulesBundle`` and bound to the list's
    bytes, as ``verified_bundles`` binds one to a copy of the prototype's."""
    folder = REPOSITORY / "tests" / "fixtures" / "flow" / "legacy-lists"
    verified = {}
    for kind in RuleListKind:
        stem = kind.value.replace("_", "-")
        source = (folder / f"{stem}.celpolicy").read_bytes()
        bundle = RulesBundle.model_validate_json((folder / f"{stem}.celbundle.json").read_bytes())
        verified[kind] = VerifiedRuleList(kind, source, bundle)
    return verified


@pytest.fixture(scope="session")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The compile tool, built once from tools/celcheck/ into a folder of the session. A missing `go` skips locally;
    in CI it fails, so the cases can't drop out unseen."""
    if shutil.which("go") is None:
        if os.environ.get("CI"):
            pytest.fail("go not installed: the project-list cases need the compile tool, and CI installs go")
        pytest.skip("go not installed: run `mise install` to build the compile tool")
    out = tmp_path_factory.mktemp("celcheck") / "benchhand-celcheck"
    subprocess.run(  # noqa: S603
        ["go", "build", "-trimpath", "-o", str(out), "."],  # noqa: S607
        cwd=REPOSITORY / "tools" / "celcheck",
        env={**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"},
        check=True,
    )
    return out
