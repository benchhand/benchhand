# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The common/quantity contract: the one quantity type and its unit table (spec 005, plan Contracts 1;
FR-049 to FR-051, FR-059, FR-061; SC-010, SC-014)."""

from __future__ import annotations

import copy
import json
import posixpath
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_calls, ajv_verdicts
from benchhand_contracts import violations

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_SHARED = REPO_ROOT / "ui/shared"
PACKAGE = REPO_ROOT / "packages/benchhand-contracts/src/benchhand_contracts"
SCHEMAS = PACKAGE / "schemas"
EXAMPLES = PACKAGE / "examples"
QUANTITY = json.loads((SCHEMAS / "common/quantity.schema.json").read_text())
X_UNITS: dict[str, Any] = QUANTITY["$defs"]["units"]["x-units"]
RECORD_COMMON_ID = "https://benchhand.dev/contracts/record/common.schema.json"
QUANTITY_SHAPE = {"value", "lower", "upper", "units"}


def test_the_units_values_are_the_x_units_keys() -> None:
    assert sorted(QUANTITY["$defs"]["units"]["enum"]) == sorted(X_UNITS["units"])
    assert len(X_UNITS["units"]) == 40


def test_every_unit_has_a_listed_dimension_and_a_positive_factor() -> None:
    dimensions = set(QUANTITY["$defs"]["dimension"]["enum"])
    for unit, entry in X_UNITS["units"].items():
        assert entry["dimension"] in dimensions, unit
        assert entry["factor"] > 0, unit
        assert set(entry) <= {"dimension", "factor", "offset"}, unit
    assert [unit for unit, entry in X_UNITS["units"].items() if "offset" in entry] == ["deg_C"]


def test_every_dimension_has_exactly_one_canonical_unit_of_factor_one() -> None:
    dimensions = QUANTITY["$defs"]["dimension"]["enum"]
    assert len(dimensions) == 22
    assert sorted(X_UNITS["canonical"]) == sorted(dimensions)
    for dimension, unit in X_UNITS["canonical"].items():
        entry = X_UNITS["units"][unit]
        assert entry == {"dimension": dimension, "factor": 1}, dimension


ALIAS_CASES: list[tuple[str, Any, bool]] = [
    ("quantity", {"value": 3, "units": "mm"}, True),
    ("quantity", {"lower": 20, "upper": 60, "units": "deg_C"}, True),
    ("quantity", {"value": 3, "units": "furlong"}, False),
    ("quantity", {"value": 3, "lower": 1, "upper": 4, "units": "mm"}, False),
    ("units", "N_m", True),
    ("units", "Nm", False),
]
"""record/common's two aliases, with an instance and whether it is valid; both validators must agree."""


@pytest.mark.parametrize(("name", "instance", "valid"), ALIAS_CASES)
def test_record_common_aliases_validate_as_common_quantity(name: str, instance: Any, valid: bool) -> None:
    assert (violations(f"{RECORD_COMMON_ID}#/$defs/{name}", instance) == []) is valid


@pytest.mark.skipif(
    shutil.which("node") is None or not (UI_SHARED / "node_modules/ajv").is_dir(),
    reason="needs node and `pnpm install` in ui/",
)
def test_record_common_aliases_give_the_same_verdicts_in_ajv() -> None:
    """The generated record/common Ajv validators for the aliases agree with the Python validator."""
    module = UI_SHARED / "contracts/record/common.validate.js"
    calls = [(module, f"validate{name}", instance) for name, instance, _ in ALIAS_CASES]
    assert ajv_calls(calls) == [valid for _, _, valid in ALIAS_CASES]


PART_ID = "https://benchhand.dev/contracts/record/part.schema.json"


def _part_with_thickness(units: str) -> dict[str, Any]:
    """A part that validated before `x-dimension` was applied: its purchased operation has a thickness of 2, in
    `units`."""
    source = {
        "kind": "datasheet",
        "reference": "Beneri DIN 471 datasheet",
        "revision": "undated, retrieved 2026-10-27",
        "url": "https://www.beneri.com/files/schedetecniche/7f91c971879a15a58dd911afa79f2fba.pdf",
        "accessed": "2026-10-27",
    }

    def known(value: Any) -> dict[str, Any]:
        return {"status": "known", "value": value, "sources": [source], "basis": "measured"}

    cases = json.loads((EXAMPLES / "record/part.examples.json").read_text())["cases"]
    part = copy.deepcopy(cases[0]["valid"][1])
    purchase = {
        "identity": known("M3 A2 washer"),
        "specification": known("DIN 125"),
        "ratings": known("none"),
        "thickness": known({"value": 2, "units": units}),
    }
    part["intent"]["route"].append({"id": "buy_washer", "kind": "purchased", "purchase": purchase})
    return part


