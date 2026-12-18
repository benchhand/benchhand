# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/part.schema.json's purchase: a bought item named by identity or by a commodity designation. The cases
are prototype PR #331's test_schema_manufacturing.py purchase cases. Also an existing part's known dimension
range (prototype PR #333) and a bought part's purchased-part class (spec 006, FR-004 and FR-037). Also a bought
part's geometry facts, its dimension source and its STEP (spec 005, FR-011, FR-014, FR-015 and FR-082). Also a
part's design-parameter specs (spec 005, FR-062, FR-063 and FR-066)."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import violations

PART_VALIDATOR = Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/part.validate.js"

PURCHASE_ID = "https://benchhand.github.io/benchhand/contracts/record/part.schema.json#/$defs/purchase"
UNKNOWN = {"status": "unknown", "reason": "not recorded in this fixture"}
SOURCE = {
    "kind": "standard",
    "reference": "ISO 4762:2004",
    "revision": "2004",
    "url": "https://www.iso.org/standard/34512.html",
    "accessed": "2026-11-27",
}
SCREW = {
    "kind": "standard_designation",
    "standard": "ISO 4762",
    "size": "M4",
    "length": 20,
    "property_class": "8.8",
}
INSERT = {
    "kind": "family_designation",
    "family": "heat_set_insert",
    "thread": "M3",
    "length": 5.7,
    "outside_diameter": 4.6,
    "recommended_hole": 4.0,
}


def purchase(change: Callable[[dict[str, Any]], None] = lambda _: None) -> dict[str, Any]:
    """A purchase named by identity, with `change` applied."""
    document: dict[str, Any] = {
        "identity": {
            "status": "known",
            "value": "ISO 4762 - M4 x 20 - 8.8",
            "basis": "standard",
            "sources": [SOURCE],
        },
        "specification": UNKNOWN,
        "ratings": UNKNOWN,
    }
    change(document)
    return document


def designate(base: dict[str, Any], *, omit: str | None = None, **override: object) -> Callable[[dict], None]:
    """Replace a purchase's identity with `base`, minus `omit` and with `override` applied."""

    def change(document: dict[str, Any]) -> None:
        designation = {key: value for key, value in base.items() if key != omit} | override
        document.pop("identity")
        document["designation"] = designation

    return change


def test_a_purchase_names_its_identity() -> None:
    assert violations(PURCHASE_ID, purchase()) == []


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(designate(SCREW), id="standard-designation-only"),
        pytest.param(designate({**SCREW, "finish": "A2"}), id="standard-designation-with-finish"),
        pytest.param(designate(SCREW, length="not_applicable"), id="length-not-applicable"),
        pytest.param(designate(SCREW, standard="ISO 4762\n"), id="standard-with-block-scalar-newline"),
        pytest.param(designate(SCREW, standard="ISO 4762\r"), id="standard-with-trailing-carriage-return"),
        pytest.param(
            designate(SCREW, standard="ISO\x1c4762"), id="standard-separated-by-a-python-only-space"
        ),
        pytest.param(
            designate(SCREW, standard="ISO \ufeff4762"), id="standard-number-led-by-a-byte-order-mark"
        ),
        pytest.param(designate(INSERT), id="heat-set-insert-family-designation"),
        pytest.param(lambda document: document.update(designation=SCREW), id="identity-and-designation"),
        pytest.param(
            lambda document: document.update(
                reference_catalogue=[
                    {"vendor": "Accu", "part_number": "SSCI-M4-20-A2", "url": "https://accu.co.uk"}
                ]
            ),
            id="reference-catalogue",
        ),
    ],
)
def test_a_purchase_names_a_commodity_item_by_designation(change: Callable[[dict], None]) -> None:
    assert violations(PURCHASE_ID, purchase(change)) == []


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda document: document.pop("identity"), id="neither-identity-nor-designation"),
        pytest.param(designate(SCREW, omit="size"), id="designation-without-size"),
        pytest.param(designate(SCREW, omit="length"), id="designation-without-length"),
        pytest.param(designate(SCREW, length=0), id="screw-of-zero-length"),
        pytest.param(designate(SCREW, length=-20), id="screw-of-negative-length"),
        pytest.param(designate(SCREW, standard="ISO4762"), id="standard-without-number"),
        pytest.param(designate(SCREW, standard="ISO 4762\n\n"), id="standard-with-two-trailing-newlines"),
        pytest.param(designate(SCREW, standard="ISO 4762\nM4"), id="standard-over-two-lines"),
        pytest.param(designate(SCREW, standard="ISO \n4762"), id="standard-number-on-the-next-line"),
        pytest.param(
            designate(SCREW, standard="ISO\ufeff4762"), id="standard-separated-by-a-byte-order-mark"
        ),
        pytest.param(designate(INSERT, length=0), id="insert-of-zero-length"),
        pytest.param(designate(INSERT, length=-5.7), id="insert-of-negative-length"),
        pytest.param(designate(INSERT, outside_diameter=0), id="insert-of-zero-outside-diameter"),
        pytest.param(designate(INSERT, outside_diameter=-4.6), id="insert-of-negative-outside-diameter"),
        pytest.param(designate(INSERT, recommended_hole=0), id="insert-of-zero-hole"),
        pytest.param(designate(INSERT, recommended_hole=-4.0), id="insert-of-negative-hole"),
        pytest.param(designate(INSERT, omit="recommended_hole"), id="insert-without-hole"),
        pytest.param(designate(INSERT, kind="standard_designation"), id="insert-fields-under-standard-kind"),
        pytest.param(
            lambda document: document.update(reference_catalogue=[]), id="empty-reference-catalogue"
        ),
        pytest.param(
            lambda document: document.update(
                reference_catalogue=[{"vendor": "Accu", "url": "https://accu.co.uk"}]
            ),
            id="reference-catalogue-without-part-number",
        ),
        pytest.param(
            lambda document: document.update(
                reference_catalogue=[{"vendor": "Accu", "part_number": "SSCI-M4-20-A2", "url": "accu.co.uk"}]
            ),
            id="reference-catalogue-url-without-scheme",
        ),
    ],
)
def test_a_purchase_outside_the_designation_shapes_is_refused(change: Callable[[dict], None]) -> None:
    assert violations(PURCHASE_ID, purchase(change))


