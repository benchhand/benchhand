# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Wall-time benchmarks of the storage layer: the seal of a staged build as the next version, and the hash of the
record tree. Both do filesystem work, so they run on the macro runners, not in simulation. The seal writes, so each
measured call gets a fresh project from the pedantic setup."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_core.storage.hashing import snapshot, tree_sha256
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, seal
from benchhand_core.storage.staging import BuildWriter
from pytest_codspeed import BenchmarkFixture

STL = b"solid arm\nendsolid arm\n"
REPORT = b'{"mass_g": 41}'
PART = b"pn: LMP-0001\nmake_buy: make\n"
DATASHEET = b"%PDF-1.4 a datasheet\n"
RESULT = b'{"check": "static", "status": "pass"}'


def product_bytes() -> bytes:
    """The contract's first valid product example."""
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    return yaml.safe_dump(product, sort_keys=False).encode()


def staged_project(parent: Path, name: str) -> ProjectLayout:
    """A project outside git with a record and one completed staged build of it: a text output, an STL from the
    object store and a check result."""
    project = parent / name
    (project / "design/parts/LMP-0001").mkdir(parents=True)
    (project / "design/product.yaml").write_bytes(product_bytes())
    (project / "design/parts/LMP-0001/part.yaml").write_bytes(PART)
    (project / "design/sources").mkdir()
    (project / "design/sources/datasheet.pdf").write_bytes(DATASHEET)
    layout = ProjectLayout(project.resolve())
    source = parent / f"{name}.stl"
    source.write_bytes(STL)
    sha256 = FilesystemObjectStore(layout).put(source)
    assert sha256 == hashlib.sha256(STL).hexdigest()
    writer = BuildWriter.start(layout, "job-1", None)
    writer.write_output("metrics/report.json", REPORT)
    writer.link_binary(sha256, "parts/LMP-0001.stl")
    writer.complete(
        snapshot(layout.root),
        {"LMP-0001": VersionPart.model_validate({"outputs": ["parts/LMP-0001.stl"]})},
        completed_at=datetime(2026, 11, 28, 9, 0, tzinfo=UTC),
        lock=None,
    )
    result = layout.staged_build("job-1") / "results/checks/LMP-0001/result.json"
    result.parent.mkdir(parents=True)
    result.write_bytes(RESULT)
    return layout


# walltime-justified: rename, fsync and directory writes of the seal, which are system calls
def test_seal_a_staged_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bench_arch: str, benchmark: BenchmarkFixture
) -> None:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)
    made = 0

    def setup() -> tuple[tuple[ProjectLayout], dict[str, Any]]:
        nonlocal made
        made += 1
        return (staged_project(tmp_path, f"project-{made}"),), {}

    outcome = benchmark.pedantic(seal, setup=setup, warmup_rounds=1, rounds=10)
    assert isinstance(outcome, SealOutcome), outcome


# walltime-justified: reads every file of the record tree to hash it, so file reads dominate
def test_hash_the_record_tree(lamp_arm: Path, bench_arch: str, benchmark: BenchmarkFixture) -> None:
    digest = benchmark(tree_sha256, lamp_arm)
    assert len(digest) == 64