@pytest.mark.skipif(
    shutil.which("node") is None or not (UI_SHARED / "node_modules/ajv").is_dir(),
    reason="needs node and `pnpm install` in ui/",
)
def test_a_thickness_in_newtons_is_one_finding_in_python_and_valid_in_ajv() -> None:
    """FR-086, critique C1: the Python validator is the authority for `x-dimension`. The generated Ajv validator
    registers it as an annotation, so a part whose thickness is in N, which validated before the keyword, is still
    valid there."""
    in_newtons, in_mm = _part_with_thickness("N"), _part_with_thickness("mm")
    python = [
        [(found.pointer, found.schema_path.rpartition("/")[2]) for found in violations(PART_ID, part)]
        for part in (in_newtons, in_mm)
    ]
    assert python == [[("/intent/route/2/purchase/thickness", "x-dimension")], []]
    module = UI_SHARED / "contracts/record/part.validate.js"
    assert ajv_verdicts(module, [in_newtons, in_mm]) == [True, True]


@pytest.mark.parametrize(
    "fixture",
    sorted((EXAMPLES / "record").glob("*.examples.json")),
    ids=lambda path: path.name,
)
def test_record_conformance_fixtures_still_hold(fixture: Path) -> None:
    """The record examples and their mutations keep their verdict through the record service's validator."""
    for case in json.loads(fixture.read_text())["cases"]:
        for instance in case["valid"]:
            assert violations(case["schema_id"], instance) == [], case["schema_id"]
        for invalid in case["invalid"]:
            assert violations(case["schema_id"], invalid["instance"]), (
                case["schema_id"],
                invalid["mutation"],
            )


def _quantity_copies(node: Any, pointer: str) -> Iterator[str]:
    """Pointers of each schema below ``node`` that restates the unit list or the quantity object."""
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield from _quantity_copies(item, f"{pointer}/{index}")
        return
    if not isinstance(node, dict):
        return
    if isinstance(node.get("enum"), list) and set(node["enum"]) == set(X_UNITS["units"]):
        yield pointer
    if QUANTITY_SHAPE <= set(node.get("properties", {})):
        yield pointer
    for key, value in node.items():
        yield from _quantity_copies(value, f"{pointer}/{key}")


def test_quantity_and_units_are_defined_only_in_common_quantity() -> None:
    """SC-014: no published schema outside common/quantity defines either, apart from record/common's
    two bare-$ref aliases."""
    found = []
    for path in sorted(SCHEMAS.rglob("*.schema.json")):
        rel_path = path.relative_to(SCHEMAS).as_posix()
        if rel_path == "common/quantity.schema.json":
            continue
        schema = json.loads(path.read_text())
        definitions = schema.get("$defs", {})
        found += [f"{rel_path}{pointer}" for pointer in _quantity_copies(schema, "")]
        found += [f"{rel_path}#/$defs/{name}" for name in ("quantity", "units") if name in definitions]
    assert found == [
        "record/common.schema.json#/$defs/quantity",
        "record/common.schema.json#/$defs/units",
    ]
    definitions = json.loads((SCHEMAS / "record/common.schema.json").read_text())["$defs"]
    assert definitions["quantity"] == {"$ref": "../common/quantity.schema.json#/$defs/quantity"}
    assert definitions["units"] == {"$ref": "../common/quantity.schema.json#/$defs/units"}


# --- x-dimension: each quantity property declares its dimension (spec 005 B2; FR-053, FR-058; 005-Q3) ------

DIMENSIONS = frozenset(QUANTITY["$defs"]["dimension"]["enum"])
PUBLISHED = {
    path.relative_to(SCHEMAS).as_posix(): json.loads(path.read_text()) for path in SCHEMAS.rglob("*.json")
}
QUANTITY_TARGETS = frozenset(
    {
        "common/quantity.schema.json#/$defs/quantity",
        "record/common.schema.json#/$defs/quantity",
        "record/common.schema.json#/$defs/quantity_fact",
    }
)
"""The quantity, record/common's alias of it, and the fact that holds one."""

UNSWEPT = frozenset({"if", "then", "else", "not", "dependentSchemas", "examples", "default", "const", "enum"})
"""Keywords whose subschemas narrow a property declared elsewhere, or that hold data, not schemas."""

