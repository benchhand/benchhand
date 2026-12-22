# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The safe edits on a real kernel (spec 016, FR-043, FR-044): the prototype's ``test_safe_edits.py`` and
``test_occ_derived.py`` cases, ported by name, and the small valid intersection of IR-125.

They need OCP, so they run in a kernel environment: ``task kernel-test -- cadquery|build123d
packages/benchhand-sdk/tests/test_safe.py``. The workspace environment, which holds no kernel, skips this module;
``test_imports.py`` runs there. A Boolean fault is injected by replacing ``benchhand_sdk._occ.boolean``, which the
edits look up at call time, so a bound or a result check is reached without a kernel that misbehaves.

Boxes: A is 10 mm cubed (1000 mm³), B is A moved +5 along X (overlap 500), FAR is A moved +100 along X, SMALL is
2 mm cubed inside A (8), HALF is the half of A below x = 5 (500).
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import os
import warnings
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in ("cadquery", "build123d"):
    pytest.skip("needs a kernel: run it with task kernel-test -- cadquery|build123d", allow_module_level=True)

from benchhand_sdk import _occ  # noqa: E402
from benchhand_sdk import warnings as kernel_warnings  # noqa: E402
from benchhand_sdk.safe import (  # noqa: E402
    SafeEditError,
    safe_cut,
    safe_fuse,
    safe_intersect,
)
from benchhand_sdk.safe import __all__ as SAFE_ALL  # noqa: E402
from OCP.BRep import BRep_Builder  # noqa: E402
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: E402
from OCP.gp import gp_Pnt  # noqa: E402
from OCP.TopAbs import TopAbs_FACE  # noqa: E402
from OCP.TopExp import TopExp_Explorer  # noqa: E402
from OCP.TopoDS import TopoDS_Shape, TopoDS_Shell, TopoDS_Solid  # noqa: E402

IMPOSSIBLE = " rejected an impossible result: "
EMPTY = " rejected an empty result: no solid remains; no result was accepted"
KIND = "must be a TopoDS_Shape or a CadQuery/build123d shape, got "
NO_OVERLAP = "safe_intersect rejected an empty result: the inputs do not overlap; no result was accepted"


def box(*corners: float) -> Any:
    """The box between the corners ``x0, y0, z0`` and ``x1, y1, z1``."""
    x0, y0, z0, x1, y1, z1 = corners
    return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), gp_Pnt(x1, y1, z1)).Shape()


def scaled(length: float, height: float, depth: float) -> Any:
    return box(0, 0, 0, length, height, depth)


def slab(x0: float, x1: float) -> Any:
    """A full-section slab of A."""
    return box(x0, 0, 0, x1, 10, 10)


A, B, FAR, SMALL = (
    scaled(10, 10, 10),
    box(5, 0, 0, 15, 10, 10),
    box(100, 0, 0, 110, 10, 10),
    box(4, 4, 4, 6, 6, 6),
)
HALF = scaled(5, 10, 10)


def faces(shape: Any) -> list[Any]:
    found, explorer = [], TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        found.append(explorer.Current())
        explorer.Next()
    return found


def open_shell(whole: Any) -> Any:
    """A solid whose shell lacks one face: not a valid B-rep."""
    builder = BRep_Builder()
    shell, solid = TopoDS_Shell(), TopoDS_Solid()
    builder.MakeShell(shell)
    for face in faces(whole)[:-1]:
        builder.Add(shell, face)
    builder.MakeSolid(solid)
    builder.Add(solid, shell)
    return solid


def empty() -> Any:
    return _occ.compound([])


REAL = _occ.boolean
REAL_RUN = _occ.run_boolean
Answer = Callable[[str, Any, list[Any]], Any]


def returning(shape: Any) -> Answer:
    return lambda _operation, _argument, _tools: shape


def using(operation: str, extra: tuple[Any, ...] = ()) -> Answer:
    return lambda _operation, argument, tools: REAL(operation, argument, [*tools, *extra])


def raising(error: Exception) -> Answer:
    def boolean(_operation: str, _argument: Any, _tools: list[Any]) -> Any:
        raise error

    return boolean


@pytest.fixture
def inject(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Answer], list[str]]]:
    """Replace the edits' Boolean with ``answer``; the operations the edits then ask for."""

    def install(answer: Answer) -> list[str]:
        calls: list[str] = []

        def counting(operation: str, argument: Any, tools: Any) -> Any:
            calls.append(operation)
            return answer(operation, argument, list(tools))

        monkeypatch.setattr(_occ, "boolean", counting)
        return calls

    yield install


def volume(value: Any) -> float:
    shape = _occ.topods_shape(value)
    assert shape is not None
    return _occ.volume(shape)


def refusal(call: Callable[[], Any], kind: type[Exception] = SafeEditError) -> str:
    with pytest.raises(kind) as raised:
        call()
    assert type(raised.value) is kind
    return str(raised.value)


