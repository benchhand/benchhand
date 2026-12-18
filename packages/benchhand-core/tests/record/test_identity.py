# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand_core.record.identity reports each identity field of a product as known or unknown (spec 005, FR-024,
SC-005). The product is read from a converted record's product.yaml through the typed record store."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from benchhand_core.record import documents, store
from benchhand_core.record.identity import Identity, Known, Unknown, read

PLACEHOLDERS = {"UNKNOWN", "TBD", "N/A", "", "unknown", "tbd"}


def product_of(root: Path, identity: dict[str, Any] | None) -> Any:
    """The product of the record at `root` once its product.yaml holds `identity` (or none)."""
    path = root / documents.PRODUCT.path
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.pop("identity", None)
    if identity is not None:
        data["identity"] = identity
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return store.load_record(root).product


def test_four_fields_are_known_with_the_recorded_values(template: Path) -> None:
    product = product_of(
        template,
        {
            "title": "Desk lamp arm",
            "maker": "Example Workshop",
            "contact": "maker@example.com",
            "licensor": "Example Licensing Ltd",
        },
    )
    assert read(product) == Identity(
        title=Known("Desk lamp arm"),
        maker=Known("Example Workshop"),
        contact=Known("maker@example.com"),
        licensor=Known("Example Licensing Ltd"),
    )


def test_a_product_without_identity_has_four_unknowns(template: Path) -> None:
    product = product_of(template, None)
    assert product.identity is None
    assert read(product) == Identity(Unknown(), Unknown(), Unknown(), Unknown())


def test_a_product_with_only_licensor_has_one_known_and_three_unknowns(template: Path) -> None:
    product = product_of(template, {"licensor": "Example Licensing Ltd"})
    assert read(product) == Identity(
        title=Unknown(),
        maker=Unknown(),
        contact=Unknown(),
        licensor=Known("Example Licensing Ltd"),
    )


def test_no_value_is_a_placeholder(template: Path) -> None:
    for identity in (None, {"licensor": "Example Licensing Ltd"}, {"title": "Desk lamp arm"}):
        result = read(product_of(template, identity))
        for field in (result.title, result.maker, result.contact, result.licensor):
            assert isinstance(field, Known | Unknown)
            if isinstance(field, Unknown):
                assert not hasattr(field, "value")
            else:
                assert field.value not in PLACEHOLDERS


def test_a_blank_value_that_skipped_the_contract_is_unknown(template: Path) -> None:
    product = product_of(template, {"title": "Desk lamp arm"})
    assert product.identity is not None
    object.__setattr__(product.identity, "maker", "   ")
    assert read(product).maker == Unknown()