QUANTITY_PROPERTIES = {
    "record/common.schema.json": 5,
    "record/part.schema.json": 14,
    "record/product.schema.json": 7,
    "record/manufacturing-capabilities.schema.json": 20,
    "record/annotations.schema.json": 2,
    "record/assembly.schema.json": 7,
    "record/interfaces.schema.json": 10,
    "record/manufacturing-guideline.schema.json": 4,
    "record/manufacturing-materials.schema.json": 2,
    "record/manufacturing-selection.schema.json": 4,
    "record/requirements.schema.json": 1,
    "record/selection-assessment.schema.json": 1,
    "project/assembly.schema.json": 9,
    "project/part.schema.json": 1,
}
"""The twelve record contracts and the two project contracts that hold a quantity, and how many quantity properties
each declares, a list of quantities or of loads counted once, on its items. Seven of project/assembly's nine are the
operation's, as record/assembly's are: a step's engagement, torque and duration, a tool's reach, the edge distance's
distance, and the cure's time and temperature. The other two are a motion case's duration and a payload's mass.
project/part's one is the part's declared mass."""

LOAD = "record/common.schema.json#/$defs/load"
"""record/common's load: several quantities, each declaring its own dimension."""


def _target(ref: str, file: str) -> str:
    """The `<file>#<pointer>` that `ref`, written in `file`, names."""
    path, _, pointer = ref.partition("#")
    if path:
        file = posixpath.normpath(posixpath.join(posixpath.dirname(file), path))
    return f"{file}#{pointer}"


def _resolve(target: str) -> Any:
    file, _, pointer = target.partition("#")
    node = PUBLISHED[file]
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        node = node[int(key)] if isinstance(node, list) else node[key]
    return node


def _holds_quantity(schema: Any, file: str, seen: frozenset[str] = frozenset()) -> bool:
    """Whether `schema` is a quantity or a fact of one: a `$ref` to one of QUANTITY_TARGETS or to a definition
    that narrows one, itself or in an `allOf`, `anyOf` or `oneOf` branch."""
    if not isinstance(schema, dict):
        return False
    if "$ref" in schema:
        target = _target(schema["$ref"], file)
        if target in QUANTITY_TARGETS:
            return True
        if target not in seen and _is_quantity_definition(
            _resolve(target), target.partition("#")[0], seen | {target}
        ):
            return True
    return any(
        _holds_quantity(branch, file, seen)
        for key in ("allOf", "anyOf", "oneOf")
        for branch in schema.get(key, [])
    )


def _is_quantity_definition(schema: Any, file: str, seen: frozenset[str] = frozenset()) -> bool:
    """A definition that holds a quantity, or narrows one: a qty_* definition pins the units of a quantity, and a
    fact_* definition narrows a fact's known value to one."""
    if _holds_quantity(schema, file, seen):
        return True
    units = schema.get("properties", {}).get("units", {}).get("enum")
    if isinstance(units, list) and set(units) <= set(X_UNITS["units"]):
        return True
    return _holds_quantity(schema.get("then", {}).get("properties", {}).get("value"), file, seen)


def _swept(node: Any, pointer: str, file: str) -> Iterator[tuple[str, Any]]:
    """(pointer, schema) of each property below `node` and their subschemas, outside conditionals and outside the
    quantity definitions themselves."""
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield from _swept(item, f"{pointer}/{index}", file)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key not in UNSWEPT and not key.startswith("x-"):
                yield from _swept_keyword(key, value, pointer, file)


def _swept_keyword(key: str, value: Any, pointer: str, file: str) -> Iterator[tuple[str, Any]]:
    if key == "$defs":
        for name, definition in value.items():
            if f"{file}#/$defs/{name}" not in QUANTITY_TARGETS and not _is_quantity_definition(
                definition, file
            ):
                yield from _swept(definition, f"{pointer}/$defs/{name}", file)
    elif key == "properties" and isinstance(value, dict):
        for name, schema in value.items():
            yield f"{pointer}/properties/{name}", schema
            yield from _swept(schema, f"{pointer}/properties/{name}", file)
    else:
        yield from _swept(value, f"{pointer}/{key}", file)


def _holds_quantity_or_load(schema: Any, file: str) -> bool:
    if isinstance(schema, dict) and "$ref" in schema and _target(schema["$ref"], file) == LOAD:
        return True
    return _holds_quantity(schema, file)


def _lists(schema: Any) -> Iterator[tuple[str, Any]]:
    """(pointer suffix, items) of the list `schema` is, and of each list among its `oneOf` or `anyOf` branches,
    as `use_case.loads`, a list of loads or an open fact, is."""
    if not isinstance(schema, dict):
        return
    if isinstance(schema.get("items"), dict):
        yield "/items", schema["items"]
    for key in ("oneOf", "anyOf"):
        for index, branch in enumerate(schema.get(key, [])):
            if isinstance(branch, dict) and isinstance(branch.get("items"), dict):
                yield f"/{key}/{index}/items", branch["items"]


