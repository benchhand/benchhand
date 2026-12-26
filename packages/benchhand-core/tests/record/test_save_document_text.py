# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""save_document_text: one document's text checked against its contract, then written inside the record root by
`write_atomic`, refusing a target that resolves outside it (FR-007, FR-080)."""

from __future__ import annotations

import dataclasses
import errno
import fcntl
import json
import os
import re
import signal
import stat
from collections.abc import Iterator
from importlib.resources import files
from pathlib import Path
from types import FrameType
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError, RecordSchemaError
from store_support import patch_store

OUTSIDE_TEXT = b"record_version: 3\nid: outside-the-root\n"
OUTSIDE_MTIME_NS = 1_000_000_000_000_000_000  # set on the outside folder, so any entry made in it shows
LOCK = ".benchhand/lock"  # a save holds the project lock (005 FR-081)


def product_example() -> dict[str, Any]:
    """The first valid product of the contract's published examples."""
    examples = files("benchhand_contracts") / "examples" / "record" / "product.examples.json"
    [case, *_] = json.loads(examples.read_text(encoding="utf-8"))["cases"]
    return case["valid"][0]


def flow_style_text() -> str:
    """A product.yaml whose mappings are flow style, with comments, and its keys in reverse contract order."""
    product = product_example()
    lines = ["# The record of a small product, written by hand.\n"]
    for key in reversed(list(product)):
        value = yaml.safe_dump(product[key], default_flow_style=True, width=1_000).strip()
        value = value.removesuffix("\n...").strip()
        lines.append(f"{key}: {value}  # {key} as asked\n")
    return "".join(lines)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / documents.DESIGN).mkdir(parents=True)
    return project


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "product.yaml").write_bytes(OUTSIDE_TEXT)
    os.utime(folder, ns=(OUTSIDE_MTIME_NS, OUTSIDE_MTIME_NS))
    return folder


def untouched(outside: Path) -> bool:
    """The outside folder holds only its file, as written, and no entry was made or removed in it."""
    status = outside.stat()
    return files_under(outside) == {"product.yaml": OUTSIDE_TEXT} and status.st_mtime_ns == OUTSIDE_MTIME_NS


def files_under(folder: Path) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def assert_refused(caught: pytest.ExceptionInfo[RecordError], tmp_path: Path) -> None:
    """One record.path_refused at the document's path, quoting no host path."""
    [finding] = caught.value.findings()
    assert (finding.code, finding.path) == ("record.path_refused", documents.PRODUCT.path)
    assert str(tmp_path) not in finding.message and str(tmp_path) not in str(caught.value)


def test_valid_flow_style_text_is_written_with_its_comments_and_key_order(root: Path) -> None:
    (root / documents.PRODUCT.path).write_text("record_version: 3\n", encoding="utf-8")
    text = flow_style_text()

    store.save_document_text(root, documents.PRODUCT, text)

    assert (root / documents.PRODUCT.path).read_bytes() == text.encode("utf-8")
    assert store.read_document(root, documents.PRODUCT).id == product_example()["id"]
    assert sorted(os.listdir(root / documents.DESIGN)) == ["product.yaml"]  # no temporary file is left


def test_a_missing_folder_is_created_inside_the_root(root: Path) -> None:
    spec = dataclasses.replace(documents.PRODUCT, path="design/nested/product.yaml")

    store.save_document_text(root, spec, flow_style_text())

    assert (root / "design" / "nested" / "product.yaml").read_text(encoding="utf-8") == flow_style_text()


def test_invalid_text_is_refused_with_a_located_finding_before_any_write(root: Path) -> None:
    target = root / documents.PRODUCT.path
    target.write_text(flow_style_text(), encoding="utf-8")
    before = files_under(root)
    text = flow_style_text().replace("units: mm", "units: furlongs")

    with pytest.raises(RecordSchemaError) as caught:
        store.save_document_text(root, documents.PRODUCT, text)

    [finding] = caught.value.findings()
    assert (finding.path, finding.pointer) == (documents.PRODUCT.path, "/units")
    assert finding.message.startswith("the value doesn't match the field's rule: \"furlongs\" (record/")
    assert files_under(root) == before