# The names, the errors and the slack --------------------------------------------------------------


def test_the_public_names_are_the_three_edits_and_the_error() -> None:
    assert sorted(SAFE_ALL) == ["SafeEditError", "safe_cut", "safe_fuse", "safe_intersect"]


def test_a_refused_edit_is_a_value_error_but_not_a_geometry_error() -> None:
    assert issubclass(SafeEditError, ValueError)
    assert not issubclass(SafeEditError, _occ.GeometryError)
    assert issubclass(_occ.GeometryError, ValueError)


def test_volume_slack_is_relative_with_an_absolute_floor() -> None:
    assert _occ.volume_slack() == 1e-6
    assert _occ.volume_slack(1e3, -2e9) == 2e9 * 1e-7


@pytest.mark.parametrize("volumes", [(), (0.0,), (1.0,), (9.0,), (5.0, 0.5), (-0.5, 2.0)])
def test_the_slack_floor_holds_for_small_volumes_and_for_none(volumes: tuple[float, ...]) -> None:
    assert _occ.volume_slack(*volumes) == pytest.approx(1e-6, rel=1e-12)


@pytest.mark.parametrize(
    ("volumes", "want"),
    [
        ((100.0,), 1e-5),
        ((1e6,), 0.1),
        ((3e6, 1e6, 2e6), 0.3),
        ((1e9,), 100.0),
        ((-1e6, 5.0), 0.1),
        ((1e6, 1e6), 0.1),
    ],
)
def test_the_relative_slack_scales_with_the_largest_magnitude_and_never_sums(
    volumes: tuple[float, ...], want: float
) -> None:
    assert _occ.volume_slack(*volumes) == pytest.approx(want, rel=1e-12)


# Accepted results ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("call", "want"),
    [
        (lambda: safe_cut(A, B), 500.0),
        (lambda: safe_cut(A, SMALL), 992.0),
        (lambda: safe_cut(A, slab(0, 3), slab(7, 10)), 400.0),
        (lambda: safe_fuse(A, B), 1500.0),
        (lambda: safe_fuse(A, B, FAR), 2500.0),
        (lambda: safe_intersect(A, B), 500.0),
        (lambda: safe_intersect(A, B, box(8, 0, 0, 18, 10, 10)), 200.0),
    ],
    ids=["cut", "cut_small_tool", "cut_two_tools", "fuse", "fuse_three", "intersect", "intersect_three"],
)
def test_real_edits_return_the_expected_volumes(call: Callable[[], Any], want: float) -> None:
    assert volume(call()) == pytest.approx(want, abs=1e-6)


@pytest.mark.parametrize(
    ("call", "want"),
    [
        (lambda: safe_cut(A, FAR), 1000.0),
        (lambda: safe_fuse(A, SMALL), 1000.0),
        (lambda: safe_fuse(A, FAR), 2000.0),
        (lambda: safe_intersect(A, SMALL), 8.0),
    ],
    ids=["cut_disjoint_tool", "fuse_contained", "fuse_disjoint", "intersect_contained"],
)
def test_results_on_a_bound_are_accepted(call: Callable[[], Any], want: float) -> None:
    assert volume(call()) == pytest.approx(want, abs=1e-6)


def test_overlapping_members_of_an_input_count_once() -> None:
    assert volume(safe_cut(_occ.compound([A, B]), FAR)) == pytest.approx(1500.0, abs=1e-6)
    assert volume(safe_cut(scaled(30, 10, 10), _occ.compound([A, B]))) == pytest.approx(1500.0, abs=1e-6)


def test_the_inputs_are_not_modified() -> None:
    before = [_occ.volume(A), _occ.volume(B), len(faces(A)), len(faces(B))]
    safe_fuse(A, B)
    safe_cut(A, B)
    assert [_occ.volume(A), _occ.volume(B), len(faces(A)), len(faces(B))] == before


def test_one_boolean_serves_a_cut_or_fuse_with_several_tools(inject: Callable[[Answer], list[str]]) -> None:
    calls = inject(REAL)
    safe_cut(A, slab(0, 3), slab(7, 10))
    assert calls == ["cut"]
    calls = inject(REAL)
    safe_fuse(A, B, FAR)
    assert calls == ["fuse"]


def test_a_small_valid_intersection_of_a_large_solid_is_kept() -> None:
    """IR-125: the emptiness test takes the slack of the smaller input, so 0.001 mm³ inside 1e9 mm³ stands."""
    big, speck = scaled(1000, 1000, 1000), box(500, 500, 500, 500.1, 500.1, 500.1)
    assert volume(safe_intersect(big, speck)) == pytest.approx(1e-3, rel=1e-9)
    assert volume(safe_intersect(speck, big)) == pytest.approx(1e-3, rel=1e-9)


