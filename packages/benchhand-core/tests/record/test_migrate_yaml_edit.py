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


def _set(text: str, key: str, value: object, path: tuple[str, ...] = A) -> str:
    document = yaml_edit.Document.parse(text)
    [target] = list(document.mappings_at(path))
    document.set_entry(target, key, value)  # type: ignore[arg-type]
    return document.result()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a: {x: 1}\n", 'a: {x: 1, k: {n: "v", b: true}}\n'),  # a new flow entry goes last
        ("a: {x: 1,}\n", 'a: {x: 1, k: {n: "v", b: true},}\n'),  # a trailing comma stays last
        ("a: {}\n", 'a: {k: {n: "v", b: true}}\n'),
        ("a:\n  x: 1 # note\nb: 2\n", 'a:\n  x: 1 # note\n  k:\n    n: "v"\n    b: true\nb: 2\n'),  # block
        ("a:\n  x: 1", 'a:\n  x: 1\n  k:\n    n: "v"\n    b: true\n'),  # no final line break
        ("a:\r\n  x: 1\r\n", 'a:\r\n  x: 1\r\n  k:\r\n    n: "v"\r\n    b: true\r\n'),  # CRLF
    ],
)
def test_a_new_entry_is_appended_in_the_style_of_its_mapping(text: str, expected: str) -> None:
    assert _set(text, "k", {"n": "v", "b": True}) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a: {k: 1, x: 2}\n", 'a: {k: {n: "v"}, x: 2}\n'),
        ("a:\n  k: 1 # note\n  x: 2\n", 'a:\n  k:\n    n: "v" # note\n  x: 2\n'),
        ("a:\n  k:\n    old: 1\n    # gone\n  x: 2\n", 'a:\n  k:\n    n: "v"\n    # gone\n  x: 2\n'),
        ('a:\n  "k": {old: 1}\n  x: 2\n', 'a:\n  "k": {n: "v"}\n  x: 2\n'),  # a quoted key, a flow value
    ],
)
def test_an_entry_the_mapping_has_is_replaced_whole_and_once(text: str, expected: str) -> None:
    assert _set(text, "k", {"n": "v"}) == expected


@pytest.mark.parametrize("text", ["a: &m {x: 1}\n", "a: &m\n  x: 1\n", "a: {k: &m 1}\n"])
def test_an_entry_in_a_shared_mapping_or_holding_an_anchor_is_refused(text: str) -> None:
    with pytest.raises(yaml_edit.LayoutError):
        _set(text, "k", {"n": "v"})


@pytest.mark.parametrize(
    ("text", "value", "expected"),
    [
        # a changed scalar is spliced alone; the comments around it stay, and an unchanged one keeps its bytes
        (
            "a:\n  k:  # after the key\n    # before n\n    n: 1  # on n\n    b: true\n",
            {"n": 2, "b": True},
            "a:\n  k:  # after the key\n    # before n\n    n: 2  # on n\n    b: true\n",
        ),
        # a plain string is rewritten quoted
        ("a:\n  k:\n    s: off\n", {"s": "off"}, 'a:\n  k:\n    s: "off"\n'),
        # a new entry goes last, a stale one goes, in flow style with a trailing comma, which stays last
        ("a: {k: {n: 1, old: 2,}}\n", {"n": 1, "new": 3}, "a: {k: {n: 1, new: 3,}}\n"),
        # a nested mapping and its parent both gain an entry at one place
        (
            "a:\n  k:\n    m:\n      x: 1\n",
            {"m": {"x": 1, "y": 2}, "z": 3},
            "a:\n  k:\n    m:\n      x: 1\n      y: 2\n    z: 3\n",
        ),
        # every entry stale: the new ones are added first, so the mapping never goes empty
        ("a:\n  k:\n    old: 1\n", {"n": 1}, "a:\n  k:\n    n: 1\n"),
        # a mapping emptied is written {} whole
        ("a:\n  k:\n    old: 1\n", {}, "a:\n  k: {}\n"),
    ],
)
def test_merge_entry_edits_only_what_changes(text: str, value: dict[str, object], expected: str) -> None:
    assert yaml_edit.merge_entry(text, A, "k", value) == expected


def test_merge_entry_makes_a_missing_mapping_at_the_root_only_when_asked() -> None:
    assert yaml_edit.merge_entry("b: 1\n", A, "k", "v", create=True) == 'b: 1\na:\n  k: "v"\n'
    with pytest.raises(yaml_edit.LayoutError):
        yaml_edit.merge_entry("b: 1\n", A, "k", "v")


def test_comments_are_found_outside_scalars_only() -> None:
    text = '# head\na: "x # not one"  # one\nb: c#d\nc: |\n  # not one either\nd: 1 #tail\n'
    assert yaml_edit.comments(text) == ["# head", "# one", "#tail"]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("a:\n  k:\n    s: >- # why\n      x\n    n: 1\n", {"s": "y", "n": 1}),  # changed
        ("a:\n  k:\n    s: |+\n      x\n    n: 1\n", {"n": 1}),  # removed
        ("a:\n  k:\n    m:\n      s: >2\n        x\n", {"m": 1}),  # inside a mapping a scalar replaces
        ("a:\n  k:\n    s: |\n      x\n", {"s": {"t": 1}}),  # replaced by a mapping
    ],
)
def test_merge_entry_refuses_to_change_a_block_scalar(text: str, value: dict[str, object]) -> None:
    with pytest.raises(yaml_edit.BlockScalarError):
        yaml_edit.merge_entry(text, A, "k", value)


def test_merge_entry_keeps_a_block_scalar_whose_value_stays() -> None:
    text = "a:\n  k:\n    s: >- # why\n      x\n    n: 1\n"
    assert yaml_edit.merge_entry(text, A, "k", {"s": "x", "n": 2}) == text.replace("n: 1", "n: 2")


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


def test_merge_entry_refuses_a_bare_carriage_return_before_any_splice() -> None:
    with pytest.raises(yaml_edit.LayoutError) as refused:
        yaml_edit.merge_entry("a:\r  k:\r    n: 1\r", A, "k", {"n": 2})
    assert refused.value.fix == yaml_edit.BARE_CR_FIX