def _quantity_properties(file: str) -> list[tuple[str, Any]]:
    """Each property of `file` that holds a quantity or a load, or a list of them, with its declared
    `x-dimension` (None when it declares none). A list declares it on its items."""
    found = []
    for pointer, schema in _swept(PUBLISHED[file], "", file):
        if _holds_quantity_or_load(schema, file):
            found.append((pointer, schema.get("x-dimension")))
            continue
        for suffix, items in _lists(schema):
            if _holds_quantity_or_load(items, file):
                found.append((f"{pointer}{suffix}", items.get("x-dimension")))
    return found


def _declarations(node: Any, pointer: str) -> Iterator[tuple[str, Any]]:
    """(pointer, value) of every `x-dimension` below `node`."""
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield from _declarations(item, f"{pointer}/{index}")
    elif isinstance(node, dict):
        if "x-dimension" in node:
            yield pointer, node["x-dimension"]
        for key, value in node.items():
            yield from _declarations(value, f"{pointer}/{key}")


def test_x_dimension_on_every_quantity_property_of_the_contracts_that_hold_one() -> None:
    """FR-053: each field that takes a quantity declares the dimension it expects, so 0 lack it."""
    found = {file: _quantity_properties(file) for file in QUANTITY_PROPERTIES}
    assert [
        f"{file}#{pointer}" for file, rows in found.items() for pointer, value in rows if value is None
    ] == []
    assert {file: len(rows) for file, rows in found.items()} == QUANTITY_PROPERTIES


def test_x_dimension_sits_only_on_a_quantity_property() -> None:
    """No contract declares `x-dimension` anywhere else, the fourteen contracts' quantity definitions included."""
    declared = {
        f"{file}#{pointer}" for file, schema in PUBLISHED.items() for pointer, _ in _declarations(schema, "")
    }
    expected = {
        f"{file}#{pointer}" for file in QUANTITY_PROPERTIES for pointer, _ in _quantity_properties(file)
    }
    assert declared == expected


def test_x_dimension_is_a_listed_dimension_a_list_of_them_or_any() -> None:
    for file, schema in PUBLISHED.items():
        for pointer, value in _declarations(schema, ""):
            where = f"{file}#{pointer}"
            if isinstance(value, str):
                assert value == "any" or value in DIMENSIONS, where
            else:
                assert isinstance(value, list), where
                assert value, where
                assert len(set(value)) == len(value), where
                assert set(value) <= DIMENSIONS, where


def _pinned_units(schema: Any, file: str) -> set[str]:
    """The units a qty_* definition behind `schema` pins, followed through `$ref`, branches and a fact's
    `then`; empty when none does."""
    if not isinstance(schema, dict):
        return set()
    units = set(schema.get("properties", {}).get("units", {}).get("enum", []))
    nested = [*(schema.get(key, []) for key in ("allOf", "anyOf", "oneOf"))]
    for branch in [item for group in nested for item in group] + [
        schema.get("then", {}).get("properties", {}).get("value")
    ]:
        units |= _pinned_units(branch, file)
    if "$ref" in schema:
        target = _target(schema["$ref"], file)
        if target not in QUANTITY_TARGETS:
            units |= _pinned_units(_resolve(target), target.partition("#")[0])
    return units


def test_x_dimension_holds_the_dimension_of_each_unit_a_property_pins() -> None:
    """Where a qty_* definition pins a property's units, as manufacturing-capabilities' parameters do, each
    pinned unit is of a declared dimension."""
    checked = []
    for file in QUANTITY_PROPERTIES:
        for pointer, value in _quantity_properties(file):
            units = _pinned_units(_resolve(f"{file}#{pointer}"), file)
            if units:
                dimensions = {X_UNITS["units"][unit]["dimension"] for unit in units}
                assert dimensions <= set([value] if isinstance(value, str) else value), (file, pointer, value)
                checked.append(pointer)
    assert len(checked) == 14


def _declared(file: str, pointer: str) -> set[str]:
    value = _resolve(f"{file}#{pointer}")["x-dimension"]
    return {value} if isinstance(value, str) else set(value)


WIDER_THAN_A_LENGTH = {
    # A shrinkage allowance (part.tsp purpose shrinkage) is commonly a fraction of the dimension.
    "shrinkage-allowance-in-percent": (
        "record/part.schema.json",
        "/$defs/allowance/properties/amount",
        {"value": 0.5, "units": "percent"},
    ),
    # A bed-contact calibration (the oracle's min_bed_contact_area, in mm2) is scoped by an area.
    "calibration-scope-size-in-mm2": (
        "record/manufacturing-capabilities.schema.json",
        "/$defs/calibration/properties/scope/properties/size",
        {"value": 20, "units": "mm2"},
    ),
}


