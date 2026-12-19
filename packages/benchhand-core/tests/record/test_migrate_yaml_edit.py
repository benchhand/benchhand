# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Targeted YAML edits keep every other byte, in each layout the prototype writes, and refuse shared nodes."""

from __future__ import annotations

import pytest
from benchhand_core.record.migrate import yaml_edit
from benchhand_core.record.migrate.renames import yaml_keys
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.migrate.rules import RULES

A = ("a",)
A_ITEMS = ("a", yaml_edit.ANY)


def _removed(text: str, path: tuple[str, ...], keys: tuple[str, ...] = ("gone",)) -> str:
    document = yaml_edit.Document.parse(text)
    [target] = list(document.mappings_at(path))
    document.remove_entries(target, keys)
    return document.result()


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        (A, "a: {x: 1, gone: 2}\n", "a: {x: 1}\n"),  # the last flow entry
        (A, "a: {gone: 2, x: 1}\n", "a: {x: 1}\n"),  # the first flow entry
        (A, "a: {gone: 2}\n", "a: {}\n"),  # the only flow entry
        (A, "a: {gone: 2,}\n", "a: {}\n"),  # the only flow entry, with a trailing comma
        (A, "a: {x: 1, gone: 2,}\n", "a: {x: 1}\n"),  # the last flow entry, with a trailing comma
        (A, "a: {keep: 1, # keep this note\n  gone: 2}\n", "a: {keep: 1 # keep this note\n  }\n"),
        (A, "a:\n  gone: 2 # note\n  x: 1\n", "a:\n  x: 1\n"),  # a block entry and its comment
        (A, "a:\n  x: 1\n  gone:\n    deep: 1\n\n# kept\nb: 2\n", "a:\n  x: 1\n\n# kept\nb: 2\n"),  # nested
        (A, "a:\n  gone: 2\nb: 3\n", "a:\n  {}\nb: 3\n"),  # the only block entry
        (A_ITEMS, "a:\n- gone: 2\n  x: 1\n", "a:\n- x: 1\n"),  # the first entry after a sequence dash
        (A, "a:\r\n  gone: 2\r\n  x: 1\r\n", "a:\r\n  x: 1\r\n"),  # CRLF
    ],
)
def test_removing_an_entry_keeps_every_other_byte(path: tuple[str, ...], text: str, expected: str) -> None:
    assert _removed(text, path) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a: {x: [user], c: [], i: []}\n", "a: {x: [user]}\n"),  # adjacent empty lists end the mapping
        ("a: {c: [], i: [], x: 1}\n", "a: {x: 1}\n"),  # adjacent removals before a kept entry
        ("a: {c: [], i: []}\n", "a: {}\n"),
        ("a:\n- c: []\n  i: []\n  x: 1\n", "a:\n- x: 1\n"),  # after a dash, followed by another removal
    ],
)
def test_removing_adjacent_entries_together(text: str, expected: str) -> None:
    path = A_ITEMS if text.startswith("a:\n-") else A
    assert _removed(text, path, ("c", "i")) == expected


@pytest.mark.parametrize(
    "text",
    [
        # an aliased heat_set list shared with a custom field: renaming one would rename both
        "interfaces:\n- limits:\n    heat_set: &hs\n    - {hole_d: 7.7}\n    custom: *hs\n",
        # the mapping itself is anchored
        "interfaces:\n- limits:\n    heat_set:\n    - &one {hole_d: 7.7}\n",
        # a merge key brings in entries the rename cannot see
        "base: &b {hole_d: 7.7}\ninterfaces:\n- limits:\n    heat_set:\n    - {<<: *b, hole_d: 7.8}\n",
    ],
)
def test_a_rename_of_a_shared_node_is_refused_with_its_pointer(text: str) -> None:
    rule = next(rule for rule in RULES if rule.id == "heat-set-keys")
    rewrite = rule.run("hw/interfaces.yaml", text)
    assert rewrite.text == text
    [refusal] = rewrite.findings
    assert (refusal.code, refusal.pointer) == (
        "migrate.unsupported_layout",
        "/interfaces/0/limits/heat_set/0/hole_d",
    )
    assert "anchor" in (refusal.action or "")