PROTOTYPE_STANDARD = re.compile(r"^(ISO|DIN|EN|ASME|ANSI|JIS)\s\S.*$")  # part.schema.json, prototype 3a7542dd
STANDARD_PARTS = ["ISO", "DIN", "ISOX", "iso"]
STANDARD_GAPS = ["", " ", "\t", "\n", "\r", "\x1c", "\x85", "\xa0", "\u2028", "\u3000", "\ufeff", "x", "  "]
STANDARD_ENDS = ["", "4762", "\n", "\r", "\u2028", "4762\n", "4762\n\n", "47\n62", "4762\r\n", "\ufeff", " "]


def _accepts_standard(text: str) -> bool:
    return violations(PURCHASE_ID, purchase(designate(SCREW, standard=text))) == []


def test_the_standard_pattern_accepts_what_the_prototype_regex_accepts() -> None:
    """The prototype's Python regex `\\s\\S.*$` reads a trailing newline and Python's own whitespace; the
    contract's ECMAScript pattern must accept exactly the same strings."""
    candidates = [
        part + gap + end for part in STANDARD_PARTS for gap in STANDARD_GAPS for end in STANDARD_ENDS
    ]
    disagreements = [
        text for text in candidates if bool(PROTOTYPE_STANDARD.search(text)) != _accepts_standard(text)
    ]
    assert disagreements == []


# make_buy: existing, existing.dimensions and purchased_class (spec 006 B1; FR-004, FR-037; prototype PR #333).

PART_ID = "https://benchhand.github.io/benchhand/contracts/record/part.schema.json"
USER_SOURCE = {"kind": "user", "reference": "Desk thickness the lamp clamps onto", "origin": "product owner"}
RANGE = {"lower": 18, "upper": 40, "units": "mm"}


def _dimensions(**override: object) -> dict[str, Any]:
    return {"status": "known", "value": RANGE, "basis": "user_declared", "sources": [USER_SOURCE]} | override


