# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The size bound of one record YAML file, `records.yaml_max_bytes` (owner decision 2026-12-14; bead bhn-kbhak): 1 MiB
by default, adjustable in benchhand.toml through the limits registry. A larger file is refused with `record.too_large`,
naming the file and the limit, before it is read whole."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_contracts.models.config.limits_schema import LimitSource
from benchhand_core.config import ConfigPaths, load_config, resolve_limits
from benchhand_core.config.limits import REGISTRY
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.rules import run_limits
from benchhand_core.storage import inside

PRODUCT = documents.PRODUCT
LIMIT = 1_048_576


def _product_of(root: Path, size: int) -> None:
    """Rewrite the product document of `root` as the same document padded by comment lines to exactly `size` bytes."""
    path = root / PRODUCT.path
    text = path.read_bytes()
    padding = size - len(text)
    assert padding >= 2, "the product document is smaller than every size this test asks for"
    path.write_bytes(text + b"#" + b"x" * (padding - 2) + b"\n")
    assert path.stat().st_size == size


def _resolved(tmp_path: Path, project: str | None, user: str | None = None) -> int:
    """The `records.yaml_max_bytes` in force for a project file holding `project`, by the production loader."""
    home = tmp_path / "home"
    user_file = home / ".config" / "benchhand" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
    paths = ConfigPaths(user_file=user_file, project_file=project_file, home=home)
    loaded = load_config(paths, limit_paths=REGISTRY.key_paths())
    return resolve_limits(loaded.layers).values["records.yaml_max_bytes"].value


def test_the_registry_entry_has_a_default_a_floor_and_a_ceiling() -> None:
    entry = next(entry for entry in REGISTRY.entries() if entry.name == "records.yaml_max_bytes")

    assert (entry.default, entry.minimum, entry.ceiling) == (1_048_576, 1024, 4_194_304)
    assert (entry.owner, entry.unit.value) == ("007", "bytes")


@pytest.mark.parametrize("size", [LIMIT - 1, LIMIT], ids=["under", "at"])
def test_a_record_yaml_file_under_or_at_the_limit_is_read(lamp_arm: Path, size: int) -> None:
    _product_of(lamp_arm, size)

    assert store.read_document(lamp_arm, PRODUCT).record_version == 3


def test_a_record_yaml_file_over_the_limit_is_refused_naming_the_file_and_the_limit(lamp_arm: Path) -> None:
    _product_of(lamp_arm, LIMIT + 1)

    with pytest.raises(RecordTooLargeError) as caught:
        store.read_document(lamp_arm, PRODUCT)

    refusal = caught.value
    assert (refusal.code, refusal.path) == ("record.too_large", "design/product.yaml")
    assert (refusal.limit.name, refusal.limit.value) == ("records.yaml_max_bytes", 1_048_576)
    assert [(f.code, f.path, f.subject) for f in refusal.findings()] == [
        ("record.too_large", "design/product.yaml", "records.yaml_max_bytes")
    ]
    assert refusal.message == (
        "design/product.yaml is past the limit of 1,048,576 bytes (records.yaml_max_bytes)"
    )


def test_the_file_is_never_read_whole_when_it_is_over_the_limit(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _product_of(lamp_arm, 3 * LIMIT)
    asked: list[int] = []
    real = os.read

    def spy(fd: int, count: int) -> bytes:
        asked.append(count)
        return real(fd, count)

    monkeypatch.setattr(inside.os, "read", spy)

    with pytest.raises(RecordTooLargeError):
        store.read_document(lamp_arm, PRODUCT)

    assert asked == [LIMIT + 1]


def test_a_save_never_writes_a_record_yaml_file_that_the_next_read_would_refuse(lamp_arm: Path) -> None:
    product = store.read_document(lamp_arm, PRODUCT)
    before = (lamp_arm / PRODUCT.path).read_bytes()
    over = (lamp_arm / PRODUCT.path).read_text(encoding="utf-8") + "#" + "x" * LIMIT + "\n"

    with pytest.raises(RecordTooLargeError) as caught:
        store._check_publishable(PRODUCT.path, over, PRODUCT)  # noqa: SLF001

    assert caught.value.limit.name == "records.yaml_max_bytes"
    assert product.record_version == 3
    assert (lamp_arm / PRODUCT.path).read_bytes() == before


def test_a_project_file_raises_the_limit_and_a_larger_file_is_read(lamp_arm: Path, tmp_path: Path) -> None:
    _product_of(lamp_arm, 2 * LIMIT)
    value = _resolved(tmp_path, "[records]\nyaml_max_bytes = 2097152\n")

    assert value == 2_097_152
    with run_limits.in_force(yaml_bytes=value):
        assert store.read_document(lamp_arm, PRODUCT).record_version == 3
    with pytest.raises(RecordTooLargeError) as caught:
        store.read_document(lamp_arm, PRODUCT)
    assert caught.value.limit.value == 1_048_576


def test_a_project_file_lowers_the_limit_and_a_smaller_file_is_refused(
    lamp_arm: Path, tmp_path: Path
) -> None:
    assert (lamp_arm / PRODUCT.path).stat().st_size == 6108, (
        "the lamp-arm product document, under the default"
    )
    value = _resolved(tmp_path, "[records]\nyaml_max_bytes = 4096\n")

    with run_limits.in_force(yaml_bytes=value), pytest.raises(RecordTooLargeError) as caught:
        store.read_document(lamp_arm, PRODUCT)

    assert (caught.value.limit.name, caught.value.limit.value) == ("records.yaml_max_bytes", 4096)
    assert store.read_document(lamp_arm, PRODUCT).record_version == 3


def test_a_project_value_past_the_ceiling_is_not_applied(tmp_path: Path) -> None:
    assert _resolved(tmp_path, "[records]\nyaml_max_bytes = 4194305\n") == 1_048_576


def test_a_project_value_is_reported_with_its_source(tmp_path: Path) -> None:
    paths = ConfigPaths(user_file=None, project_file=tmp_path / "benchhand.toml", home=None)
    paths.project_file.write_text("[records]\nyaml_max_bytes = 8192\n", encoding="utf-8")  # type: ignore[union-attr]
    loaded = load_config(paths, limit_paths=REGISTRY.key_paths())

    value = resolve_limits(loaded.layers).values["records.yaml_max_bytes"]

    assert (value.value, value.source) == (8192, LimitSource.project)
