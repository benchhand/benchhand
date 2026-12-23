# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly across ``assembly.toml`` and ``assembly/*.toml`` (design-v8.4 §2, assembly files; bead
bhn-yxm1r.4, M1.4): a split assembly loads like the single file, and an id defined twice or a nesting cycle is
``save.invalid`` with a finding at each place. Ports the nesting and cycle cases of test_assembly_structure.py
that survive: an assembly cycle is unrepresentable."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_core.project import assembly
from benchhand_core.project import read as read_module
from benchhand_core.project.assembly import MAX_SPLIT_ENTRIES, load_assembly
from benchhand_core.project.load import Loaded
from benchhand_core.project.read import TOML_CAP_BYTES

ARM_SUB = '[subassembly.arm]\ntitle = "Arm"\nparent = "lamp"\n'
LAMP_SUB = '[subassembly.lamp]\ntitle = "Lamp"\n'
RING = '[occurrence.ring-elbow]\npn = "LMP-0011"\nparent = "arm"\nat = [160, -11.005, 40]\n'
BASE = '[occurrence.base]\npn = "LMP-0001"\nparent = "lamp"\n'
JOINT = (
    '[joint.elbow]\ntype = "revolute"\nparent = "lamp/base"\nchild = "arm/ring-elbow"\n'
    "axis = [0, 0, 1]\norigin = [0, 0, 0]\nnominal = 0\nrange = [-90, 90]\n"
)
KIT = '[kit.spare-ring]\npn = "LMP-0011"\nqty = 2\n'


def shape(loaded: Loaded[Any]) -> list[tuple[str, str, int | None, int | None, str | None]]:
    return [(each.code, each.path or "", each.line, each.column, each.subject) for each in loaded.findings]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "assembly").mkdir(parents=True)
    return root


def write(project: Path, name: str, *tables: str) -> None:
    (project / name).write_text("\n".join(tables), encoding="utf-8")


def test_a_split_assembly_loads_like_the_single_file(tmp_path: Path, project: Path) -> None:
    single = tmp_path / "single"
    single.mkdir()
    write(single, "assembly.toml", LAMP_SUB, ARM_SUB, BASE, RING, JOINT, KIT)
    write(project, "assembly.toml", LAMP_SUB, BASE, KIT)
    write(project, "assembly/arm.toml", ARM_SUB, RING)
    write(project, "assembly/elbow.toml", JOINT)

    whole = load_assembly(single)
    split = load_assembly(project)

    assert whole.findings == split.findings == ()
    assert whole.model is not None
    assert split.model == whole.model
    assert split.document == whole.document
    assert sorted(whole.model.occurrence or {}) == ["base", "ring-elbow"]