def _part(make_buy: str, **fields: object) -> dict[str, Any]:
    """A part record with only the required fields, `make_buy` and `fields`."""
    return {
        "PN": "LMP-0012",
        "rev": "X1",
        "title": "Desk edge the base clamps onto",
        "material": "Wood, as found",
        "process": "other",
        "finish": "As found",
        "mass_target": None,
        "make_buy": make_buy,
    } | fields


def _existing_part(**dimensions: object) -> dict[str, Any]:
    return _part("existing", existing={"dimensions": _dimensions(**dimensions)})


@pytest.mark.parametrize(
    "dimensions",
    [
        pytest.param({}, id="user-declared"),
        pytest.param({"basis": "measured"}, id="measured"),
        pytest.param({"basis": "standard"}, id="standard"),
        pytest.param({"basis": "assumed", "assumption": "ASM-001"}, id="assumed-under-a-named-assumption"),
    ],
)
def test_an_existing_part_with_a_range_its_basis_and_sources_validates(dimensions: dict[str, object]) -> None:
    assert violations(PART_ID, _existing_part(**dimensions)) == []


def _without(key: str) -> dict[str, Any]:
    part = _existing_part()
    del part["existing"]["dimensions"][key]
    return part


@pytest.mark.parametrize(
    "part",
    [
        pytest.param(_part("existing"), id="no-existing"),
        pytest.param(_part("existing", existing={}), id="no-dimensions"),
        pytest.param(_without("basis"), id="range-without-basis"),
        pytest.param(_without("sources"), id="range-without-sources"),
        pytest.param(_existing_part(sources=[]), id="range-with-empty-sources"),
        pytest.param(_existing_part(value={"value": 30, "units": "mm"}), id="single-value-not-a-range"),
        pytest.param(_existing_part(value={"lower": 18, "units": "mm"}), id="one-bound-range"),
        pytest.param(_existing_part(value=30), id="value-not-a-quantity"),
        pytest.param(
            _existing_part(basis="estimate", uncertainty={"note": "eyeballed"}), id="estimate-basis"
        ),
        pytest.param(_existing_part(basis="supplier_typical"), id="supplier-typical-basis"),
        pytest.param(_existing_part(basis="calculated"), id="calculated-basis"),
        pytest.param(
            _part("existing", existing={"dimensions": {"status": "unknown", "reason": "not measured yet"}}),
            id="dimensions-unknown",
        ),
    ],
)
def test_an_existing_part_without_a_known_sourced_range_is_refused(part: dict[str, Any]) -> None:
    assert violations(PART_ID, part)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("supplier", "Desk Co", id="supplier"),
        pytest.param("supplier", None, id="null-supplier"),
        pytest.param("procurement", {"mode": "catalog"}, id="procurement"),
        pytest.param("manufacture", {"relationship": "same"}, id="manufacture"),
        pytest.param("intent", {}, id="intent"),
    ],
)
def test_an_existing_part_with_sourcing_or_manufacturing_fields_is_refused(field: str, value: object) -> None:
    found = violations(PART_ID, _existing_part() | {field: value})
    assert [violation.pointer for violation in found if "/allOf/0/then/not" in violation.schema_path] == [""]


@pytest.mark.parametrize("make_buy", ["make", "buy"])
def test_existing_is_refused_on_a_made_or_bought_part(make_buy: str) -> None:
    found = violations(PART_ID, _part(make_buy, existing={"dimensions": _dimensions()}))
    assert [violation.schema_path.rsplit("#", 1)[1] for violation in found] == ["/allOf/0/else/not"]


@pytest.mark.parametrize(
    "purchased_class",
    ["fasteners", "inserts", "bearings_and_shafts", "retaining", "springs", "electrical", "other"],
)
def test_a_bought_part_takes_any_purchased_class(purchased_class: str) -> None:
    assert violations(PART_ID, _part("buy", purchased_class=purchased_class)) == []


@pytest.mark.parametrize(
    "part",
    [
        pytest.param(_part("make", purchased_class="fasteners"), id="made-part"),
        pytest.param(_existing_part() | {"purchased_class": "fasteners"}, id="existing-part"),
    ],
)
def test_a_purchased_class_on_a_part_that_is_not_bought_is_refused(part: dict[str, Any]) -> None:
    found = violations(PART_ID, part)
    assert [violation.pointer for violation in found] == ["/make_buy"]


