# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The size bound of one record YAML file, `record.yaml_max_bytes` (owner decision 2026-12-14; bead bhn-kbhak): 1 MiB
by default, adjustable in benchhand.toml through the limits registry. A larger file is refused with `record.too_large`,
naming the file and the limit, before it is read whole. A save and a record transaction refuse to write one, and a
recovery still restores one an interrupted transaction left under a raised limit."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_contracts.models.config.limits_schema import LimitSource
from benchhand_core.config import ConfigPaths, load_config, resolve_limits
from benchhand_core.config.limits import REGISTRY
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.formats import render_yaml
from benchhand_core.record.model import as_json
from benchhand_core.record.rules import run_limits
from benchhand_core.storage import inside

from .test_record_transaction import _CHILD, _line, changed_pair, kill, record_files, writer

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
    """The `record.yaml_max_bytes` in force for a project file holding `project`, by the production loader."""
    home = tmp_path / "home"
    user_file = home / ".config" / "benchhand" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
    paths = ConfigPaths(user_file=user_file, project_file=project_file, home=home)
    loaded = load_config(paths, limit_paths=REGISTRY.key_paths())
    return resolve_limits(loaded.layers).values["record.yaml_max_bytes"].value


def test_the_registry_entry_has_a_default_a_floor_and_a_ceiling() -> None:
    entry = next(entry for entry in REGISTRY.entries() if entry.name == "record.yaml_max_bytes")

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
    assert (refusal.limit.name, refusal.limit.value) == ("record.yaml_max_bytes", 1_048_576)
    assert [(f.code, f.path, f.subject) for f in refusal.findings()] == [
        ("record.too_large", "design/product.yaml", "record.yaml_max_bytes")
    ]
    assert refusal.message == (
        "design/product.yaml is past the limit of 1,048,576 bytes (record.yaml_max_bytes)"
    )