def test_the_split_files_are_read_in_name_order_whatever_the_folder_lists_first(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    write(project, "assembly/b.toml", '[occurrence.b]\npn = "LMP-0002"\nparent = "lamp"\n')
    write(project, "assembly/a.toml", '[occurrence.a]\npn = "LMP-0001"\nparent = "lamp"\n')

    loaded = load_assembly(project)

    assert loaded.document is not None
    assert list(loaded.document["occurrence"]) == ["a", "b"]


def test_an_assembly_that_is_only_split_files_loads(project: Path) -> None:
    write(project, "assembly/lamp.toml", LAMP_SUB, BASE)

    loaded = load_assembly(project)

    assert loaded.findings == ()
    assert loaded.model is not None and sorted(loaded.model.subassembly or {}) == ["lamp"]


def test_no_assembly_file_at_all_is_record_missing_for_assembly_toml(project: Path) -> None:
    assert shape(load_assembly(project)) == [("record.missing", "assembly.toml", None, None, None)]


def test_a_file_in_the_folder_that_is_not_a_plain_id_and_toml_is_not_an_assembly_file(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    write(project, "assembly/notes.md", "not toml {")
    write(project, "assembly/.hidden.toml", "not toml {")

    assert load_assembly(project).findings == ()


def test_an_id_defined_in_two_files_is_save_invalid_at_each_place(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB, BASE)
    write(project, "assembly/arm.toml", ARM_SUB, '[occurrence.base]\npn = "LMP-0002"\nparent = "arm"\n')

    loaded = load_assembly(project)

    assert (loaded.document, loaded.model) == (None, None)
    assert shape(loaded) == [
        ("save.invalid", "assembly.toml", 4, 13, "base"),
        ("save.invalid", "assembly/arm.toml", 5, 13, "base"),
    ]
    assert {each.message for each in loaded.findings} == {
        "occurrence base is defined in assembly.toml:4 and in assembly/arm.toml:5"
    }


def test_an_id_in_three_files_names_all_three_places(project: Path) -> None:
    for name in ("assembly.toml", "assembly/a.toml", "assembly/b.toml"):
        write(project, name, KIT)

    loaded = load_assembly(project)

    assert [(each.path, each.line) for each in loaded.findings] == [
        ("assembly.toml", 1),
        ("assembly/a.toml", 1),
        ("assembly/b.toml", 1),
    ]
    assert {each.message for each in loaded.findings} == {
        "kit line spare-ring is defined in assembly.toml:1 and in assembly/a.toml:1 and in assembly/b.toml:1"
    }


def test_the_same_id_in_different_tables_is_not_a_repeat(project: Path) -> None:
    write(
        project, "assembly.toml", '[subassembly.arm]\ntitle = "Arm"\n', '[occurrence.arm]\npn = "LMP-0011"\n'
    )

    assert load_assembly(project).findings == ()


def test_a_cycle_through_parent_is_save_invalid_at_each_parent_across_files(project: Path) -> None:
    write(project, "assembly.toml", '[subassembly.arm]\ntitle = "Arm"\nparent = "hand"\n')
    write(project, "assembly/hand.toml", '[subassembly.hand]\ntitle = "Hand"\nparent = "arm"\n')

    loaded = load_assembly(project)

    assert (loaded.document, loaded.model) == (None, None)
    assert shape(loaded) == [
        ("save.invalid", "assembly.toml", 3, 1, "arm"),
        ("save.invalid", "assembly/hand.toml", 3, 1, "hand"),
    ]
    assert {each.message for each in loaded.findings} == {
        "subassemblies arm, hand nest in a cycle, closed at assembly.toml:3, assembly/hand.toml:3"
    }


def test_a_subassembly_placed_below_itself_is_a_cycle(project: Path) -> None:
    write(
        project,
        "assembly.toml",
        '[subassembly.arm]\ntitle = "Arm"\n',
        '[occurrence.arm-in-arm]\nsub = "arm"\nparent = "arm"\n',
    )

    assert shape(load_assembly(project)) == [("save.invalid", "assembly.toml", 4, 13, "arm")]


def test_a_subassembly_placed_twice_in_different_parents_is_no_cycle(project: Path) -> None:
    write(
        project,
        "assembly.toml",
        LAMP_SUB,
        '[subassembly.arm]\ntitle = "Arm"\nparent = "lamp"\n',
        '[occurrence.arm-l]\nsub = "arm"\nparent = "lamp"\n',
        '[occurrence.arm-r]\nsub = "arm"\nparent = "lamp"\n',
    )

    assert load_assembly(project).findings == ()


def test_a_cycle_inside_a_longer_chain_names_only_the_nestings_on_the_cycle(project: Path) -> None:
    write(
        project,
        "assembly.toml",
        '[subassembly.top]\ntitle = "T"\n',
        '[subassembly.a]\ntitle = "A"\nparent = "top"\n',
        '[subassembly.b]\ntitle = "B"\nparent = "c"\n',
        '[subassembly.c]\ntitle = "C"\nparent = "b"\n',
        '[subassembly.d]\ntitle = "D"\nparent = "b"\n',
    )

    assert [(each.line, each.subject) for each in load_assembly(project).findings] == [(10, "b"), (14, "c")]


def test_a_chain_of_thousands_of_subassemblies_is_no_cycle_and_no_recursion_error(project: Path) -> None:
    tables = ['[subassembly.s0]\ntitle = "S"\n']
    tables += [f'[subassembly.s{n}]\ntitle = "S"\nparent = "s{n - 1}"\n' for n in range(1, 3000)]
    write(project, "assembly.toml", *tables)

    assert load_assembly(project).findings == ()


def test_a_reference_to_an_id_no_file_defines_is_not_this_loader_s_finding(project: Path) -> None:
    write(project, "assembly.toml", ARM_SUB)

    loaded = load_assembly(project)

    assert loaded.findings == ()
    assert loaded.model is not None


def test_a_file_that_breaks_the_contract_is_named_and_its_tables_stay_in_the_document(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    write(project, "assembly/arm.toml", '[occurrence.ring]\npn = "LMP-0011"\nsub = "arm"\n', KIT)

    loaded = load_assembly(project)

    assert loaded.model is None
    assert loaded.document is not None and sorted(loaded.document["occurrence"]) == ["ring"]
    assert [(each.code, each.path, each.pointer) for each in loaded.findings] == [
        ("record.schema", "assembly/arm.toml", "/occurrence/ring")
    ]


def test_a_toml_error_in_a_split_file_names_that_file_and_the_others_still_load(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    write(project, "assembly/arm.toml", '[subassembly.arm\ntitle = "Arm"\n')

    loaded = load_assembly(project)

    assert (loaded.document, loaded.model) == (None, None)
    assert shape(loaded) == [("save.invalid", "assembly/arm.toml", 1, 17, None)]


def test_an_assembly_folder_that_is_a_file_is_refused(project: Path, tmp_path: Path) -> None:
    (project / "assembly").rmdir()
    (project / "assembly").write_text("x", encoding="utf-8")
    write(project, "assembly.toml", LAMP_SUB)

    assert shape(load_assembly(project)) == [("record.path_refused", "assembly", None, None, None)]


def test_an_assembly_folder_linked_out_of_the_project_is_refused(project: Path, tmp_path: Path) -> None:
    (project / "assembly").rmdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "x.toml").write_text(LAMP_SUB, encoding="utf-8")
    (project / "assembly").symlink_to(outside, target_is_directory=True)
    write(project, "assembly.toml", LAMP_SUB)

    assert shape(load_assembly(project)) == [("record.path_refused", "assembly", None, None, None)]


def test_a_file_that_breaks_the_contract_keeps_an_unknown_table_in_the_document(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB, "[mystery]\nanswer = 42\n")
    parsed = {"subassembly": {"lamp": {"title": "Lamp"}}, "mystery": {"answer": 42}}

    loaded = load_assembly(project)

    assert loaded.model is None
    assert loaded.document == parsed
    assert [(each.code, each.path) for each in loaded.findings] == [("record.schema", "assembly.toml")]


def test_a_known_table_that_is_not_a_mapping_stays_in_the_document(project: Path) -> None:
    write(project, "assembly.toml", "occurrence = 3\n")

    loaded = load_assembly(project)

    assert loaded.model is None
    assert loaded.document == {"occurrence": 3}
    assert [(each.code, each.pointer) for each in loaded.findings] == [("record.schema", "/occurrence")]


def test_unknown_and_unkeyed_tables_of_split_files_stay_with_the_keyed_union(project: Path) -> None:
    write(project, "assembly.toml", "kit = 1\n", LAMP_SUB)
    write(project, "assembly/arm.toml", ARM_SUB, "[mystery]\nanswer = 42\n", "[other]\nx = 1\n")
    write(project, "assembly/b.toml", '[occurrence.base]\npn = "LMP-0001"\n')

    loaded = load_assembly(project)

    assert loaded.model is None
    assert loaded.document == {
        "subassembly": {"lamp": {"title": "Lamp"}, "arm": {"title": "Arm", "parent": "lamp"}},
        "occurrence": {"base": {"pn": "LMP-0001"}},
        "kit": 1,
        "mystery": {"answer": 42},
        "other": {"x": 1},
    }
    assert sorted({(each.code, each.path) for each in loaded.findings}) == [
        ("record.schema", "assembly.toml"),
        ("record.schema", "assembly/arm.toml"),
    ]


def test_an_unknown_table_defined_in_two_files_is_save_invalid_and_both_are_kept(project: Path) -> None:
    """One file with ``[mystery]`` twice is a TOML parse error, so two files holding it are the same refusal. The
    merged document keeps only the first, so ``documents`` holds what each file parsed to."""
    write(project, "assembly.toml", LAMP_SUB, "[mystery]\nanswer = 42\n")
    write(project, "assembly/b.toml", "[mystery]\nanswer = 0\n")

    loaded = load_assembly(project)

    assert (loaded.document, loaded.model) == (None, None)
    assert shape(loaded) == [
        ("record.schema", "assembly.toml", None, None, None),
        ("record.schema", "assembly/b.toml", None, None, None),
        ("save.invalid", "assembly.toml", 4, 2, "mystery"),
        ("save.invalid", "assembly/b.toml", 1, 2, "mystery"),
    ]
    assert {each.message for each in loaded.findings if each.code == "save.invalid"} == {
        "mystery is defined in assembly.toml:4 and in assembly/b.toml:1, "
        "and the files don't hold it as one table of entries"
    }
    assert loaded.documents == {
        "assembly.toml": {"subassembly": {"lamp": {"title": "Lamp"}}, "mystery": {"answer": 42}},
        "assembly/b.toml": {"mystery": {"answer": 0}},
    }


def test_a_scalar_and_a_table_under_the_same_key_are_save_invalid_and_both_are_kept(project: Path) -> None:
    """``occurrence = 3`` in one file and ``[occurrence.base]`` in another can't be one document: the merge used to
    drop the scalar without a word."""
    write(project, "assembly.toml", "occurrence = 3\n")
    write(project, "assembly/a.toml", LAMP_SUB, BASE)

    loaded = load_assembly(project)

    assert (loaded.document, loaded.model) == (None, None)
    assert [(each.code, each.path, each.line, each.subject) for each in loaded.findings] == [
        ("record.schema", "assembly.toml", 1, None),
        ("save.invalid", "assembly.toml", 1, "occurrence"),
        ("save.invalid", "assembly/a.toml", 4, "occurrence"),
    ]
    assert loaded.documents["assembly.toml"] == {"occurrence": 3}
    assert loaded.documents["assembly/a.toml"]["occurrence"] == {"base": {"pn": "LMP-0001", "parent": "lamp"}}


def test_an_empty_quoted_key_in_two_files_is_save_invalid_at_each_place_without_a_subject(
    project: Path,
) -> None:
    """``"" = 1`` is a legal TOML key, and a finding takes no empty subject, so the finding leaves it out."""
    write(project, "assembly.toml", '"" = 1\n')
    write(project, "assembly/a.toml", '"" = 2\n')

    loaded = load_assembly(project)

    assert (loaded.document, loaded.model) == (None, None)
    clashes = [each for each in loaded.findings if each.code == "save.invalid"]
    assert [(each.path, each.line, each.subject) for each in clashes] == [
        ("assembly.toml", 1, None),
        ("assembly/a.toml", 1, None),
    ]
    assert loaded.documents == {"assembly.toml": {"": 1}, "assembly/a.toml": {"": 2}}


def test_a_split_assembly_that_merges_gives_each_file_s_document_too(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    write(project, "assembly/arm.toml", ARM_SUB)

    loaded = load_assembly(project)

    assert loaded.findings == ()
    assert loaded.documents == {
        "assembly.toml": {"subassembly": {"lamp": {"title": "Lamp"}}},
        "assembly/arm.toml": {"subassembly": {"arm": {"title": "Arm", "parent": "lamp"}}},
    }


CAP = 200
"""The cap of one file, and the folder's budget, in the tests of the limits: the cases are the same at 4 MiB, and
take no time."""


@pytest.fixture
def small_cap(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(assembly, "TOML_CAP_BYTES", CAP)
    return CAP


def padded(table: str, size: int) -> str:
    """``table`` followed by one comment line up to ``size`` bytes, so the file is valid TOML of that size."""
    return table + "#" * (size - len(table))


def test_the_real_cap_is_four_mebibytes() -> None:
    """The limits below run on a small cap; this keeps the number the design gives."""
    assert TOML_CAP_BYTES == 4 * 1024 * 1024


def test_a_folder_of_more_entries_than_the_cap_is_record_too_large_naming_the_folder(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    for number in range(MAX_SPLIT_ENTRIES + 1):
        (project / "assembly" / f"s{number}.md").touch()

    loaded = load_assembly(project)

    assert shape(loaded) == [("record.too_large", "assembly", None, None, None)]
    assert (loaded.document, loaded.model) == (None, None)


def test_a_folder_of_exactly_the_cap_loads(project: Path) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    for number in range(MAX_SPLIT_ENTRIES):
        (project / "assembly" / f"s{number}.md").touch()

    assert load_assembly(project).findings == ()


def test_the_enumeration_yields_no_more_entries_than_the_cap_allows_and_one(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Counts the entries the scan yields, not the scans opened: a listing that ran the iterator dry would pass the
    second."""
    write(project, "assembly.toml", LAMP_SUB)
    for number in range(MAX_SPLIT_ENTRIES + 50):
        (project / "assembly" / f"s{number}.md").touch()
    real = assembly.os.scandir
    yielded: list[str] = []

    @contextmanager
    def counting(folder: Any) -> Iterator[Iterator[Any]]:
        with real(folder) as scan:
            yield (yielded.append(entry.name) or entry for entry in scan)

    # A module-level stand-in for `os`, not a patch of the process-wide `os.scandir`: other callers (a plugin, a
    # background thread) listing during the test must not count toward the cap.
    monkeypatch.setattr(assembly, "os", SimpleNamespace(scandir=counting))

    assert shape(load_assembly(project)) == [("record.too_large", "assembly", None, None, None)]
    assert len(yielded) == MAX_SPLIT_ENTRIES + 1


def test_split_files_past_the_total_cap_are_record_too_large_naming_the_folder(
    project: Path, small_cap: int
) -> None:
    """Each file is under the cap of one file, and together they pass it."""
    half = small_cap // 2 + 1
    write(project, "assembly.toml", padded(LAMP_SUB, half))
    write(project, "assembly/a.toml", padded(ARM_SUB, half))

    loaded = load_assembly(project)

    assert shape(loaded) == [("record.too_large", "assembly", None, None, None)]
    assert (loaded.document, loaded.model) == (None, None)
    assert list(loaded.documents) == ["assembly.toml"]


def test_split_files_of_exactly_the_total_cap_load(project: Path, small_cap: int) -> None:
    half = small_cap // 2
    write(project, "assembly.toml", padded(LAMP_SUB, half))
    write(project, "assembly/a.toml", padded(ARM_SUB, half))

    loaded = load_assembly(project)

    assert loaded.findings == ()
    assert loaded.model is not None


def test_files_that_are_not_utf_8_count_toward_the_total_cap(project: Path, small_cap: int) -> None:
    """The bytes are debited when they are read, so files that fail to decode can't each take a full cap."""
    write(project, "assembly.toml", LAMP_SUB)
    for name in ("a", "b", "c"):
        (project / "assembly" / f"{name}.toml").write_bytes(b"\xff" * (small_cap // 2))

    loaded = load_assembly(project)

    assert shape(loaded) == [("record.too_large", "assembly", None, None, None)]


def test_files_that_are_not_utf_8_and_within_the_cap_are_each_named(project: Path, small_cap: int) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    for name in ("a", "b"):
        (project / "assembly" / f"{name}.toml").write_bytes(b"\xff" * (small_cap // 4))

    assert shape(load_assembly(project)) == [
        ("save.invalid", "assembly/a.toml", 1, 1, None),
        ("save.invalid", "assembly/b.toml", 1, 1, None),
    ]


def test_a_file_refused_for_the_budget_is_not_read_a_second_time(
    project: Path, small_cap: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The size comes from the first refusal. An over-budget file was read again at the full cap before."""
    write(project, "assembly.toml", padded(LAMP_SUB, small_cap - 20))
    write(project, "assembly/a.toml", padded(ARM_SUB, small_cap // 2))
    write(project, "assembly/b.toml", padded(ARM_SUB, small_cap // 2))
    reads: list[str] = []
    real = read_module.read_regular

    def counting(path: Path, cap: int) -> bytes:
        reads.append(path.name)
        return real(path, cap)

    monkeypatch.setattr(read_module, "read_regular", counting)

    assert shape(load_assembly(project)) == [("record.too_large", "assembly", None, None, None)]
    assert reads == ["assembly.toml", "a.toml"]


def test_one_file_past_its_own_cap_still_names_that_file(project: Path, small_cap: int) -> None:
    write(project, "assembly.toml", LAMP_SUB)
    write(project, "assembly/a.toml", padded(ARM_SUB, small_cap + 1))

    assert shape(load_assembly(project)) == [("record.too_large", "assembly/a.toml", None, None, None)]