@pytest.mark.parametrize(
    ("file", "pointer", "quantity"), WIDER_THAN_A_LENGTH.values(), ids=WIDER_THAN_A_LENGTH.keys()
)
def test_x_dimension_allows_a_quantity_that_validates_today(file: str, pointer: str, quantity: Any) -> None:
    """A ratio allowance and an area scope validate as quantities, so the declaration lists their dimension and
    the record service's validator (bead bhn-gi0j) won't refuse them; a length still fits."""
    assert violations(f"{RECORD_COMMON_ID}#/$defs/quantity", quantity) == []
    assert {X_UNITS["units"][quantity["units"]]["dimension"], "length"} <= _declared(file, pointer)


def test_x_dimension_of_the_infill_percentage_is_ratio() -> None:
    """FR-069: an FDM operation's infill percentage, and a modifier's, is a single-value quantity of dimension ratio."""
    found = dict(_quantity_properties("record/part.schema.json"))
    assert found["/$defs/infill/properties/percentage"] == "ratio"


def test_x_dimension_sweep_fails_on_a_list_of_loads_without_items_x_dimension() -> None:
    """use_case.loads, a list of record/common loads, declares x-dimension on its items like a list of
    quantities does."""
    found = dict(_quantity_properties("record/product.schema.json"))
    assert found["/$defs/use_case/properties/loads/oneOf/0/items"] == "any"


UNIT_SUFFIX = re.compile(r"_(mm|mm3|um|deg|rad|n|pct)$")
"""FR-058's unit suffixes, and `_um` of drawing's `limit_um`."""

UNIT_SUFFIXED_FIELDS: dict[str, Any] = {
    "assembly.schema.json#/$defs/coupling/oneOf/1/properties/phase_deg": {"type": "number"},
    "assembly.schema.json#/$defs/profile/properties/period_deg": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 360,
    },
    "assembly.schema.json#/$defs/mechanism/properties/origin_mm": {
        "$ref": "common.schema.json#/$defs/vector"
    },
    "assembly.schema.json#/$defs/mechanism/properties/crank_radius_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 1000,
    },
    "assembly.schema.json#/$defs/mechanism/properties/rod_length_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 1000,
    },
    "assembly.schema.json#/$defs/mechanism/properties/phase_deg": {"type": "number"},
    "assembly.schema.json#/$defs/placement/properties/translation_mm": {
        "$ref": "common.schema.json#/$defs/vector"
    },
    "assembly.schema.json#/$defs/placement/properties/rotation/properties/angle_deg": {"type": "number"},
    "assembly.schema.json#/$defs/assembly_drawing/properties/explode/items/properties/offset_mm": {
        "$ref": "common.schema.json#/$defs/vector"
    },
    "drawing.schema.json#/$defs/tolerance/oneOf/1/properties/deviation_mm": {
        "type": "array",
        "minItems": 2,
        "maxItems": 2,
        "items": {"type": "number", "minimum": -10, "maximum": 10},
    },
    "drawing.schema.json#/$defs/tolerance_policy/oneOf/1/properties/linear_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 5,
    },
    "drawing.schema.json#/$defs/tolerance_policy/oneOf/1/properties/angular_deg": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 10,
    },
    "drawing.schema.json#/$defs/feature_intent/properties/profile_tolerance_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 5,
    },
    "drawing.schema.json#/$defs/texture_requirement/properties/limit_um": {
        "type": "number",
        "minimum": 0.01,
        "maximum": 500,
    },
    "drawing.schema.json#/$defs/geometric_tolerance/properties/zone_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 10,
    },
    "drawing.schema.json#/$defs/fit/properties/engagement_length_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
    },
    "drawing.schema.json#/$defs/heat_set/properties/hole_diameter_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 100,
    },
    "drawing.schema.json#/$defs/heat_set/properties/hole_deviation_mm": {
        "type": "array",
        "minItems": 2,
        "maxItems": 2,
        "items": {"type": "number"},
    },
    "drawing.schema.json#/$defs/heat_set/properties/min_depth_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 100,
    },
    "drawing.schema.json#/$defs/heat_set/properties/engagement_length_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
    },
    "interfaces.schema.json#/properties/interfaces/items/properties/min_clearance_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 5,
    },
    "interfaces.schema.json#/properties/interfaces/items/properties/margin_mm": {
        "type": "number",
        "minimum": 0,
        "maximum": 1,
    },
    "interfaces.schema.json#/$defs/functional/properties/print_in_place/items/properties/break_free/properties/force_n": {
        "type": "number",
        "exclusiveMinimum": 0,
    },
    "part.schema.json#/properties/manufacture/properties/volume_abs_tolerance_mm3": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 1000,
    },
    "part.schema.json#/properties/manufacture/properties/mesh/properties/linear_deflection_mm": {
        "type": "number",
        "minimum": 0.001,
        "maximum": 1,
    },
    "part.schema.json#/properties/manufacture/properties/mesh/properties/angular_deflection_rad": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 3.141592653589793,
    },
    "part.schema.json#/$defs/orientation/properties/rotation/oneOf/1/properties/angle_deg": {
        "type": "number"
    },
    "product.schema.json#/properties/build_volume/properties/x_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 2000,
    },
    "product.schema.json#/properties/build_volume/properties/y_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 2000,
    },
    "product.schema.json#/properties/build_volume/properties/z_mm": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 2000,
    },
    "product.schema.json#/properties/build_volume/properties/margin_mm": {
        "type": "number",
        "minimum": 0,
        "maximum": 1000,
    },
    "product.schema.json#/properties/design/properties/clearance_margin_mm": {
        "type": "number",
        "minimum": 0,
        "maximum": 1,
    },
    "product.schema.json#/properties/manufacturing/properties/min_wall_mm": {
        "type": "object",
        "additionalProperties": False,
        "minProperties": 1,
        "properties": {
            "fdm": {"type": "number", "minimum": 0.2, "maximum": 25},
            "cnc": {"type": "number", "minimum": 0.2, "maximum": 25},
        },
    },
    "product.schema.json#/$defs/fea/properties/fast_band_pct": {
        "type": "number",
        "exclusiveMinimum": 0,
        "maximum": 50,
    },
    "product.schema.json#/$defs/fdm_profile/properties/overhang_deg": {
        "oneOf": [
            {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 90},
            {"type": "string", "enum": ["calibrated", "off"]},
        ]
    },
    "product.schema.json#/$defs/fdm_profile/properties/bridge_mm": {"$ref": "#/$defs/limit"},
    "product.schema.json#/$defs/fdm_profile/properties/min_wall_mm": {"$ref": "#/$defs/limit"},
    "product.schema.json#/$defs/fdm_profile/properties/min_feature_mm": {"$ref": "#/$defs/limit"},
    "product.schema.json#/$defs/fdm_profile/properties/pip_clearance_mm": {
        "type": "object",
        "additionalProperties": False,
        "required": ["xy", "z"],
        "properties": {"xy": {"$ref": "#/$defs/clearance"}, "z": {"$ref": "#/$defs/clearance"}},
    },
}
"""SC-013: every unit-suffixed field of the record contracts, by location, with its validation keywords."""