def test_an_unknown_purchased_class_is_refused() -> None:
    found = violations(PART_ID, _part("buy", purchased_class="washers"))
    assert [violation.pointer for violation in found] == ["/purchased_class"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_part_validator_agrees_on_the_existing_and_purchased_class_rules() -> None:
    instances = [
        _existing_part(),
        _part("buy", purchased_class="springs"),
        _without("sources"),
        _existing_part(value={"value": 30, "units": "mm"}),
        _existing_part(basis="calculated"),
        _existing_part() | {"manufacture": {"relationship": "same"}},
        _part("make", existing={"dimensions": _dimensions()}),
        _part("make", purchased_class="springs"),
    ]
    assert _ajv_verdicts(PART_VALIDATOR, instances) == [True, True, False, False, False, False, False, False]


def _ajv_verdicts(validator: Path, instances: list[dict[str, Any]]) -> list[bool]:
    return ajv_verdicts(validator, instances)


# bought_geometry: a bought part's dimension source and its STEP (spec 005 B4; FR-011, FR-014, FR-015, FR-082).

STEP_SHA256 = "3b1f6c0e9a4d2b7c8e5f1a0d6c3b9e2f4a7d0c1b8e6f3a5d2c9b7e4f1a0d3c6b"
DATASHEET_URL = "https://www.skf.com/group/products/productid-625-2Z"
DATASHEET = {
    "kind": "datasheet",
    "reference": "SKF 625-2Z dimensions table",
    "url": DATASHEET_URL,
    "accessed": "2026-11-28",
}
MEASUREMENT = {
    "kind": "measurement",
    "reference": "Calliper measurement",
    "by": "product owner",
    "date": "2026-11-28",
}
SUPPLIER_STEP = {"origin": "supplier", "sha256": STEP_SHA256, "url": DATASHEET_URL, "accessed": "2026-11-28"}
VERIFICATION = {
    "kind": "user",
    "reference": "Overlay of the STEP on the calliper measurements",
    "origin": "product owner",
}
GENERATED_STEP = {
    "origin": "generated",
    "sha256": STEP_SHA256,
    "artifact": "parts/LMP-0012/sources/head.step",
    "verified": VERIFICATION,
}
DATASHEET_ARTIFACT = "parts/LMP-0012/sources/625-2Z.pdf"
TESTED = {
    "kind": "test",
    "reference": "Overlay test report of the generated STEP",
    "url": DATASHEET_URL,
    "accessed": "2026-11-28",
}
SOURCE_AT = "/bought_geometry/dimension_source"
STEP_AT = "/bought_geometry/step"


def _bought(**geometry: object) -> dict[str, Any]:
    return _part("buy", bought_geometry=geometry)


def _source_without(*keys: str, base: dict[str, Any] = DATASHEET, **override: object) -> dict[str, Any]:
    """A bought part whose dimension source is `base` minus `keys`, with `override` applied."""
    return _bought(dimension_source={key: value for key, value in base.items() if key not in keys} | override)


def _step_without(*keys: str, base: dict[str, Any] = SUPPLIER_STEP, **override: object) -> dict[str, Any]:
    """A bought part whose STEP is `base` minus `keys`, with `override` applied."""
    return _bought(step={key: value for key, value in base.items() if key not in keys} | override)


def _rule_failures(part: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (violation.pointer, violation.schema_path.rsplit("#", 1)[1])
        for violation in violations(PART_ID, part)
    ]


@pytest.mark.parametrize(
    "part",
    [
        pytest.param(_bought(step=SUPPLIER_STEP), id="supplier-step-by-sha256-and-url-without-artifact"),
        pytest.param(_bought(step=GENERATED_STEP), id="verified-generated-step-with-artifact"),
        pytest.param(_bought(dimension_source=DATASHEET), id="datasheet-with-url"),
        pytest.param(
            _source_without("url", "accessed", artifact=DATASHEET_ARTIFACT, sha256=STEP_SHA256),
            id="datasheet-with-artifact",
        ),
        pytest.param(_bought(dimension_source=MEASUREMENT), id="measurement"),
        pytest.param(_source_without(base=MEASUREMENT, kind="customer"), id="customer"),
        pytest.param(_bought(dimension_source=MEASUREMENT, step=SUPPLIER_STEP), id="source-and-step"),
    ],
)
def test_a_bought_part_with_its_geometry_facts_validates(part: dict[str, Any]) -> None:
    assert violations(PART_ID, part) == []


@pytest.mark.parametrize(
    "part",
    [
        pytest.param(_part("make", bought_geometry={"step": SUPPLIER_STEP}), id="made-part"),
        pytest.param(_existing_part() | {"bought_geometry": {"step": SUPPLIER_STEP}}, id="existing-part"),
    ],
)
def test_bought_geometry_on_a_part_that_is_not_bought_is_refused(part: dict[str, Any]) -> None:
    assert _rule_failures(part) == [("/make_buy", "/allOf/2/then/properties/make_buy/const")]


@pytest.mark.parametrize(
    ("part", "failure"),
    [
        pytest.param(
            _source_without("url", "accessed"),
            (SOURCE_AT, "/$defs/dimension_source/allOf/0/then/anyOf"),
            id="datasheet-without-url-or-artifact",
        ),
        pytest.param(
            _source_without("url", "accessed", artifact=DATASHEET_ARTIFACT),
            (SOURCE_AT, "/$defs/dimension_source/dependentRequired"),
            id="artifact-without-sha256",
        ),
        pytest.param(
            _source_without("accessed"),
            (SOURCE_AT, "/$defs/dimension_source/dependentRequired"),
            id="url-without-accessed",
        ),
        pytest.param(
            _source_without("date", base=MEASUREMENT),
            (SOURCE_AT, "/$defs/dimension_source/allOf/1/then/required"),
            id="measurement-without-date",
        ),
        pytest.param(
            _source_without("by", base=MEASUREMENT, kind="customer"),
            (SOURCE_AT, "/$defs/dimension_source/allOf/1/then/required"),
            id="customer-without-by",
        ),
        pytest.param(
            _source_without(kind="catalogue"),
            (f"{SOURCE_AT}/kind", "/$defs/dimension_source_kind/enum"),
            id="unknown-kind",
        ),
        pytest.param(
            _step_without("verified", base=GENERATED_STEP),
            (STEP_AT, "/$defs/bought_step/allOf/0/then/required"),
            id="generated-step-without-verified",
        ),
        pytest.param(
            _step_without("url", "accessed"),
            (STEP_AT, "/$defs/bought_step/anyOf"),
            id="step-without-url-or-artifact",
        ),
        pytest.param(
            _step_without("sha256"),
            (STEP_AT, "/$defs/bought_step/required"),
            id="step-without-sha256",
        ),
        pytest.param(
            _step_without("accessed"),
            (STEP_AT, "/$defs/bought_step/dependentRequired"),
            id="step-url-without-accessed",
        ),
        pytest.param(
            _step_without(artifact="/home/owner/head.step"),
            (f"{STEP_AT}/artifact", "/$defs/artifact_path/pattern"),
            id="absolute-artifact-path",
        ),
        pytest.param(
            _step_without(artifact="parts/LMP-0012/sources/../../LMP-0013/sources/head.step"),
            (f"{STEP_AT}/artifact", "/$defs/artifact_path/not"),
            id="artifact-path-with-dot-dot",
        ),
    ],
)
def test_a_bought_geometry_fact_without_its_companion_is_refused_at_its_pointer(
    part: dict[str, Any], failure: tuple[str, str]
) -> None:
    failures = _rule_failures(part)
    assert failure in failures
    assert {pointer for pointer, _ in failures} == {failure[0]}


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://user:token@www.skf.com/625-2Z", id="userinfo"),  # gitleaks:allow (test literal)
        pytest.param("https://token@www.skf.com/625-2Z", id="user-without-password"),
        pytest.param("https:\\\\token@www.skf.com/625-2Z", id="backslash-userinfo"),
        pytest.param("https://www.skf.com\\@evil.example/625-2Z", id="backslash-in-host"),
        pytest.param("https:///625-2Z", id="empty-host"),
        pytest.param("https://www.skf.com/625-2Z\n", id="final-newline"),
        pytest.param("http://www.skf.com/625-2Z", id="not-https"),
    ],
)
@pytest.mark.parametrize("field", ["dimension_source", "step", "step/verified"])
def test_a_bought_geometry_url_with_userinfo_or_a_misread_host_is_refused(field: str, url: str) -> None:
    assert {pointer for pointer, _ in _rule_failures(_with_url(field, url))} == {
        f"/bought_geometry/{field}/url"
    }


