# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``env.setup`` through spec 011's real chain: each file its plan was decided from is named in the call's stamp
(spec 009; spec 011, FR-058; bead bhn-5cxao). The managed files setup compares byte for byte decide which of them it
restores, so the stamp names the bytes it compared. Setup reads no host file outside the project and the package
(``/etc/os-release`` went with the system-libraries step, #1201), so no host input is left unreported."""

from __future__ import annotations

import hashlib
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import Envelope
from benchhand_core.env.steps import MANAGED_FILES_STEP
from benchhand_core.middleware import CallContext, Surface
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

TOOL = "env.setup"
PRODUCT = "design/product.yaml"
GITIGNORE = ".benchhand/.gitignore"
GITATTRIBUTES = ".benchhand/.gitattributes"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project outside any repository with a valid product record and no managed files."""
    root = tmp_path / "home" / "lamp"
    (root / "design").mkdir(parents=True)
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    (root / PRODUCT).write_text(yaml.safe_dump(product, sort_keys=False))
    return root.resolve()


def setup_call(root: Path) -> Envelope:
    """``env.setup`` with no argument (the plan, nothing run) through the shipped registry, wiring and chain."""
    inputs = Inputs(root, home=root.parent)
    _registry, chain = build_chain(inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=())
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
    )
    return chain.call(TOOL, b"{}", context)


def stamped(result: Envelope) -> dict[str, str]:
    """The stamp's project inputs, path to sha256."""
    assert result.provenance is not None
    inputs = result.model_dump(mode="json", by_alias=True, exclude_none=True)["provenance"]["inputs"]
    return {item["path"]: item["sha256"] for item in inputs if "root" not in item}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_the_managed_file_bytes_that_decide_the_restore_are_in_the_stamp(project: Path) -> None:
    (project / ".benchhand").mkdir()
    edited = b"*\n"
    (project / GITIGNORE).write_bytes(edited)

    result = setup_call(project)

    payload: Any = result.payload
    assert [(item["id"], item["state"]) for item in payload["steps"]] == [(MANAGED_FILES_STEP, "planned")]
    assert stamped(result)[GITIGNORE] == sha256(edited)


def test_the_stamp_names_the_product_record_and_a_present_managed_file_by_its_own_bytes(
    project: Path,
) -> None:
    (project / ".benchhand").mkdir()
    (project / GITIGNORE).write_bytes(b"first\n")
    (project / GITATTRIBUTES).write_bytes(b"second\n")

    reads = stamped(setup_call(project))

    assert reads[GITIGNORE] == sha256(b"first\n")
    assert reads[GITATTRIBUTES] == sha256(b"second\n")
    assert reads[PRODUCT] == sha256((project / PRODUCT).read_bytes())


def test_a_managed_file_edited_between_two_calls_changes_the_stamp(project: Path) -> None:
    (project / ".benchhand").mkdir()
    (project / GITIGNORE).write_bytes(b"one\n")
    before = stamped(setup_call(project))[GITIGNORE]
    (project / GITIGNORE).write_bytes(b"two\n")

    after = stamped(setup_call(project))[GITIGNORE]

    assert (before, after) == (sha256(b"one\n"), sha256(b"two\n"))