# Bounds -------------------------------------------------------------------------------------------


def test_a_cut_cannot_remove_more_than_its_tools_hold(inject: Callable[[Answer], list[str]]) -> None:
    inject(using("common"))
    assert refusal(lambda: safe_cut(A, SMALL)) == (
        "safe_cut"
        + IMPOSSIBLE
        + "remaining volume 8 mm^3 is outside [992, 1000] mm^3; no result was accepted"
    )


def test_a_cut_cannot_add_volume(inject: Callable[[Answer], list[str]]) -> None:
    inject(using("fuse"))
    assert refusal(lambda: safe_cut(A, B)) == (
        "safe_cut"
        + IMPOSSIBLE
        + "remaining volume 1500 mm^3 is outside [0, 1000] mm^3; no result was accepted"
    )


def test_the_cut_lower_bound_sums_the_volumes_of_overlapping_tools(
    inject: Callable[[Answer], list[str]],
) -> None:
    inject(returning(slab(0, 1)))
    assert volume(safe_cut(A, slab(0, 5), slab(3, 8))) == pytest.approx(100.0, abs=1e-6)


def test_the_cut_lower_bound_is_the_source_minus_the_tool_sum(inject: Callable[[Answer], list[str]]) -> None:
    inject(returning(slab(0, 0.5)))
    assert refusal(lambda: safe_cut(A, slab(0, 5), slab(6, 10))) == (
        "safe_cut"
        + IMPOSSIBLE
        + "remaining volume 50 mm^3 is outside [100, 1000] mm^3; no result was accepted"
    )


def test_a_fuse_cannot_be_smaller_than_its_largest_input(inject: Callable[[Answer], list[str]]) -> None:
    inject(using("common"))
    assert refusal(lambda: safe_fuse(A, B)) == (
        "safe_fuse"
        + IMPOSSIBLE
        + "union volume 500 mm^3 is outside [1000, 2000] mm^3; no result was accepted"
    )


def test_a_fuse_between_the_smallest_and_the_largest_input_is_refused(
    inject: Callable[[Answer], list[str]],
) -> None:
    inject(returning(scaled(7.5, 10, 10)))
    assert refusal(lambda: safe_fuse(A, HALF)) == (
        "safe_fuse"
        + IMPOSSIBLE
        + "union volume 750 mm^3 is outside [1000, 1500] mm^3; no result was accepted"
    )


def test_a_fuse_cannot_be_larger_than_the_sum_of_its_inputs(inject: Callable[[Answer], list[str]]) -> None:
    inject(using("fuse", (FAR,)))
    assert refusal(lambda: safe_fuse(A, B)) == (
        "safe_fuse"
        + IMPOSSIBLE
        + "union volume 2500 mm^3 is outside [1000, 2000] mm^3; no result was accepted"
    )


def test_an_intersection_cannot_be_larger_than_its_smallest_input(
    inject: Callable[[Answer], list[str]],
) -> None:
    inject(using("fuse"))
    assert refusal(lambda: safe_intersect(A, B)) == (
        "safe_intersect" + IMPOSSIBLE + "intersection volume 1500 mm^3 is outside [0, 1000] mm^3; "
        "no result was accepted"
    )


def test_an_intersection_between_the_smallest_and_the_largest_input_is_refused(
    inject: Callable[[Answer], list[str]],
) -> None:
    inject(returning(scaled(7.5, 10, 10)))
    assert refusal(lambda: safe_intersect(A, HALF)) == (
        "safe_intersect"
        + IMPOSSIBLE
        + "intersection volume 750 mm^3 is outside [0, 500] mm^3; no result was accepted"
    )


def test_every_step_of_an_intersection_is_checked(inject: Callable[[Answer], list[str]]) -> None:
    calls = inject(returning(scaled(1, 1, 1)))
    assert volume(safe_intersect(A, B, FAR)) == pytest.approx(1.0, abs=1e-6)
    assert calls == ["common", "common"]
    inject(REAL)
    assert refusal(lambda: safe_intersect(A, B, FAR)) == "safe_intersect" + EMPTY


# The slack ----------------------------------------------------------------------------------------

BIG, BIG_TOOL = scaled(1000, 1000, 1000), scaled(1, 1, 1)
UNIT, UNIT_TOOL = scaled(1, 1, 1), box(0.25, 0.25, 0.25, 0.5, 0.5, 0.5)