PART_BUILD_UNIT_SUFFIXED_FIELDS: dict[str, Any] = {
    "part-build.schema.json#/$defs/PartBuildMetrics/properties/volume_mm3": {"type": "number", "minimum": 0},
    "part-build.schema.json#/$defs/PartBuildMetrics/properties/bounds_mm": {
        "type": "object",
        "additionalProperties": False,
        "required": ["min", "max"],
        "properties": {
            "min": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
            "max": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
        },
    },
    "part-build.schema.json#/$defs/PartBuildSolid/properties/bounds_mm": {
        "type": "array",
        "minItems": 6,
        "maxItems": 6,
        "items": {"type": "number"},
    },
}
"""The kernel measurements of spec 016's build record, a contract outside the ten spec 005 changes, so FR-058's
quantity rule doesn't reach it: its data model names them `volume_mm3` and `bounds_mm`, as the kernel measures them,
and each solid's box (record/part-build 0.3.0) is `bounds_mm` too, six numbers. They are pinned here so the sweep
still fails on any other new unit-suffixed field."""


def _validation_keywords(node: Any) -> Any:
    """`node` without its annotations: a field's shape."""
    if isinstance(node, dict):
        return {
            key: _validation_keywords(value)
            for key, value in node.items()
            if key not in {"description", "title", "examples", "default"} and not key.startswith("x-")
        }
    if isinstance(node, list):
        return [_validation_keywords(item) for item in node]
    return node


def test_x_dimension_sweep_finds_no_new_or_changed_unit_suffixed_field() -> None:
    """SC-013 and FR-058: the 34 unit-suffixed names keep their shape, take no `x-dimension`, and no new one
    exists; a new field takes the quantity type."""
    found = {
        f"{file.removeprefix('record/')}#{pointer}": _validation_keywords(schema)
        for file, document in PUBLISHED.items()
        if file.startswith("record/")
        for pointer, schema in _swept(document, "", file)
        if UNIT_SUFFIX.search(pointer.rsplit("/", 1)[1])
    }
    assert found == UNIT_SUFFIXED_FIELDS | PART_BUILD_UNIT_SUFFIXED_FIELDS
    assert len({pointer.rsplit("/", 1)[1] for pointer in UNIT_SUFFIXED_FIELDS}) == 34
    declared = {
        f"{file}#{pointer}" for file, schema in PUBLISHED.items() for pointer, _ in _declarations(schema, "")
    }
    assert not {pointer for pointer in declared if UNIT_SUFFIX.search(pointer.rsplit("/", 1)[1])}


