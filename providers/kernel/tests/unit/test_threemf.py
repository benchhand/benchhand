# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The 3MF writer and reader (spec 016, FR-029, FR-031, FR-032; research R6; bead bhn-ghdsf): package layout,
deterministic bytes, structure checks, and a package as trimesh, the 3MF Consortium schemas and lib3mf read it.

Ported from the prototype's ``test_threemf.py`` as behaviour, case by case. The writer takes triangles, so no kernel
is installed or needed. The readers of the last group run in their own environment (``fixtures/threemf_probe.py``,
started with ``uv run --script``): the writer and its structure checks use the standard library only."""

from __future__ import annotations

import functools
import inspect
import io
import json
import subprocess
import zipfile
from pathlib import Path

import pytest
from benchhand_kernel import threemf

FIXTURES = Path(__file__).resolve().parent / "fixtures"
# A 10 mm cube: 8 vertices, 12 triangles wound outward. Its volume is 10^3 and its area 6 x 10^2.
CUBE_VERTICES = [
    (0.0, 0.0, 0.0),
    (10.0, 0.0, 0.0),
    (10.0, 10.0, 0.0),
    (0.0, 10.0, 0.0),
    (0.0, 0.0, 10.0),
    (10.0, 0.0, 10.0),
    (10.0, 10.0, 10.0),
    (0.0, 10.0, 10.0),
]
CUBE_TRIANGLES = [
    (0, 2, 1),
    (0, 3, 2),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (1, 2, 6),
    (1, 6, 5),
    (2, 3, 7),
    (2, 7, 6),
    (3, 0, 4),
    (3, 4, 7),
]
ORDER = ["[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"]
MODEL = "3D/3dmodel.model"


def cube(material: str | None = "PETG", color: str | None = None, name: str = "TST-0001") -> bytes:
    return threemf.dumps(CUBE_VERTICES, CUBE_TRIANGLES, name=name, material=material, color=color)


def entries(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def model_text(data: bytes) -> str:
    return entries(data)[MODEL].decode("utf-8")


def repack(data: bytes, **replace: bytes) -> bytes:
    """`data` with the bytes of the named entries swapped (a name's slash written as `__`), in the same order."""
    swaps = {name.replace("__", "/"): value for name, value in replace.items()}
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            target.writestr(info, swaps.get(info.filename, source.read(info.filename)))
    return out.getvalue()


def with_model(data: bytes, old: str, new: str, count: int = -1) -> bytes:
    return repack(data, **{"3D__3dmodel.model": model_text(data).replace(old, new, count).encode()})


def test_entries_are_in_the_fixed_order_stored_and_dated_1980() -> None:
    with zipfile.ZipFile(io.BytesIO(cube())) as archive:
        infos = archive.infolist()

    assert [info.filename for info in infos] == ORDER
    for info in infos:
        assert info.compress_type == zipfile.ZIP_STORED, info.filename
        assert info.date_time == (1980, 1, 1, 0, 0, 0), info.filename
        assert (info.create_system, info.external_attr) == (3, 0o644 << 16), info.filename


def test_two_writes_of_the_same_mesh_are_byte_identical() -> None:
    assert cube() == cube()
    assert cube("PETG", "#FF0000") == cube("PETG", "#FF0000")


def test_a_different_material_changes_the_bytes_and_none_writes_no_metadata() -> None:
    assert cube("PETG") != cube("PLA")
    assert "metadata" not in model_text(cube(None))


def test_the_model_is_core_millimetres_with_one_object_in_the_build_and_no_extension() -> None:
    model = model_text(cube())

    assert 'unit="millimeter"' in model
    assert 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"' in model
    assert (model.count("<object "), model.count("<item ")) == (1, 1)
    for absent in (
        "production",
        "UUID",
        "requiredextensions",
        "slice",
        "toolpath",
        "displaycolor",
        "basematerials",
        "pid=",
    ):
        assert absent not in model, absent


def test_a_float_is_written_with_six_decimals_and_no_negative_zero() -> None:
    data = threemf.dumps([(-0.0, 1 / 3, -2.5e-9), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [(0, 1, 2)], name="P")

    assert '<vertex x="0.000000" y="0.333333" z="0.000000"/>' in model_text(data)
    assert '<vertex x="1.000000" y="0.000000" z="0.000000"/>' in model_text(data)


def test_a_name_and_material_with_markup_are_escaped() -> None:
    data = threemf.dumps(CUBE_VERTICES, CUBE_TRIANGLES, name='A&"<B>', material='PLA <1> & "2"')

    read = threemf.read(data)

    assert (read.objects[0].name, read.metadata) == ('A&"<B>', {"benchhand:material": 'PLA <1> & "2"'})
    assert "<B>" not in model_text(data)
    assert "<1>" not in model_text(data)


@pytest.mark.parametrize("material", ["PLA\r\nCF", "PLA\rCF", "PLA\n\rCF\r"])
def test_a_carriage_return_in_a_material_reads_back_as_itself(material: str) -> None:
    """XML reads a raw carriage return back as a newline; the contract's material allows one (protocol.tsp)."""
    data = threemf.dumps(CUBE_VERTICES, CUBE_TRIANGLES, name="P", material=material)

    assert threemf.read(data).metadata == {"benchhand:material": material}
    assert "\r" not in model_text(data)


def test_a_name_or_material_that_xml_cannot_carry_is_refused() -> None:
    for name, material in (("A\x00B", "PETG"), ("", "PETG"), ("P", "PE\x1fTG"), ("P", ""), ("P", "\ud800")):
        with pytest.raises(threemf.ThreeMFError):
            threemf.dumps(CUBE_VERTICES, CUBE_TRIANGLES, name=name, material=material)


def test_a_mesh_the_schema_would_refuse_is_not_written() -> None:
    bad = [
        (CUBE_VERTICES[:2], [(0, 1, 1)]),
        (CUBE_VERTICES, []),
        (CUBE_VERTICES, [(0, 1, 1)]),
        (CUBE_VERTICES, [(0, 1, 8)]),
        (CUBE_VERTICES, [(0, 1, -1)]),
        ([(0.0, 0.0, float("nan")), *CUBE_VERTICES[1:]], CUBE_TRIANGLES),
        ([(0.0, 0.0, float("inf")), *CUBE_VERTICES[1:]], CUBE_TRIANGLES),
    ]
    for vertices, triangles in bad:
        with pytest.raises(threemf.ThreeMFError):
            threemf.dumps(vertices, triangles, name="P")


def test_a_colour_writes_a_basematerials_entry_the_object_points_at() -> None:
    model = model_text(cube("PETG", "#1a2B3c"))

    assert '<basematerials id="1"><base name="PETG" displaycolor="#1A2B3CFF"/></basematerials>' in model
    assert '<object id="2" name="TST-0001" type="model" pid="1" pindex="0">' in model
    assert '<item objectid="2"/>' in model
    assert '<metadata name="benchhand:material">PETG</metadata>' in model
    assert 'xmlns:benchhand="https://github.com/benchhand/benchhand/ns/3mf/2026"' in model


def test_the_colour_is_read_back_as_rrggbbaa_and_a_colourless_part_reads_none() -> None:
    (coloured,) = threemf.read(cube("PETG", "#1a2B3c")).objects
    (plain,) = threemf.read(cube("PETG")).objects

    assert (coloured.color, coloured.id, threemf.read(cube("PETG", "#1a2B3c")).metadata) == (
        "#1A2B3CFF",
        2,
        {"benchhand:material": "PETG"},
    )
    assert plain.color is None


def test_a_colour_without_a_material_names_the_base_after_the_part() -> None:
    model = model_text(cube(None, "#000000"))

    assert '<base name="TST-0001" displaycolor="#000000FF"/>' in model
    assert "metadata" not in model


def test_a_different_colour_changes_the_bytes_and_two_writes_are_identical() -> None:
    assert cube("PETG", "#FF0000") == cube("PETG", "#FF0000")
    assert len({cube("PETG"), cube("PETG", "#336699"), cube("PETG", "#336698")}) == 3
    assert cube("PETG", "#FF0000") != cube("PETG", "#00FF00")


@pytest.mark.parametrize("bad", ["red", "FF0000", "#FF00", "#FF000000", "#GG0000", "", "#FF0000\n"])
def test_a_colour_that_is_not_rrggbb_is_refused(bad: str) -> None:
    with pytest.raises(threemf.ThreeMFError):
        cube("PETG", bad)


def test_a_displaycolor_with_a_trailing_newline_is_refused_on_read() -> None:
    """An attribute keeps a newline written as a character reference, and ``$`` matches before a final one."""
    package = with_model(cube("PETG", "#FF0000"), 'displaycolor="#FF0000FF"', 'displaycolor="#FF0000&#10;"')

    with pytest.raises(
        threemf.ThreeMFError, match="the displaycolor '#FF0000\\\\n' isn't #RRGGBB or #RRGGBBAA"
    ):
        threemf.read(package)


@pytest.mark.parametrize(
    ("vertices", "triangle"),
    [
        ([(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (4e-7, 0.0, 0.0)], (0, 1, 2)),
        ([(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (5.0, 0.0, 4e-7)], (0, 1, 2)),
        ([(0.0, 0.0, 0.0), (1.0, 1.0, 1.0), (2.0, 2.0 + 4e-7, 2.0 - 4e-7)], (0, 1, 2)),
    ],
    ids=["corners coincide", "on an axis", "on a diagonal"],
)
def test_a_triangle_that_six_decimals_flatten_is_not_written(
    vertices: list[tuple[float, float, float]], triangle: tuple[int, int, int]
) -> None:
    with pytest.raises(
        threemf.ThreeMFError, match=r"the triangle \(0, 1, 2\) has no area once its corners are written"
    ):
        threemf.dumps(vertices, [triangle], name="P")


@pytest.mark.parametrize(
    ("good", "bad"), [(b'pid="1"', b'pid="9"'), (b'pindex="0"', b'pindex="3"')], ids=["pid", "pindex"]
)
def test_a_pid_that_resolves_to_no_basematerials_entry_is_refused(good: bytes, bad: bytes) -> None:
    package = cube("PETG", "#FF0000")

    with pytest.raises(threemf.ThreeMFError):
        threemf.read(with_model(package, good.decode(), bad.decode()))


def test_a_colour_or_material_change_stales_the_3mf_artifact_of_that_part_and_a_finish_change_does_not() -> (
    None
):
    """What the 3MF of a part is written from: its mesh, name, material and colour. The record's staleness rule is
    the host's (``test_compare.py``: an `export.3mf` family goes stale on a geometry, material or appearance
    change); here, the bytes it compares follow: another part's package stays as it was, and the writer has no finish
    to write, so a finish change can't reach it."""
    other = cube("PETG", "#336699", "TST-0002")
    before = cube("PETG", "#336699")

    assert cube("PETG", "#336698") != before
    assert cube("PLA", "#336699") != before
    assert cube("PETG", "#336699") == before
    assert cube("PETG", "#336698", "TST-0002") != other
    assert cube("PETG", "#336699", "TST-0002") == other
    assert set(inspect.signature(threemf.dumps).parameters) == {
        "vertices",
        "triangles",
        "name",
        "material",
        "color",
        "transform",  # the print orientation (M3.20a), which places the build item and is no finish
    }


def test_the_mesh_the_writer_wrote_is_read_back() -> None:
    model = threemf.read(cube())
    (obj,) = model.objects

    assert (model.unit, obj.id, obj.name, model.metadata) == (
        "millimeter",
        1,
        "TST-0001",
        {"benchhand:material": "PETG"},
    )
    assert obj.vertices == CUBE_VERTICES
    assert obj.triangles == CUBE_TRIANGLES
    assert [(item.objectid, item.transform) for item in model.build] == [(1, None)]


def _with_extra(data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            target.writestr(info, source.read(info.filename))
        target.writestr("extra.txt", b"x")
    return out.getvalue()


@functools.cache
def _structure_cases() -> dict[str, tuple[bytes, str]]:
    """A package that breaks the structure, and the sentence the reader refuses it with."""
    package = cube()
    model = model_text(package)
    duplicate = model[model.index("<object ") : model.index("</resources>")]
    return {
        "build item names a missing object": (
            with_model(package, '<item objectid="1"', '<item objectid="7"'),
            "a build item names an object the model doesn't have",
        ),
        "triangle index past the vertices": (
            with_model(package, 'v2="2" v3="1"', 'v2="2" v3="99"', 1),
            "object 1 has a triangle that names a vertex it doesn't have",
        ),
        "unit is inch": (
            with_model(package, "millimeter", "inch"),
            "the model's unit is inch, not millimeter",
        ),
        "duplicate object id": (
            with_model(package, "</resources>", duplicate + "</resources>"),
            "a resource id is used twice",
        ),
        "object id zero": (
            with_model(
                with_model(package, '<object id="1"', '<object id="0"'), 'objectid="1"', 'objectid="0"'
            ),
            "an object id is 0, outside 1 to 2147483647",
        ),
        "object id past the resource range": (
            with_model(
                with_model(package, '<object id="1"', '<object id="2147483648"'),
                'objectid="1"',
                'objectid="2147483648"',
            ),
            "an object id is 2147483648, outside 1 to 2147483647",
        ),
        "required extension": (
            with_model(package, "<model ", '<model requiredextensions="benchhand" ', 1),
            "the model requires extensions 'benchhand'",
        ),
        "model is not XML": (
            repack(package, **{"3D__3dmodel.model": b"not xml"}),
            "3D/3dmodel.model isn't XML",
        ),
        "model has a document type declaration": (
            repack(
                package,
                **{"3D__3dmodel.model": b'<!DOCTYPE model [<!ENTITY a "b">]>' + entries(package)[MODEL]},
            ),
            "3D/3dmodel.model holds a document type declaration",
        ),
        "content types lack the model": (
            repack(
                package,
                **{
                    "[Content_Types].xml": b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
                },
            ),
            r"\[Content_Types\].xml doesn't give the model its content type",
        ),
        "relationships lack the model": (
            repack(
                package,
                **{
                    "_rels__.rels": b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>'
                },
            ),
            "_rels/.rels doesn't relate the package to the model",
        ),
        "extra entry": (_with_extra(package), "the package holds .* and a part's holds exactly"),
        "not a zip": (b"PK nothing", "the package isn't a zip archive"),
    }


@pytest.mark.parametrize("label", list(_structure_cases()))
def test_a_package_that_breaks_the_structure_is_refused(label: str) -> None:
    data, message = _structure_cases()[label]

    with pytest.raises(threemf.ThreeMFError, match=message):
        threemf.read(data)


def test_a_group_that_reuses_an_object_id_is_refused() -> None:
    package = cube("PETG", "#FF0000")
    collided = with_model(
        with_model(package, '<basematerials id="1"', '<basematerials id="2"'), 'pid="1"', 'pid="2"'
    )

    with pytest.raises(threemf.ThreeMFError, match="a resource id is used twice"):
        threemf.read(collided)


def test_two_groups_with_the_same_id_are_refused() -> None:
    package = cube("PETG", "#FF0000")
    model = model_text(package)
    group = model[model.index("<basematerials ") : model.index("</basematerials>") + len("</basematerials>")]

    with pytest.raises(threemf.ThreeMFError, match="two basematerials groups have the id 1"):
        threemf.read(with_model(package, group, group + group))


@pytest.mark.parametrize("bad", ["0", "2147483648"])
def test_a_group_id_outside_the_resource_range_is_refused(bad: str) -> None:
    package = cube("PETG", "#FF0000")
    moved = with_model(
        with_model(package, '<basematerials id="1"', f'<basematerials id="{bad}"'), 'pid="1"', f'pid="{bad}"'
    )

    with pytest.raises(threemf.ThreeMFError):
        threemf.read(moved)


def test_a_coloured_package_with_distinct_ids_still_reads() -> None:
    (obj,) = threemf.read(cube("PETG", "#FF0000")).objects

    assert (obj.id, obj.color) == (2, "#FF0000FF")


def _probe(package: bytes, tmp_path: Path) -> dict[str, dict]:
    target = tmp_path / "part.3mf"
    target.write_bytes(package)
    done = subprocess.run(
        ["uv", "run", "--quiet", "--script", str(FIXTURES / "threemf_probe.py"), str(target)],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout)


@pytest.fixture(params=["plain", "coloured"])
def report(request: pytest.FixtureRequest, tmp_path: Path) -> dict[str, dict]:
    """The probe's report on a package without a colour, and on one with a basematerials group."""
    package = cube() if request.param == "plain" else cube("PETG", "#1A2B3C")
    return _probe(package, tmp_path)


def test_trimesh_reads_one_closed_millimetre_object_at_the_identity(report: dict[str, dict]) -> None:
    assert report["trimesh"] == {
        "units": "millimeter",
        "geometries": 1,
        "transform": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        "watertight": True,
        "winding_consistent": True,
        "volume_mm3": 1000.0,
    }


def test_every_xml_part_validates_against_the_3mf_consortium_schemas(report: dict[str, dict]) -> None:
    assert report["schema"] == {"[Content_Types].xml": [], "_rels/.rels": [], "3D/3dmodel.model": []}


def test_lib3mf_reads_it_in_strict_mode_where_a_wheel_exists(report: dict[str, dict]) -> None:
    lib3mf = report["lib3mf"]
    if lib3mf.get("skipped"):
        pytest.skip(lib3mf["skipped"])
    assert lib3mf == {"warnings": 0, "meshes": 1, "vertices": 8, "triangles": 12}


def test_the_schemas_refuse_a_package_this_writer_does_not_write(tmp_path: Path) -> None:
    """The schema check can fail: a model whose unit is not a 3MF unit has errors, so the empty error lists above
    aren't what an unchecked file would give."""
    report = _probe(with_model(cube(), "millimeter", "furlong"), tmp_path)

    assert report["schema"]["3D/3dmodel.model"] != []
    assert report["lib3mf"].get("skipped") or report["lib3mf"].get("refused")


QUARTER_TURN_ABOUT_Z = [0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
"""A row vector times this turns x into y: the 3MF form of a quarter turn about z (M3.20a)."""


def test_a_transform_places_the_build_item_and_reads_back_as_written() -> None:
    placed = threemf.dumps(CUBE_VERTICES, CUBE_TRIANGLES, name="TST-0001", transform=QUARTER_TURN_ABOUT_Z)
    assert [each.transform for each in threemf.read(placed).build] == [
        "0.000000 1.000000 0.000000 -1.000000 0.000000 0.000000 0.000000 0.000000 1.000000 0.000000 0.000000 0.000000"
    ]
    assert [each.transform for each in threemf.read(cube()).build] == [None]
    with pytest.raises(threemf.ThreeMFError, match="a transform has 9 numbers, not 12"):
        threemf.dumps(CUBE_VERTICES, CUBE_TRIANGLES, name="TST-0001", transform=QUARTER_TURN_ABOUT_Z[:9])


def test_a_placed_package_validates_and_the_other_readers_place_it_as_written(tmp_path: Path) -> None:
    report = _probe(
        threemf.dumps(CUBE_VERTICES, CUBE_TRIANGLES, name="TST-0001", transform=QUARTER_TURN_ABOUT_Z),
        tmp_path,
    )
    assert report["schema"] == {"[Content_Types].xml": [], "_rels/.rels": [], "3D/3dmodel.model": []}
    assert report["trimesh"]["transform"] == [[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    if not report["lib3mf"].get("skipped"):
        assert report["lib3mf"] == {"warnings": 0, "meshes": 1, "vertices": 8, "triangles": 12}