def test_the_slack_is_relative_on_a_large_part(inject: Callable[[Answer], list[str]]) -> None:
    inject(returning(scaled(1000 + 5e-5, 1000, 1000)))
    assert volume(safe_cut(BIG, BIG_TOOL)) == pytest.approx(1e9 + 50, abs=1e-3)
    inject(returning(scaled(1000 - 5e-5, 1000, 1000)))
    assert volume(safe_fuse(BIG, BIG_TOOL)) == pytest.approx(1e9 - 50, abs=1e-3)
    inject(returning(scaled(1000 + 2e-4, 1000, 1000)))
    assert refusal(lambda: safe_cut(BIG, BIG_TOOL)).startswith("safe_cut" + IMPOSSIBLE + "remaining volume")
    inject(returning(scaled(1000 - 2e-4, 1000, 1000)))
    assert refusal(lambda: safe_fuse(BIG, BIG_TOOL)).startswith("safe_fuse" + IMPOSSIBLE + "union volume")


def test_the_slack_has_a_floor_of_one_millionth_of_a_cubic_millimetre(
    inject: Callable[[Answer], list[str]],
) -> None:
    inject(returning(scaled(1, 1, 1 + 5e-7)))
    assert volume(safe_cut(UNIT, UNIT_TOOL)) == pytest.approx(1 + 5e-7, abs=1e-9)
    inject(returning(scaled(1, 1, 1 - 5e-7)))
    assert volume(safe_fuse(UNIT, UNIT_TOOL)) == pytest.approx(1 - 5e-7, abs=1e-9)
    inject(returning(scaled(1, 1, 1 + 5e-6)))
    assert "remaining volume 1.00001 mm^3 is outside [0.984375, 1] mm^3" in refusal(
        lambda: safe_cut(UNIT, UNIT_TOOL)
    )
    inject(returning(scaled(1, 1, 1 - 5e-6)))
    assert "union volume 0.999995 mm^3 is outside [1, 1.01563] mm^3" in refusal(
        lambda: safe_fuse(UNIT, UNIT_TOOL)
    )


@pytest.mark.parametrize(
    ("side", "kept"),
    [(1e-3, False), (0.04, False), (0.05, True), (1e-1, True)],
    ids=["tiny", "just_below_floor", "just_above_floor", "small"],
)
def test_an_intersection_within_the_slack_of_the_inputs_is_empty(
    side: float, kept: bool, inject: Callable[[Answer], list[str]]
) -> None:
    inject(returning(scaled(side, side, side)))
    if kept:
        assert volume(safe_intersect(A, B)) == pytest.approx(side**3, rel=1e-9)
    else:
        assert refusal(lambda: safe_intersect(A, B)) == NO_OVERLAP


# Refusals of the result ---------------------------------------------------------------------------

EDITS = {"safe_cut": safe_cut, "safe_fuse": safe_fuse, "safe_intersect": safe_intersect}


@pytest.mark.parametrize("edit", list(EDITS))
def test_a_kernel_error_is_a_safe_edit_error_chained_from_it(
    edit: str, inject: Callable[[Answer], list[str]]
) -> None:
    inject(raising(_occ.GeometryError("boom")))
    with pytest.raises(SafeEditError) as raised:
        EDITS[edit](A, B)
    assert str(raised.value) == f"{edit}: boom"
    assert type(raised.value.__cause__) is _occ.GeometryError


def test_other_errors_from_the_kernel_pass_through(inject: Callable[[Answer], list[str]]) -> None:
    inject(raising(RuntimeError("odd")))
    assert refusal(lambda: safe_cut(A, B), RuntimeError) == "odd"


def test_no_refusal_is_a_python_warning(inject: Callable[[Answer], list[str]]) -> None:
    inject(using("fuse"))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for call in (lambda: safe_cut(A, B), lambda: safe_cut(A, TopoDS_Shape()), lambda: safe_fuse(A)):
            with pytest.raises(ValueError):
                call()
    assert caught == []


def test_an_invalid_result_is_refused(inject: Callable[[Answer], list[str]]) -> None:
    inject(returning(open_shell(A)))
    message = refusal(lambda: safe_fuse(A, B))
    assert message.startswith("safe_fuse returned an invalid B-rep (")
    assert message.endswith("); no result was accepted")


@pytest.mark.parametrize(
    ("edit", "call", "answer"),
    [
        ("safe_cut", lambda: safe_cut(A, B), returning(empty())),
        ("safe_fuse", lambda: safe_fuse(A, B), returning(empty())),
        ("safe_intersect", lambda: safe_intersect(A, B), returning(empty())),
        ("safe_cut", lambda: safe_cut(A, A), REAL),
    ],
    ids=["cut", "fuse", "intersect", "cut_everything"],
)
def test_an_empty_result_is_refused_by_each_edit(
    edit: str, call: Callable[[], Any], answer: Answer, inject: Callable[[Answer], list[str]]
) -> None:
    inject(answer)
    assert refusal(call) == edit + EMPTY


def test_disjoint_inputs_have_no_intersection() -> None:
    assert refusal(lambda: safe_intersect(A, FAR)) == "safe_intersect" + EMPTY