UNIT_NAME = re.compile(
    "_(?:" + "|".join(sorted(map(re.escape, X_UNITS["units"]), key=len, reverse=True)) + ")$", re.IGNORECASE
)
"""A name ending in `_<unit>` for any unit spelling of common/quantity's units list, such as `_kg`."""

DATA_KEYWORDS = frozenset({"examples", "default", "const", "enum"})
"""Keywords that hold data, not schemas."""
SAME_OBJECT = frozenset({"allOf", "anyOf", "oneOf", "if", "then", "else", "not"})
"""Keywords whose subschemas apply to the object that holds them."""
CONDITIONAL = frozenset({"if", "then", "else", "not", "dependentSchemas"})
"""Keywords whose subschemas narrow a property declared elsewhere."""
SCHEMA_MAPS = frozenset({"properties", "patternProperties", "$defs", "dependentSchemas"})
"""Keywords that map a name to a subschema."""


def _declared_properties(
    node: Any, pointer: str, siblings: frozenset[str] = frozenset(), conditional: bool = False
) -> Iterator[tuple[str, bool]]:
    """(pointer, constraint) of every property declared below `node`, in every subschema: conditionals and
    combinators, items, `$defs` and the quantity definitions too. A declaration under a conditional is a
    constraint when an ordinary `properties` of the object that holds the conditional declares the same name;
    any other declaration names a field."""
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield from _declared_properties(item, f"{pointer}/{index}", siblings, conditional)
    elif isinstance(node, dict):
        if not conditional and isinstance(node.get("properties"), dict):
            siblings = frozenset(node["properties"])
        for key, value in node.items():
            if key not in DATA_KEYWORDS and not key.startswith("x-"):
                yield from _declared_under(key, value, f"{pointer}/{key}", siblings, conditional)


def _declared_under(
    key: str, value: Any, pointer: str, siblings: frozenset[str], conditional: bool
) -> Iterator[tuple[str, bool]]:
    inner = conditional or key in CONDITIONAL
    if key == "properties" and isinstance(value, dict):
        for name in value:
            yield f"{pointer}/{name}", conditional and name in siblings
    if key in SCHEMA_MAPS and isinstance(value, dict):
        kept = siblings if key == "dependentSchemas" else frozenset()
        for name, schema in value.items():
            yield from _declared_properties(schema, f"{pointer}/{name}", kept, inner)
    else:
        yield from _declared_properties(
            value, pointer, siblings if key in SAME_OBJECT else frozenset(), inner
        )


def _unit_named_fields(document: Any, pinned: set[str]) -> set[str]:
    """The pointer of each field `document` declares, outside the `pinned` pointers, that ends in a unit spelling.
    A pinned name is exempt only at its published location, so the same spelling anywhere else is a field.
    A constraint under a conditional names no field: the ordinary declaration it narrows is checked instead."""
    return {
        pointer
        for pointer, constraint in _declared_properties(document, "")
        if not constraint and UNIT_NAME.search(pointer.rsplit("/", 1)[1]) and pointer not in pinned
    }


PROJECT_UNIT_NAMED_FIELDS = {
    "project/part.schema.json": {
        "/properties/mass_target_g",
        "/properties/density_g_cm3",
        "/$defs/LoadCase/properties/exclude_mm",
        "/$defs/PartManufacture/properties/volume_abs_tolerance_mm3",
    }
}
"""The bare-number fields of project/part.toml that were named for a unit before the file held a quantity (its
declared mass). They are the file's published names, so they are exempt at their published place, as the record
contracts' 34 pinned names are; a new unit-named field there is still flagged."""


def _pinned_at(file: str) -> set[str]:
    """The pointers of the pinned unit-suffixed fields in the published `file`, such as `record/part.schema.json`."""
    name = file.removeprefix("record/")
    pinned = {
        pointer for key in UNIT_SUFFIXED_FIELDS for at, _, pointer in [key.partition("#")] if at == name
    }
    return pinned | PROJECT_UNIT_NAMED_FIELDS.get(file, set())


CONDITIONAL_FIELDS = {
    "type": "object",
    "properties": {"kind": {"type": "string"}, "length_mm": {"type": "number"}},
    "allOf": [
        {
            "if": {"properties": {"kind": {"const": "coupon"}}},
            "then": {"properties": {"mass_kg": {"type": "number"}, "length_mm": {"maximum": 10}}},
            "else": {"anyOf": [{"properties": {"load_n": {"type": "number"}}}]},
        }
    ],
    "dependentSchemas": {"kind": {"properties": {"kind": {"minLength": 1}, "span_m": {"type": "number"}}}},
    "$defs": {"plate": {"not": {"properties": {"plate_g": {"type": "number"}}}}},
}
"""A schema whose conditionals constrain two existing fields and declare four new unit-spelled ones."""