def _with_url(field: str, url: str) -> dict[str, Any]:
    """A bought part whose `field` (dimension_source, step or step/verified) names `url`."""
    if field == "dimension_source":
        return _source_without(url=url)
    if field == "step":
        return _step_without(url=url)
    return _step_without(base=GENERATED_STEP, verified=TESTED | {"url": url})


@pytest.mark.parametrize("field", ["dimension_source", "step", "step/verified"])
def test_a_bought_geometry_url_with_a_query_and_a_fragment_validates(field: str) -> None:
    """FR-082 refuses userinfo only; a datasheet link may carry a query."""
    assert violations(PART_ID, _with_url(field, f"{DATASHEET_URL}?lang=en&rev=3#dimensions")) == []


def test_a_verification_source_keeps_the_legacy_url_rule_elsewhere() -> None:
    """Only the new verified pointer is held to public_url: a Common.source url outside it still takes
    userinfo, as it did before."""
    legacy = SOURCE | {"url": "https://user@www.iso.org/standard/34512.html"}
    assert (
        violations(PURCHASE_ID, purchase(lambda document: document["identity"].update(sources=[legacy])))
        == []
    )


def _published(path: str) -> dict[str, Any]:
    return json.loads(files("benchhand_contracts").joinpath(path).read_text())