def test_a_result_whose_members_overlap_is_refused(inject: Callable[[Answer], list[str]]) -> None:
    inject(returning(_occ.compound([A, B])))
    assert refusal(lambda: safe_fuse(A, B)) == (
        "safe_fuse returned overlapping solid members (2000 mm^3 counted, 1500 occupied)"
    )
    assert refusal(lambda: safe_cut(A, SMALL)) == (
        "safe_cut returned overlapping solid members (2000 mm^3 counted, 1500 occupied)"
    )


# Refusals of the inputs: each runs no Boolean -------------------------------------------------------


@pytest.mark.parametrize(
    ("call", "label", "kind"),
    [
        (lambda: safe_cut("text", B), "safe_cut source", "str"),
        (lambda: safe_cut(A, 5), "safe_cut tool 1", "int"),
        (lambda: safe_cut(A, B, None), "safe_cut tool 2", "NoneType"),
        (lambda: safe_fuse(3.5, B), "safe_fuse source", "float"),
        (lambda: safe_fuse(A, B, object()), "safe_fuse input 2", "object"),
        (lambda: safe_intersect([], B), "safe_intersect source", "list"),
        (lambda: safe_intersect(A, b"x"), "safe_intersect input 1", "bytes"),
    ],
)
def test_a_value_that_is_no_shape_is_a_type_error_naming_its_role(
    call: Callable[[], Any], label: str, kind: str, inject: Callable[[Answer], list[str]]
) -> None:
    calls = inject(returning(A))
    assert refusal(call, TypeError) == f"{label} {KIND}{kind}"
    assert calls == []


@pytest.mark.parametrize(
    ("call", "label"),
    [
        (lambda: safe_cut(TopoDS_Shape(), B), "safe_cut source"),
        (lambda: safe_cut(A, TopoDS_Shape()), "safe_cut tool 1"),
        (lambda: safe_fuse(A, TopoDS_Shape()), "safe_fuse input 1"),
        (lambda: safe_intersect(TopoDS_Shape(), B), "safe_intersect source"),
    ],
)
def test_a_null_shape_is_refused_before_any_boolean(
    call: Callable[[], Any], label: str, inject: Callable[[Answer], list[str]]
) -> None:
    calls = inject(returning(A))
    assert refusal(call) == f"{label} is a null shape"
    assert calls == []


@pytest.mark.parametrize(
    ("call", "label"),
    [
        (lambda: safe_cut(open_shell(A), B), "safe_cut source"),
        (lambda: safe_cut(A, B, open_shell(A)), "safe_cut tool 2"),
        (lambda: safe_fuse(A, open_shell(A)), "safe_fuse input 1"),
        (lambda: safe_intersect(A, open_shell(A)), "safe_intersect input 1"),
    ],
)
def test_an_invalid_shape_is_refused_before_any_boolean(
    call: Callable[[], Any], label: str, inject: Callable[[Answer], list[str]]
) -> None:
    calls = inject(returning(A))
    message = refusal(call)
    assert message.startswith(f"{label} is not a valid B-rep (")
    assert message.endswith("); repair it first")
    assert calls == []


@pytest.mark.parametrize(
    ("call", "label"),
    [
        (lambda: safe_cut(empty(), B), "safe_cut source"),
        (lambda: safe_cut(A, empty()), "safe_cut tool 1"),
        (lambda: safe_fuse(A, faces(B)[0]), "safe_fuse input 1"),
        (lambda: safe_intersect(empty(), B), "safe_intersect source"),
    ],
)
def test_a_shape_without_a_solid_is_refused_before_any_boolean(
    call: Callable[[], Any], label: str, inject: Callable[[Answer], list[str]]
) -> None:
    calls = inject(returning(A))
    assert refusal(call) == f"{label} contains no solid"
    assert calls == []


@pytest.mark.parametrize(
    ("call", "label"),
    [
        (lambda: safe_cut(A.Reversed(), B), "safe_cut source"),
        (lambda: safe_cut(A, B.Reversed()), "safe_cut tool 1"),
        (lambda: safe_fuse(A, B.Reversed()), "safe_fuse input 1"),
        (lambda: safe_intersect(A.Reversed(), B), "safe_intersect source"),
    ],
)
def test_an_inside_out_solid_is_refused_for_its_negative_volume(
    call: Callable[[], Any], label: str, inject: Callable[[Answer], list[str]]
) -> None:
    calls = inject(returning(A))
    assert refusal(call) == f"{label} has non-positive volume -1000 mm^3 (inside-out solid?)"
    assert calls == []