def test_the_unit_spelling_guard_finds_a_field_declared_only_under_a_conditional() -> None:
    """SC-013: a new `mass_kg` under `then` is a field; `kind` and `length_mm` under a conditional only narrow
    the fields the object declares."""
    assert _unit_named_fields(CONDITIONAL_FIELDS, {"/properties/length_mm"}) == {
        "/allOf/0/then/properties/mass_kg",
        "/allOf/0/else/anyOf/0/properties/load_n",
        "/dependentSchemas/kind/properties/span_m",
        "/$defs/plate/not/properties/plate_g",
    }
    constraints = {
        pointer for pointer, constraint in _declared_properties(CONDITIONAL_FIELDS, "") if constraint
    }
    assert constraints == {
        "/allOf/0/if/properties/kind",
        "/allOf/0/then/properties/length_mm",
        "/dependentSchemas/kind/properties/kind",
    }


def test_no_new_property_of_the_ten_record_contracts_ends_in_a_unit_spelling() -> None:
    """SC-013: beyond FR-058's suffixes, a property named for any unit of the closed list, a new `mass_kg` say,
    is a bare number in a unit's clothes; only the 34 pinned names may end in one, each at its published place."""
    pinned = {pointer.rsplit("/", 1)[1] for pointer in UNIT_SUFFIXED_FIELDS}
    assert len(pinned) == 34
    found = {
        f"{file}#{pointer}"
        for file in QUANTITY_PROPERTIES
        for pointer in _unit_named_fields(PUBLISHED[file], _pinned_at(file))
    }
    assert found == set()


def test_a_pinned_unit_spelling_under_an_unrelated_object_is_flagged() -> None:
    """SC-013: the exemption is keyed by file and pointer. A new `rod_length_mm`, a pinned spelling, declared
    under an unrelated object's `then.properties` is a new field, not the pinned mechanism one."""
    file = "record/assembly.schema.json"
    assert "/$defs/mechanism/properties/rod_length_mm" in _pinned_at(file)
    document = copy.deepcopy(PUBLISHED[file])
    document["$defs"]["bracket"] = {
        "type": "object",
        "properties": {"kind": {"type": "string"}},
        "allOf": [
            {
                "if": {"properties": {"kind": {"const": "rod"}}},
                "then": {"properties": {"rod_length_mm": {"type": "number"}}},
            }
        ],
    }
    assert _unit_named_fields(document, _pinned_at(file)) == {
        "/$defs/bracket/allOf/0/then/properties/rod_length_mm"
    }


@pytest.mark.skipif(
    shutil.which("node") is None or not (UI_SHARED / "node_modules/ajv").is_dir(),
    reason="needs node and `pnpm install` in ui/",
)
def test_x_dimension_is_an_annotation_to_the_generated_ajv_validators() -> None:
    """FR-086: the generated TypeScript validators accept `x-dimension` and don't apply it. A calibration's
    scope thickness in N, a force, is still valid to Ajv; the record service's validator owns the rule."""
    path = "record/manufacturing-capabilities.schema.json"
    scope = PUBLISHED[path]["$defs"]["calibration"]["properties"]["scope"]["properties"]
    assert scope["thickness"]["x-dimension"] == "length"
    fixture = json.loads((EXAMPLES / "record/manufacturing-capabilities.examples.json").read_text())
    document = json.loads(json.dumps(fixture["cases"][0]["valid"][1]))
    document["profiles"][0]["calibrations"][0]["scope"]["thickness"] = {"value": 2, "units": "N"}
    module = UI_SHARED / "contracts/record/manufacturing-capabilities.validate.js"
    (verdict,) = ajv_verdicts(module, [document])
    assert verdict is True


def test_x_dimension_leaves_the_generated_typescript_types_shared() -> None:
    """The type generator compiles without `x-dimension`, so a declared quantity property keeps the shared
    QuantityFact or Quantity type instead of a numbered copy of it."""
    load = PUBLISHED["record/common.schema.json"]["$defs"]["load"]["properties"]
    assert load["duration"] == {"x-dimension": "time", "$ref": "#/$defs/quantity_fact"}
    supports = PUBLISHED["record/part.schema.json"]["$defs"]["supports"]["properties"]
    assert supports["allowance"] == {"x-dimension": "length", "$ref": "common.schema.json#/$defs/quantity"}
    common = (UI_SHARED / "contracts/record/common.ts").read_text()
    assert "  duration?: QuantityFact;\n  frequency?: QuantityFact;\n  cycles?: QuantityFact;\n" in common
    assert "  allowance?: Quantity;\n" in (UI_SHARED / "contracts/record/part.ts").read_text()
