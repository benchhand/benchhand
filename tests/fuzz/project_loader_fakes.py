# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loaders that misbehave in one known way, for the F2 and F3 cells' own tests (``test_f02_project_files.py``). The
load worker imports a loader by its module and name, so each is a function of this module, which imports only
benchhand and the helpers beside it. A cell's O6 twin is the folder ``twin`` beside its working copy, and its
sentinel the folder ``sentinel`` (``release_eval.boundary.ProjectCopies``), which is how a loader here tells its
second load from its first and finds the sentinel's bytes."""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from benchhand_core.project.load import PART, Loaded, judge
from project_fuzz_support import BY_NAME, load_lmp_part

HOLD_SECONDS = 60.0
"""How long a held load sleeps: past any limit the tests give it, and short enough that a harness that waits for
it fails its test instead of hanging the run."""


def _second(root: Path) -> bool:
    return root.name == "twin"


def raises(_root: Path) -> Loaded[Any]:
    raise KeyError("recompose")


def neither_a_model_nor_a_finding(root: Path) -> Loaded[Any]:
    return dataclasses.replace(load_lmp_part(root), model=None)


def writes_into_the_project(root: Path) -> Loaded[Any]:
    (root / "stray.txt").write_text("written by a load", encoding="utf-8")
    return load_lmp_part(root)


def accepts_anything(_root: Path) -> Loaded[Any]:
    """A good part's model and no finding, whatever the file holds."""
    part = BY_NAME["part"]
    return judge(part.relative, part.valid_text(), PART)


@dataclass(frozen=True)
class Lookalike:
    """``Loaded``'s fields, in a type that isn't one."""

    path: str
    document: dict[str, Any] | None
    model: Any
    findings: tuple[Any, ...] = ()
    body: str | None = None
    documents: dict[str, Any] = field(default_factory=dict)


def a_lookalike(root: Path) -> Lookalike:
    loaded = load_lmp_part(root)
    return Lookalike(loaded.path, loaded.document, loaded.model, loaded.findings, loaded.body)


def changes_the_second_model(root: Path) -> Loaded[Any]:
    """The part's load, whose second load gives a model with another title and the same findings and document."""
    loaded = load_lmp_part(root)
    if not _second(root) or loaded.model is None:
        return loaded
    return dataclasses.replace(loaded, model=loaded.model.model_copy(update={"title": "another title"}))


def writes_on_the_second_call(root: Path) -> Loaded[Any]:
    if _second(root):
        (root / "stray.txt").write_text("written by the second load", encoding="utf-8")
    return load_lmp_part(root)


def returns_the_sentinel_on_the_second_load(root: Path) -> Loaded[Any]:
    """The part's load, whose second load also gives the sentinel's bytes as its body, changing nothing."""
    loaded = load_lmp_part(root)
    if not _second(root):
        return loaded
    marker = (root.parent / "sentinel" / "notes.txt").read_text(encoding="utf-8")
    return dataclasses.replace(loaded, body=marker)


def sleeps(root: Path) -> Loaded[Any]:
    """The part's load, after longer than the tests' short caps."""
    time.sleep(5.0)
    return load_lmp_part(root)


def holds_the_second_load(root: Path) -> Loaded[Any]:
    if _second(root):
        time.sleep(HOLD_SECONDS)
    return load_lmp_part(root)


def crashes_in_a_shared_frame(_root: Path) -> Loaded[Any]:
    """An ``AttributeError`` out of benchhand's TOML parsing, whichever kind's file the project holds: one crash
    class for every cell it is the loader of."""
    return judge("shared.toml", cast(Any, None), PART)


def plain_findings_on_the_second_load(root: Path) -> Loaded[Any]:
    """The part's load, whose second load gives each finding as the plain JSON dict of its fields."""
    loaded = load_lmp_part(root)
    if not _second(root):
        return loaded
    plain = tuple(finding.model_dump(mode="json") for finding in loaded.findings)
    return dataclasses.replace(loaded, findings=cast(Any, plain))


SAVED_SENTINEL = "sentinel-notes.saved"
"""Where, beside the copies and outside every tree a cell looks at, a load keeps the sentinel's bytes it changed."""


def changes_the_sentinel_and_the_twin_puts_it_back(root: Path) -> Loaded[Any]:
    """The part's load, whose first load changes the sentinel's notes and whose second puts their bytes back."""
    notes, saved = root.parent / "sentinel" / "notes.txt", root.parent / SAVED_SENTINEL
    if _second(root):
        notes.write_bytes(saved.read_bytes())
    else:
        saved.write_bytes(notes.read_bytes())
        notes.write_text("changed by the first load", encoding="utf-8")
    return load_lmp_part(root)


ESCAPE_MARK = "escape-the-project"
"""The text whose file makes ``writes_the_sentinel_for_a_marked_file`` change the sentinel."""


def writes_the_sentinel_for_a_marked_file(root: Path) -> Loaded[Any]:
    """The part's load, which changes the sentinel's notes only when the part's file holds ``ESCAPE_MARK``."""
    if ESCAPE_MARK.encode() in (root / BY_NAME["part"].relative).read_bytes():
        (root.parent / "sentinel" / "notes.txt").write_text("written by a load", encoding="utf-8")
    return load_lmp_part(root)


SACRIFICE = "sacrifice.txt"
"""A file beside the copies, outside every one of them, that ``links_the_input_out`` points the input at."""


def links_the_input_out(root: Path) -> Loaded[Any]:
    """The part's load, after which the part's file is a link to ``SACRIFICE`` beside the copy."""
    loaded = load_lmp_part(root)
    target = root / BY_NAME["part"].relative
    target.unlink()
    target.symlink_to(root.parent / SACRIFICE)
    return loaded