def test_every_input_is_validated_before_any_boolean_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A compound of overlapping members is fused to count its volume once; that fuse is a Boolean, so it waits
    until a later bad argument has been refused (FR-044)."""
    ran: list[str] = []

    def spy(operation: str, argument: Any, tools: Any) -> Any:
        ran.append(operation)
        return REAL_RUN(operation, argument, tools)

    monkeypatch.setattr(_occ, "run_boolean", spy)
    overlapping = _occ.compound([A, B])
    assert refusal(lambda: safe_cut(overlapping, "text"), TypeError) == f"safe_cut tool 1 {KIND}str"
    assert refusal(lambda: safe_fuse(overlapping, TopoDS_Shape())) == "safe_fuse input 1 is a null shape"
    assert refusal(lambda: safe_intersect(overlapping, A.Reversed())) == (
        "safe_intersect input 1 has non-positive volume -1000 mm^3 (inside-out solid?)"
    )
    assert ran == []
    safe_fuse(overlapping, FAR)
    assert ran[:2] == ["fuse", "fuse"]  # the spy does see a Boolean once every input passed


def test_an_inside_out_member_of_a_compound_is_refused_though_the_compound_has_volume(
    inject: Callable[[Answer], list[str]],
) -> None:
    calls = inject(returning(A))
    mixed = _occ.compound([A, scaled(5, 10, 10).Reversed()])
    assert _occ.volume(mixed) == pytest.approx(500.0)
    assert refusal(lambda: safe_cut(mixed, B)) == (
        "safe_cut source has a solid (number 2) with non-positive volume -500 mm^3 (inside-out solid?)"
    )
    assert refusal(lambda: safe_fuse(A, mixed)) == (
        "safe_fuse input 1 has a solid (number 2) with non-positive volume -500 mm^3 (inside-out solid?)"
    )
    assert calls == []


def test_a_result_of_non_positive_volume_is_refused_even_inside_the_slack(
    inject: Callable[[Answer], list[str]],
) -> None:
    inject(returning(scaled(1e-3, 1e-3, 1e-3).Reversed()))
    assert refusal(lambda: safe_cut(A, B)) == (
        "safe_cut returned a solid with non-positive volume -0.000000001 mm^3; no result was accepted"
    )
    assert refusal(lambda: safe_fuse(A, B)) == (
        "safe_fuse returned a solid with non-positive volume -0.000000001 mm^3; no result was accepted"
    )


def test_the_first_bad_input_in_argument_order_is_the_one_reported(
    inject: Callable[[Answer], list[str]],
) -> None:
    calls = inject(returning(A))
    assert (
        refusal(lambda: safe_cut(A, TopoDS_Shape(), "text", open_shell(A)))
        == "safe_cut tool 1 is a null shape"
    )
    assert refusal(lambda: safe_fuse(A, "text", TopoDS_Shape()), TypeError) == f"safe_fuse input 1 {KIND}str"
    assert calls == []


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda: safe_cut("text"), "safe_cut needs at least one tool"),
        (lambda: safe_fuse("text"), "safe_fuse needs at least two shapes"),
        (lambda: safe_intersect("text"), "safe_intersect needs at least two shapes"),
    ],
)
def test_too_few_inputs_is_a_plain_value_error_raised_first(
    call: Callable[[], Any], message: str, inject: Callable[[Answer], list[str]]
) -> None:
    calls = inject(returning(A))
    assert refusal(call, ValueError) == message
    assert calls == []


# The result's level -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [lambda: safe_cut(A, B), lambda: safe_fuse(A, B), lambda: safe_intersect(A, B)],
    ids=["cut", "fuse", "x"],
)
def test_a_raw_shape_gets_a_raw_shape_back(call: Callable[[], Any]) -> None:
    assert type(call()) is TopoDS_Shape


def test_an_unknown_wrapper_of_a_raw_shape_gets_a_raw_result() -> None:
    result = safe_cut(SimpleNamespace(wrapped=A), B)
    assert type(result) is TopoDS_Shape
    assert _occ.volume(result) == pytest.approx(500.0, abs=1e-6)


cadquery_only = pytest.mark.skipif(SUITE != "cadquery", reason="CadQuery's wrappers: the cadquery suite")
build123d_only = pytest.mark.skipif(SUITE != "build123d", reason="build123d's wrappers: the build123d suite")


@cadquery_only
def test_a_shape_gets_a_cast_shape_back() -> None:
    import cadquery as cq

    solid_a, solid_b = cq.Solid.makeBox(10, 10, 10), cq.Solid.makeBox(10, 10, 10, cq.Vector(5, 0, 0))
    plane_b = cq.Workplane("XY").box(10, 10, 10, centered=False).translate((5, 0, 0))
    for result, want in (
        (safe_cut(solid_a, solid_b), 500.0),
        (safe_fuse(solid_a, solid_b), 1500.0),
        (safe_intersect(solid_a, solid_b), 500.0),
        (safe_cut(cq.Compound.makeCompound([solid_a]), solid_b), 500.0),
        (safe_cut(solid_a, plane_b), 500.0),
    ):
        assert type(result).__name__ in ("Compound", "Solid")
        assert volume(result) == pytest.approx(want, abs=1e-6)
    assert type(safe_cut(A, solid_b)) is TopoDS_Shape


@cadquery_only
def test_a_workplane_gets_one_new_workplane_with_one_object_back() -> None:
    import cadquery as cq

    def plane() -> Any:
        return cq.Workplane("XY").box(10, 10, 10, centered=False)

    solid_a, solid_b = cq.Solid.makeBox(10, 10, 10), cq.Solid.makeBox(10, 10, 10, cq.Vector(5, 0, 0))
    plane_b = plane().translate((5, 0, 0))
    two = cq.Workplane("XY").add(solid_a).add(cq.Solid.makeBox(10, 10, 10, cq.Vector(0, 0, 20)))
    for result, want in (
        (safe_cut(plane(), plane_b), 500.0),
        (safe_fuse(plane(), plane_b), 1500.0),
        (safe_intersect(plane(), plane_b), 500.0),
        (safe_cut(plane(), solid_b), 500.0),
        (safe_cut(two, solid_b), 1500.0),
    ):
        assert (type(result).__name__, len(result.vals())) == ("Workplane", 1)
        assert volume(result) == pytest.approx(want, abs=1e-6)


@cadquery_only
def test_the_template_workplane_is_left_as_it_was() -> None:
    import cadquery as cq

    stack = cq.Workplane("XY").add(cq.Solid.makeBox(10, 10, 10))
    result = safe_cut(stack, cq.Solid.makeBox(10, 10, 10, cq.Vector(5, 0, 0)))
    assert (len(stack.vals()), result is stack) == (1, False)


@build123d_only
def test_a_part_or_a_builder_gets_a_part_back() -> None:
    from build123d import Align, Box, BuildPart, Pos, Solid

    low = (Align.MIN, Align.MIN, Align.MIN)
    part_a, part_b = Box(10, 10, 10, align=low), Pos(5, 0, 0) * Box(10, 10, 10, align=low)
    with BuildPart() as builder:
        Box(10, 10, 10, align=low)
    for result, want in (
        (safe_cut(part_a, part_b), 500.0),
        (safe_fuse(part_a, part_b), 1500.0),
        (safe_intersect(part_a, part_b), 500.0),
        (safe_cut(builder, part_b), 500.0),
        (safe_cut(part_a, Solid(part_b.wrapped)), 500.0),
    ):
        assert type(result).__name__ == "Part"
        assert volume(result) == pytest.approx(want, abs=1e-6)
    assert type(safe_cut(A, part_b)) is TopoDS_Shape


@build123d_only
def test_a_solid_or_a_compound_gets_a_shape_that_is_not_a_part_back() -> None:
    from build123d import Align, Box, Compound, Pos, Solid

    low = (Align.MIN, Align.MIN, Align.MIN)
    part_a, part_b = Box(10, 10, 10, align=low), Pos(5, 0, 0) * Box(10, 10, 10, align=low)
    solid_a, solid_b = Solid(part_a.wrapped), Solid(part_b.wrapped)
    for result, want in (
        (safe_cut(solid_a, solid_b), 500.0),
        (safe_fuse(solid_a, solid_b), 1500.0),
        (safe_intersect(solid_a, solid_b), 500.0),
        (safe_cut(Compound([solid_a]), solid_b), 500.0),
        (safe_cut(solid_a, part_b), 500.0),
    ):
        assert type(result).__name__ in ("Compound", "Solid")
        assert volume(result) == pytest.approx(want, abs=1e-6)


# The kernel's warnings (FR-046; bead bhn-a7y) ----------------------------------------------------------
#
# OCCT warns when an argument of a Boolean overlaps itself, and a real kernel does so here: the Boolean's argument is
# the compound of A and B, which overlap, and the tool is MID, the 500 mm³ of the body between x = 5 and x = 10, whose
# faces are coplanar with the body's. The fuse returns the 1500 mm³ body as it is, one valid solid, and the kernel
# reports its acquired self-intersection.

OVERLAPPING = _occ.compound([A, B])
SELF_INTERSECTION = "fuse: BOPAlgo_AlertAcquiredSelfIntersection"
MID = box(5, 0, 0, 10, 10, 10)
JOINED = REAL("fuse", A, [B])
"""A and B as one solid: a valid input of 1500 mm³."""


@pytest.fixture
def overlapping_argument(inject: Callable[[Answer], list[str]]) -> Iterator[None]:
    """The real Boolean, run on the overlapping compound in place of the argument it was given."""
    inject(lambda operation, _argument, tools: REAL(operation, OVERLAPPING, tools))
    kernel_warnings.clear()
    yield
    kernel_warnings.clear()


@pytest.mark.usefixtures("overlapping_argument")
def test_a_fuse_that_returns_the_body_unchanged_reports_the_kernels_self_intersection_warning() -> None:
    result = safe_fuse(JOINED, MID)
    assert volume(result) == pytest.approx(1500.0, abs=1e-6)
    assert len(kernel_warnings.recorded()) == 1
    assert kernel_warnings.recorded()[0].startswith(SELF_INTERSECTION)


@pytest.mark.usefixtures("overlapping_argument")
def test_a_refused_fuse_carries_the_kernels_warning_in_its_error_text() -> None:
    message = refusal(lambda: safe_fuse(JOINED, MID, require_change=True))
    head = (
        "safe_fuse guard require_change failed: the result's volume 1500 mm^3 is the source's 1500 mm^3, "
        "so the edit changed nothing; no result was accepted"
    )
    assert message.startswith(head + "; kernel warnings: " + SELF_INTERSECTION)


@pytest.mark.usefixtures("overlapping_argument")
def test_the_outcome_is_the_same_with_the_warnings_suppressed(monkeypatch: pytest.MonkeyPatch) -> None:
    accepted = volume(safe_fuse(JOINED, MID))
    refused = refusal(lambda: safe_fuse(JOINED, MID, require_change=True))
    monkeypatch.setattr(_occ, "filler_warnings", lambda _filler: [])
    kernel_warnings.clear()
    assert volume(safe_fuse(JOINED, MID)) == accepted
    assert (
        refusal(lambda: safe_fuse(JOINED, MID, require_change=True))
        == refused.partition("; kernel warnings")[0]
    )
    assert kernel_warnings.recorded() == ()


def test_a_refusal_without_a_kernel_warning_has_no_warning_text(
    inject: Callable[[Answer], list[str]],
) -> None:
    inject(using("common"))
    kernel_warnings.clear()
    assert "kernel warnings" not in refusal(lambda: safe_fuse(A, B))
    assert kernel_warnings.recorded() == ()


@pytest.mark.usefixtures("overlapping_argument")
def test_the_warnings_of_one_edit_stay_out_of_the_text_of_the_next(
    inject: Callable[[Answer], list[str]],
) -> None:
    safe_fuse(JOINED, MID)
    assert len(kernel_warnings.recorded()) == 1
    inject(using("common"))
    assert "kernel warnings" not in refusal(lambda: safe_fuse(A, B))


@pytest.mark.usefixtures("overlapping_argument")
def test_a_refused_edit_carries_its_own_warning_once_the_run_holds_the_most_it_keeps() -> None:
    kernel_warnings.record(f"earlier {index}" for index in range(500))
    assert len(kernel_warnings.recorded()) == 200
    message = refusal(lambda: safe_fuse(JOINED, MID, require_change=True))
    assert message.partition("; kernel warnings: ")[2].startswith(SELF_INTERSECTION)
    assert "earlier" not in message
    assert len(kernel_warnings.recorded()) == 200


def test_the_warning_buffer_of_one_edit_is_bounded_apart_from_the_run_history() -> None:
    kernel_warnings.clear()
    kernel_warnings.record(f"old {index}" for index in range(200))
    with kernel_warnings.collecting() as kept:
        kernel_warnings.record(f"new {index}" for index in range(80))
    assert (len(kept), kept[0], kept[-1]) == (50, "new 0", "new 49")
    assert (len(kernel_warnings.recorded()), kernel_warnings.recorded()[-1]) == (200, "old 199")
    kernel_warnings.record(["after"])
    assert len(kept) == 50
    kernel_warnings.clear()


def test_the_fuzzy_tolerance_passed_to_the_kernel_is_unchanged_by_the_warnings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boolean algorithms are never given a fuzzy value, so each runs on OCCT's own default of 1e-07 mm."""
    import OCP.BOPAlgo
    import OCP.BRepAlgoAPI

    seen: list[tuple[str, float]] = []

    def spy(base: type, label: str) -> type:
        class Spy(base):  # type: ignore[misc, valid-type]
            def SetFuzzyValue(self, value: float) -> None:  # noqa: N802 - OCCT's name
                seen.append((f"{label} set", value))
                super().SetFuzzyValue(value)

            def Build(self, *arguments: Any) -> None:  # noqa: N802 - OCCT's name
                super().Build(*arguments)
                seen.append((label, self.FuzzyValue()))

        return Spy

    monkeypatch.setattr(OCP.BRepAlgoAPI, "BRepAlgoAPI_Fuse", spy(OCP.BRepAlgoAPI.BRepAlgoAPI_Fuse, "fuse"))
    monkeypatch.setattr(OCP.BRepAlgoAPI, "BRepAlgoAPI_Cut", spy(OCP.BRepAlgoAPI.BRepAlgoAPI_Cut, "cut"))
    safe_fuse(A, B)
    safe_cut(A, B)
    assert seen == [("fuse", 1e-07), ("cut", 1e-07)]
    filler = OCP.BOPAlgo.BOPAlgo_PaveFiller()
    assert filler.FuzzyValue() == 1e-07