def test_both_url_names_are_bare_references_to_the_one_common_url_shape() -> None:
    """ADR-0017: the https URL shape lives in common/url; record/common and provider/manifest only refer to it,
    so record validation doesn't depend on the provider manifest."""
    shape = {"$ref": "../common/url.schema.json#/$defs/https_url"}
    assert _published("schemas/record/common.schema.json")["$defs"]["public_url"] == shape
    assert _published("schemas/provider/manifest.schema.json")["$defs"]["HttpsUrl"] == shape
    assert {"pattern", "not"} <= _published("schemas/common/url.schema.json")["$defs"]["https_url"].keys()


def test_the_published_examples_name_a_supplier_step_by_sha256_and_url_alone() -> None:
    cases = _published("examples/record/part.examples.json")["cases"]
    [root] = [case for case in cases if "#" not in case["schema_id"]]
    parts = root["valid"]
    steps = [part["bought_geometry"]["step"] for part in parts if "step" in part.get("bought_geometry", {})]
    assert [step["origin"] for step in steps if "url" in step and "artifact" not in step] == ["supplier"]
    assert [step["origin"] for step in steps if "verified" in step] == ["generated"]
    assert [violations(PART_ID, part) for part in parts] == [[] for _ in parts]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_part_validator_agrees_on_the_bought_geometry_rules() -> None:
    instances = [
        _bought(step=SUPPLIER_STEP),
        _bought(dimension_source=MEASUREMENT, step=GENERATED_STEP),
        _part("make", bought_geometry={"step": SUPPLIER_STEP}),
        _source_without("url", "accessed"),
        _source_without("url", "accessed", artifact=DATASHEET_ARTIFACT),
        _step_without("verified", base=GENERATED_STEP),
        _step_without(url="https://user:token@www.skf.com/625-2Z"),  # gitleaks:allow (test literal)
        _with_url("step/verified", "https://user:token@www.skf.com/625-2Z"),  # gitleaks:allow (test literal)
        _with_url("step/verified", f"{DATASHEET_URL}?lang=en"),
    ]
    assert _ajv_verdicts(PART_VALIDATOR, instances) == [
        True,
        True,
        False,
        False,
        False,
        False,
        False,
        False,
        True,
    ]


# parameters: a part script's design-parameter specs (spec 005 B8; FR-062, FR-063, FR-066; decision bhn-hdy4).