def test_a_target_linked_outside_the_root_is_refused(root: Path, outside: Path, tmp_path: Path) -> None:
    (root / documents.PRODUCT.path).symlink_to(outside / "product.yaml")

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    assert_refused(caught, tmp_path)
    assert untouched(outside)
    assert (root / documents.PRODUCT.path).is_symlink()


def test_a_target_under_a_linked_folder_is_refused(tmp_path: Path, outside: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / documents.DESIGN).symlink_to(outside, target_is_directory=True)

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    assert_refused(caught, tmp_path)
    assert untouched(outside)


@pytest.fixture
def alarm() -> Iterator[None]:
    """Fail a test that blocks for more than five seconds instead of hanging the run."""

    def blocked(_signum: int, _frame: FrameType | None) -> None:
        raise TimeoutError("the save blocked")

    previous = signal.signal(signal.SIGALRM, blocked)
    signal.alarm(5)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, previous)


@pytest.mark.usefixtures("alarm")
def test_a_target_that_is_a_fifo_is_refused_without_blocking(root: Path, tmp_path: Path) -> None:
    os.mkfifo(root / documents.PRODUCT.path)

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    assert_refused(caught, tmp_path)
    assert sorted(os.listdir(root / documents.DESIGN)) == ["product.yaml"]


def test_a_folder_where_the_file_should_be_is_refused(root: Path, tmp_path: Path) -> None:
    (root / documents.PRODUCT.path).mkdir()

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    assert_refused(caught, tmp_path)
    assert os.listdir(root / documents.PRODUCT.path) == []


@pytest.mark.parametrize(
    "path", ["../product.yaml", "/product.yaml", "design//product.yaml", "design/./product.yaml"]
)
def test_a_path_that_is_not_plain_and_relative_is_refused_before_any_write(
    root: Path, tmp_path: Path, path: str
) -> None:
    spec = dataclasses.replace(documents.PRODUCT, path=path)
    invalid = flow_style_text().replace("units: mm", "units: furlongs")

    with pytest.raises(ValueError, match="no empty, . or .. part") as caught:  # before the text is checked
        store.save_document_text(root, spec, invalid)

    assert str(tmp_path) not in str(caught.value)
    assert not (tmp_path / "product.yaml").exists() and files_under(root) == {}


SECRET = "s3cr3t-answer"


@pytest.mark.parametrize(
    "tail",
    [f"{SECRET}: 1\n{SECRET}: 2\n", f"? [{SECRET}]\n: 1\n", f"notes: [{SECRET}\n"],
    ids=["key-given-twice", "key-not-text", "not-yaml"],
)
def test_text_that_is_not_strict_yaml_is_refused_without_quoting_it(root: Path, tail: str) -> None:
    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text() + tail)

    [finding] = caught.value.findings()
    assert finding.path == documents.PRODUCT.path
    assert re.search(r"line \d+: .*, at column \d+$", finding.message)
    assert SECRET not in finding.message and SECRET not in str(caught.value)
    assert files_under(root) == {}


def test_a_project_folder_that_cannot_be_opened_names_no_host_path(tmp_path: Path) -> None:
    with pytest.raises(RecordError) as caught:
        store.save_document_text(tmp_path / "absent", documents.PRODUCT, flow_style_text())

    [finding] = caught.value.findings()
    assert finding.path == LOCK  # the first thing the save reaches in the project is its lock
    assert str(tmp_path) not in finding.message and str(tmp_path) not in str(caught.value)
    assert not (tmp_path / "absent").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_a_refused_write_names_the_errno_and_not_the_system_text(root: Path) -> None:
    design = root / documents.DESIGN
    design.chmod(0o500)
    try:
        with pytest.raises(RecordError) as caught:
            store.save_document_text(root, documents.PRODUCT, flow_style_text())
    finally:
        design.chmod(0o700)

    [finding] = caught.value.findings()
    assert (finding.code, finding.message) == (
        "record.error",
        "cannot be written: the system refused it (EACCES)",
    )
    assert os.strerror(errno.EACCES) not in str(caught.value)


