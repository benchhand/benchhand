# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The SDK's signature listing (spec 016, FR-049; research R15): the committed ``describe.json`` is what a
regeneration writes, and a public function added without regenerating it shows as a difference."""

from __future__ import annotations

import importlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path

import benchhand_sdk
import pytest
from benchhand_sdk import describe

REGENERATE = "run `uv run python -m benchhand_sdk.describe` and commit describe.json"


@pytest.fixture
def extra_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A folder on the SDK package's path, where a test writes a module that wasn't there when the listing was
    made. The module is forgotten afterwards."""
    folder = tmp_path / "extra"
    folder.mkdir()
    monkeypatch.setattr(benchhand_sdk, "__path__", [*benchhand_sdk.__path__, str(folder)])
    importlib.invalidate_caches()
    yield folder
    for name in [name for name in sys.modules if name.startswith("benchhand_sdk.threads_draft")]:
        del sys.modules[name]


def test_the_committed_listing_equals_a_regeneration() -> None:
    assert describe.LISTING.read_bytes() == describe.render(), REGENERATE


def test_the_committed_listing_lists_the_safe_edits_and_no_class() -> None:
    listed = json.loads(describe.LISTING.read_bytes())["functions"]
    assert [(entry["module"], entry["name"]) for entry in listed] == [
        ("benchhand_sdk.components", "bind"),
        ("benchhand_sdk.components", "check_points"),
        ("benchhand_sdk.components", "overlaps"),
        ("benchhand_sdk.components", "solids"),
        ("benchhand_sdk.fillets", "fillet_edge"),
        ("benchhand_sdk.fonts", "font_path"),
        ("benchhand_sdk.guards", "mm3"),
        ("benchhand_sdk.holes", "bore_walls"),
        ("benchhand_sdk.holes", "holes"),
        ("benchhand_sdk.report", "collected"),
        ("benchhand_sdk.report", "report"),
        ("benchhand_sdk.report", "reset"),
        ("benchhand_sdk.safe", "safe_cut"),
        ("benchhand_sdk.safe", "safe_fuse"),
        ("benchhand_sdk.safe", "safe_intersect"),
        ("benchhand_sdk.threads", "printed_thread"),
        ("benchhand_sdk.warnings", "carry_warnings"),
        ("benchhand_sdk.warnings", "clear"),
        ("benchhand_sdk.warnings", "collect_warnings"),
        ("benchhand_sdk.warnings", "collecting"),
        ("benchhand_sdk.warnings", "record"),
        ("benchhand_sdk.warnings", "recorded"),
    ]
    thread = next(entry for entry in listed if entry["name"] == "printed_thread")
    assert thread["kernels"] == ["build123d"]
    assert listed[-1] == {
        "kernels": ["cadquery", "build123d"],
        "module": "benchhand_sdk.warnings",
        "name": "recorded",
        "signature": "() -> tuple[str, ...]",
        "summary": "Every warning kept since the last :func:`clear`.",
    }


def test_a_public_function_added_without_regenerating_fails_the_drift_check(extra_module: Path) -> None:
    (extra_module / "threads_draft.py").write_text(
        "from __future__ import annotations\n"
        '__all__ = ["printed_thread", "ThreadError"]\n'
        '__kernels__ = ("build123d",)\n'
        "class ThreadError(ValueError):\n"
        '    """Not a function."""\n'
        "def printed_thread(diameter_mm: float, pitch_mm: float, *, profile: str) -> object:\n"
        '    """A printed thread.\n\n    More text.\n    """\n'
        "def _helper() -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    assert describe.render() != describe.LISTING.read_bytes()
    assert next(
        entry for entry in describe.listing()["functions"] if entry["module"] == "benchhand_sdk.threads_draft"
    ) == {
        "kernels": ["build123d"],
        "module": "benchhand_sdk.threads_draft",
        "name": "printed_thread",
        "signature": "(diameter_mm: float, pitch_mm: float, *, profile: str) -> object",
        "summary": "A printed thread.",
    }
    assert len(describe.listing()["functions"]) == 23


def test_a_public_module_without_all_stops_the_listing(extra_module: Path) -> None:
    (extra_module / "threads_draft.py").write_text(
        "def printed_thread() -> None:\n    pass\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match=r"benchhand_sdk\.threads_draft is public but has no __all__"):
        describe.render()


def test_main_writes_the_listing_to_the_path_it_is_given(tmp_path: Path) -> None:
    target = tmp_path / "describe.json"
    assert describe.main([str(target)]) == 0
    assert target.read_bytes() == describe.LISTING.read_bytes()