GRIP = {
    "description": "Outside diameter of the knob's grip",
    "default": {"value": 32, "units": "mm"},
    "min": {"value": 24, "units": "mm"},
    "max": {"value": 45, "units": "mm"},
    "role": "editable",
}
RIBS = {
    "description": "Number of ribs around the grip",
    "default": {"value": 12, "units": "count"},
    "min": {"value": 6, "units": "count"},
    "max": {"value": 24, "units": "count"},
    "integer": True,
    "role": "editable",
}
PITCH = {
    "description": "Angle between two neighbouring ribs",
    "default": {"value": 30, "units": "deg"},
    "min": {"value": 15, "units": "deg"},
    "max": {"value": 60, "units": "deg"},
    "role": "derived",
}
INTERVAL = {"lower": 24, "upper": 45, "units": "mm"}


def _with_parameters(**parameters: object) -> dict[str, Any]:
    return _part("make", parameters=parameters)


def _grip_without(key: str) -> dict[str, Any]:
    return _with_parameters(grip_diameter={name: value for name, value in GRIP.items() if name != key})


def test_a_part_with_three_parameter_specs_validates() -> None:
    assert (
        violations(PART_ID, _with_parameters(grip_diameter=GRIP, grip_ribs=RIBS, rib_pitch_angle=PITCH)) == []
    )


def test_a_part_without_parameters_validates() -> None:
    """FR-066: parameters is optional, so a part as on main validates."""
    assert violations(PART_ID, _part("make")) == []


@pytest.mark.parametrize(
    ("part", "failure"),
    [
        pytest.param(
            _grip_without("role"),
            ("/parameters/grip_diameter", "/$defs/parameter_spec/required"),
            id="without-role",
        ),
        pytest.param(
            _grip_without("description"),
            ("/parameters/grip_diameter", "/$defs/parameter_spec/required"),
            id="without-description",
        ),
        pytest.param(
            _with_parameters(grip_diameter=GRIP | {"role": "fixed"}),
            ("/parameters/grip_diameter/role", "/$defs/parameter_role/enum"),
            id="unknown-role",
        ),
        pytest.param(
            _with_parameters(grip_diameter=GRIP | {"default": INTERVAL}),
            ("/parameters/grip_diameter/default", "/$defs/parameter_spec/properties/default/not"),
            id="interval-default",
        ),
        pytest.param(
            _with_parameters(grip_diameter=GRIP | {"min": INTERVAL}),
            ("/parameters/grip_diameter/min", "/$defs/parameter_spec/properties/min/not"),
            id="interval-min",
        ),
        pytest.param(
            _with_parameters(grip_diameter=GRIP | {"max": INTERVAL}),
            ("/parameters/grip_diameter/max", "/$defs/parameter_spec/properties/max/not"),
            id="interval-max",
        ),
    ],
)
def test_a_parameter_spec_without_its_fields_or_with_an_interval_is_refused_at_its_pointer(
    part: dict[str, Any], failure: tuple[str, str]
) -> None:
    assert _rule_failures(part) == [failure]


@pytest.mark.parametrize("name", ["GripDiameter", "grip-diameter", "2nd_grip", ""])
def test_a_parameter_name_that_is_not_a_semantic_id_is_refused(name: str) -> None:
    assert _rule_failures(_with_parameters(**{name: GRIP})) == [
        (f"/parameters/{name}", "/$defs/semantic_id/pattern")
    ]


def test_the_published_examples_hold_a_part_with_three_parameter_specs() -> None:
    cases = _published("examples/record/part.examples.json")["cases"]
    [root] = [case for case in cases if "#" not in case["schema_id"]]
    counts = [len(part["parameters"]) for part in root["valid"] if "parameters" in part]
    assert counts == [3]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_part_validator_agrees_on_the_parameter_rules() -> None:
    instances = [
        _with_parameters(grip_diameter=GRIP, grip_ribs=RIBS, rib_pitch_angle=PITCH),
        _part("make"),
        _grip_without("role"),
        _grip_without("description"),
        _with_parameters(grip_diameter=GRIP | {"default": INTERVAL}),
        _with_parameters(GripDiameter=GRIP),
    ]
    assert _ajv_verdicts(PART_VALIDATOR, instances) == [True, True, False, False, False, False]