def test_a_failure_with_no_errno_gives_a_fixed_message(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write = store.write_atomic

    def refused(path: Path, data: bytes) -> None:
        if path.name != "product.yaml":  # the journal and the generation
            write(path, data)
            return
        raise OSError(f"the disk at {root} said no")

    patch_store(monkeypatch, "write_atomic", refused)

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    [finding] = caught.value.findings()
    assert (finding.code, finding.message) == ("record.error", "cannot be written")
    assert "said no" not in str(caught.value)


def fail_folder_fsync(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Make the flush of the document's folder fail once with EIO, quoting a host path. The store's own writes
    under .benchhand/ flush as before."""
    sync = os.fsync
    design = root / documents.DESIGN
    failed: list[bool] = []

    def failing(fd: int) -> None:
        status = os.fstat(fd)
        if not failed and (status.st_dev, status.st_ino) == (design.stat().st_dev, design.stat().st_ino):
            failed.append(True)
            raise OSError(errno.EIO, "the disk at /Users/someone failed")
        sync(fd)

    monkeypatch.delattr(
        fcntl, "F_FULLFSYNC", raising=False
    )  # macOS: the storage primitives flush by os.fsync
    monkeypatch.setattr(os, "fsync", failing)


def test_a_folder_that_cannot_be_flushed_after_the_rename_is_reported_and_rolled_back(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fail_folder_fsync(monkeypatch, root)

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    assert caught.value.message == "cannot be written: the system refused it (EIO)"
    assert "/Users/someone" not in str(caught.value)
    assert sorted(os.listdir(root / documents.DESIGN)) == []  # the file it created is removed (FR-006)


# --- PR #242 review r1, P2: failures before the rename, ported --------------------------------------------------


def test_a_temporary_name_already_taken_is_refused_and_left_alone(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store.secrets, "token_hex", lambda _size: "0" * 16)
    taken = root / documents.DESIGN / f".product.yaml.{'0' * 16}.tmp"
    taken.write_bytes(b"another writer's bytes\n")

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    [finding] = caught.value.findings()
    assert finding.message == "cannot be written: the system refused it (EEXIST)"
    assert files_under(root) == {
        f"design/{taken.name}": b"another writer's bytes\n",
        LOCK: b"",
        store.TXN_GENERATION: b"1\n",  # the journal was written, then rolled back and retired
    }


def test_a_temporary_file_that_cannot_be_flushed_is_removed_and_the_old_target_is_kept(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = root / documents.PRODUCT.path
    target.write_bytes(b"record_version: 3\n")
    design = root / documents.DESIGN
    sync = os.fsync
    failed: list[bool] = []

    def failing(fd: int) -> None:
        status = os.fstat(fd)
        temporary = any(name.endswith(".tmp") for name in os.listdir(design))
        if not failed and stat.S_ISREG(status.st_mode) and temporary:
            failed.append(True)
            raise OSError(errno.EIO, "the disk at /Users/someone failed")
        sync(fd)

    monkeypatch.delattr(
        fcntl, "F_FULLFSYNC", raising=False
    )  # macOS: the storage primitives flush by os.fsync
    monkeypatch.setattr(os, "fsync", failing)

    with pytest.raises(RecordError) as caught:
        store.save_document_text(root, documents.PRODUCT, flow_style_text())

    assert failed and caught.value.message == "cannot be written: the system refused it (EIO)"
    assert "/Users/someone" not in str(caught.value)
    assert files_under(root) == {
        documents.PRODUCT.path: b"record_version: 3\n",
        LOCK: b"",
        store.TXN_GENERATION: b"1\n",
    }  # the temporary is removed