def test_an_unshared_anchor_elsewhere_does_not_refuse_a_rename() -> None:
    text = "other: &o {x: 1}\ninterfaces:\n- limits:\n    heat_set:\n    - {hole_d: 7.7}\n"
    rewrite = yaml_keys((("interfaces", "*", "limits", "heat_set", "*"),), {"hole_d": "hole_diameter_mm"})(
        "hw/interfaces.yaml", text
    )
    assert rewrite.text == text.replace("hole_d", "hole_diameter_mm")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Bhn-mol-592.12: a standalone comment on a kept key stays when the entry above it goes.
        (
            "a: {\n  gone: 1,\n  # about kept\n  kept: 2\n}\n",
            "a: {\n  # about kept\n  kept: 2\n}\n",
        ),
        (
            "a: {gone: 1,\n  # about kept\n  kept: 2}\n",
            "a: {\n  # about kept\n  kept: 2}\n",
        ),
        # An entry that shares its line with the next one takes only its own text and comma.
        ("a: {gone: 1, kept: 2}\n", "a: {kept: 2}\n"),
        # The comment on the removed entry's own line goes with it.
        ("a: {\n  gone: 1, # about gone\n  kept: 2\n}\n", "a: {\n  kept: 2\n}\n"),
    ],
)
def test_a_flow_removal_stops_at_its_own_comma_and_keeps_a_comment_on_a_kept_key(
    text: str, expected: str
) -> None:
    assert _removed(text, A) == expected


def test_a_flow_removal_of_two_entries_keeps_the_comments_between_and_after_them() -> None:
    text = "a: {\n  c: 1,\n  # about kept\n  kept: 2,\n  # about i\n  i: 3\n}\n"
    assert _removed(text, A, ("c", "i")) == "a: {\n  # about kept\n  kept: 2\n  # about i\n  \n}\n"


def test_removing_an_alias_valued_block_entry_leaves_the_anchor_and_its_neighbours() -> None:
    """Bhn-mol-592.12: the entry's end is the alias's own, not the end mark of the anchored node written above it,
    which a splice would have run backwards to."""
    text = "base: &b\n  x: 1\n  y: 2\na:\n  gone: *b\n  # about kept\n  kept: 3\n"
    assert _removed(text, A) == "base: &b\n  x: 1\n  y: 2\na:\n  # about kept\n  kept: 3\n"


def test_removing_an_alias_valued_block_entry_that_ends_the_mapping() -> None:
    text = "base: &b {x: 1}\na:\n  kept: 3\n  gone: *b\nz: 4\n"
    assert _removed(text, A) == "base: &b {x: 1}\na:\n  kept: 3\nz: 4\n"


def test_removing_an_alias_valued_flow_entry_at_the_end_of_a_mapping() -> None:
    text = "base: &b 1\na: {kept: 2, gone: *b}\n"
    assert _removed(text, A) == "base: &b 1\na: {kept: 2}\n"


def test_removing_the_only_alias_valued_entry_gives_an_empty_mapping() -> None:
    text = "base: &b [1, 2]\na:\n  gone: *b\nz: 4\n"
    assert _removed(text, A) == "base: &b [1, 2]\na:\n  {}\nz: 4\n"


def test_a_removed_entry_that_holds_an_anchor_is_still_refused() -> None:
    text = "a:\n  gone: &b 1\n  kept: *b\n"
    document = yaml_edit.Document.parse(text)
    [target] = list(document.mappings_at(A))
    with pytest.raises(yaml_edit.LayoutError):
        document.remove_entries(target, ("gone",))


def test_a_mapping_reached_through_an_alias_is_still_shared() -> None:
    text = "base: &b {gone: 1, kept: 2}\na: *b\n"
    document = yaml_edit.Document.parse(text)
    [target] = list(document.mappings_at(A))
    assert target.shared
    with pytest.raises(yaml_edit.LayoutError):
        document.remove_entries(target, ("gone",))


def test_a_splice_that_runs_backwards_is_refused() -> None:
    document = yaml_edit.Document.parse("a: 1\n")
    document.splices.append(yaml_edit.Splice(4, 2, ""))
    with pytest.raises(yaml_edit.LayoutError):
        document.result()


BARE_CR_PROFILE = (
    "record_version: 2\r\n"
    "flow:\r\n"
    "  profile: {human_approval: all, # old\r"
    "    storage_results_in_git: true,\r\n"
    "    fea: {enabled: false}, critique: full}\r\n"
)


def test_a_bare_carriage_return_refuses_the_edit_and_leaves_the_text_as_it_was() -> None:
    """Bhn-mol-592.12: YAML ends the comment at the bare \\r, so storage_results_in_git is a kept entry; a splice
    that looked for the comment's end at \\n would have removed it with human_approval."""
    rule = next(rule for rule in RULES if rule.id == "human-approval")
    rewrite = rule.run("hw/product.yaml", BARE_CR_PROFILE)
    assert rewrite.text.encode() == BARE_CR_PROFILE.encode()
    [refusal] = rewrite.findings
    assert (refusal.code, refusal.path) == ("migrate.unsupported_layout", "hw/product.yaml")
    assert "line 3" in refusal.message
    assert refusal.action == yaml_edit.BARE_CR_FIX


def test_a_bare_carriage_return_refuses_nothing_when_no_edit_is_needed() -> None:
    text = "record_version: 3\r  # a note\r"
    rule = next(rule for rule in RULES if rule.id == "record-version")
    assert rule.run("hw/product.yaml", text) == Rewrite(text)