@pytest.mark.parametrize("size", [LIMIT + 1, 3 * LIMIT], ids=["one-byte-over", "3MiB"])
def test_a_file_over_the_limit_is_refused_by_its_size_before_any_byte_is_read(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    _product_of(lamp_arm, size)
    asked: list[int] = []
    real = os.read

    def spy(fd: int, count: int) -> bytes:
        asked.append(count)
        return real(fd, count)

    monkeypatch.setattr(inside.os, "read", spy)

    with pytest.raises(RecordTooLargeError):
        store.read_document(lamp_arm, PRODUCT)

    assert asked == []


def _over_the_limit(root: Path) -> str:
    """The product document of `root` padded by a comment to one byte past the default limit, under the 4 MiB
    cap."""
    text = (root / PRODUCT.path).read_text(encoding="utf-8")
    over = text + "#" + "x" * (LIMIT - len(text.encode("utf-8")) - 1) + "\n"
    assert len(over.encode("utf-8")) == LIMIT + 1
    return over


def test_a_public_save_of_a_document_past_the_limit_is_refused_and_leaves_the_file(lamp_arm: Path) -> None:
    product = store.read_document(lamp_arm, PRODUCT)
    before = (lamp_arm / PRODUCT.path).read_bytes()
    padded = product.model_copy(update={"general_tolerance": "t" * LIMIT})
    assert LIMIT < len(render_yaml(as_json(padded)).encode("utf-8")) < 4 * LIMIT

    with pytest.raises(RecordTooLargeError) as caught:
        store.save_document(lamp_arm, PRODUCT, padded)

    assert (caught.value.limit.name, caught.value.limit.value) == ("record.yaml_max_bytes", LIMIT)
    assert (lamp_arm / PRODUCT.path).read_bytes() == before


def test_a_public_save_of_text_past_the_limit_is_refused_and_leaves_the_file(lamp_arm: Path) -> None:
    before = (lamp_arm / PRODUCT.path).read_bytes()

    with pytest.raises(RecordTooLargeError) as caught:
        store.save_document_text(lamp_arm, PRODUCT, _over_the_limit(lamp_arm))

    assert (caught.value.limit.name, caught.value.limit.value) == ("record.yaml_max_bytes", LIMIT)
    assert (lamp_arm / PRODUCT.path).read_bytes() == before


def test_a_record_transaction_refuses_to_stage_yaml_past_the_limit_and_writes_nothing(lamp_arm: Path) -> None:
    before = (lamp_arm / PRODUCT.path).read_bytes()
    over = _over_the_limit(lamp_arm)

    with pytest.raises(RecordTooLargeError) as caught, store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(PRODUCT.path, over)

    assert (caught.value.code, caught.value.path) == ("record.too_large", PRODUCT.path)
    assert (caught.value.limit.name, caught.value.limit.value) == ("record.yaml_max_bytes", LIMIT)
    assert (lamp_arm / PRODUCT.path).read_bytes() == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


def test_a_record_transaction_stages_yaml_past_the_default_under_a_raised_limit(lamp_arm: Path) -> None:
    over = _over_the_limit(lamp_arm)

    with run_limits.in_force(yaml_bytes=2 * LIMIT), store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(PRODUCT.path, over)

    assert (lamp_arm / PRODUCT.path).read_text(encoding="utf-8") == over


_PAD = "@pad@"
_RAISED_CHILD = _CHILD.replace(
    "root, plan = Path(sys.argv[1]), json.loads(sys.argv[2])\n",
    "root, plan = Path(sys.argv[1]), json.loads(sys.argv[2])\n"
    f"plan['writes'] = {{p: t.replace({_PAD!r}, 'x' * plan['pad']) for p, t in plan['writes'].items()}}\n"
    "from benchhand_core.record.rules import run_limits\n"
    f"raised = run_limits.in_force(yaml_bytes={2 * LIMIT})\n"
    "raised.__enter__()\n",
    1,
)
"""The writer process of test_record_transaction, run with `record.yaml_max_bytes` raised to 2 MiB. A text's
`_PAD` stands for `plan["pad"]` bytes of padding, since a text past the limit is too long for an argument."""


def test_a_transaction_staged_under_a_raised_limit_is_restored_under_the_default(lamp_arm: Path) -> None:
    """A recovery reads a target within the fixed 4 MiB cap, not the bound in force, so a writer killed after it
    replaced product.yaml with a file past today's limit is still rolled back."""
    assert "run_limits.in_force" in _RAISED_CHILD and _PAD in _RAISED_CHILD
    before = record_files(lamp_arm)
    text = (lamp_arm / PRODUCT.path).read_text(encoding="utf-8")
    pad = LIMIT - len(text.encode("utf-8")) - 1
    writes = {**changed_pair(lamp_arm), PRODUCT.path: f"{text}#{_PAD}\n"}
    plan = {"kind": "writes", "writes": writes, "stop_after": PRODUCT.path, "pad": pad}
    with writer(lamp_arm, plan, _RAISED_CHILD) as process:
        assert _line(process) == "stopped\n"
        kill(process)
    assert (lamp_arm / PRODUCT.path).stat().st_size == LIMIT + 1

    recovered = store.recover(lamp_arm)

    assert [finding.code for finding in recovered] == ["record.transaction_recovered"]
    assert record_files(lamp_arm) == before


def test_a_project_file_raises_the_limit_and_a_larger_file_is_read(lamp_arm: Path, tmp_path: Path) -> None:
    _product_of(lamp_arm, 2 * LIMIT)
    value = _resolved(tmp_path, "[record]\nyaml_max_bytes = 2097152\n")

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
    value = _resolved(tmp_path, "[record]\nyaml_max_bytes = 4096\n")

    with run_limits.in_force(yaml_bytes=value), pytest.raises(RecordTooLargeError) as caught:
        store.read_document(lamp_arm, PRODUCT)

    assert (caught.value.limit.name, caught.value.limit.value) == ("record.yaml_max_bytes", 4096)
    assert store.read_document(lamp_arm, PRODUCT).record_version == 3


def test_a_project_value_past_the_ceiling_is_not_applied(tmp_path: Path) -> None:
    assert _resolved(tmp_path, "[record]\nyaml_max_bytes = 4194305\n") == 1_048_576


def test_a_project_value_is_reported_with_its_source(tmp_path: Path) -> None:
    paths = ConfigPaths(user_file=None, project_file=tmp_path / "benchhand.toml", home=None)
    paths.project_file.write_text("[record]\nyaml_max_bytes = 8192\n", encoding="utf-8")  # type: ignore[union-attr]
    loaded = load_config(paths, limit_paths=REGISTRY.key_paths())

    value = resolve_limits(loaded.layers).values["record.yaml_max_bytes"]

    assert (value.value, value.source) == (8192, LimitSource.project)
