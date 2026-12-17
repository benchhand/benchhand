# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Clearance margins (FR-022): the margin above each clearance requirement's minimum. A distance at or above the
minimum but below minimum + margin is a margin warning, never a failure.

An interface's `margin_mm` overrides product.yaml `design.clearance_margin_mm`, and a product that states none gets
the contract's default, 0.1 mm. The contract rejects a malformed margin when a document is read, so validate
reports it as `record.schema` and this rule adds nothing for it (FR-026). `interfaces.margin_malformed` guards a
model the contract didn't check: that margin gets a finding and no default, and nothing raises.

A finding names the interface by its id and the margin by its field name (FR-040).

`load_clearance_margins` reads the same margins from a sealed version's record snapshot, `record/` below the
version folder (FR-024, spec 003 FR-015). A snapshot that doesn't read gives its findings and no margins; an absent
product.yaml or interfaces.yaml reads as an absent document, as the working record's does.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Annotated, Any

import pydantic
from benchhand_contracts.models.record.interfaces_schema import Interface
from benchhand_contracts.models.record.product_schema import Design

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordMissingError
from benchhand_core.record.finding import Finding, error, info, pointer
from benchhand_core.record.model import Interfaces, Product
from benchhand_core.record.store import RecordRead, document_from_text, read_text
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.parts import NOT_SEALED

DEFAULT_CLEARANCE_MARGIN_MM: float = Design.model_fields["clearance_margin_mm"].default
# The contract's interface id, its pattern included, to check an id on a model the contract didn't check.
INTERFACE_ID = pydantic.TypeAdapter(Annotated[str, *Interface.model_fields["id"].metadata])
MALFORMED = "interfaces.margin_malformed"
CHECK = "clearance-margin check"


@dataclass(frozen=True)
class ClearanceMargins:
    """The effective clearance margin of every clearance requirement. None is a malformed margin, which has a
    `interfaces.margin_malformed` finding and no default in its place."""

    default_mm: float | None
    by_interface: Mapping[str, float | None]
    """Each clearance interface's id to its `margin_mm`, else `default_mm`."""

    def for_interface(self, interface_id: str | None) -> float | None:
        """The margin of clearance interface `interface_id`; None names a global minimum, which has the default.
        Any other id raises KeyError."""
        if interface_id is None:
            return self.default_mm
        return self.by_interface[interface_id]


def _well_formed(value: object) -> bool:
    """A finite number of at least 0: math.isfinite raises OverflowError on an int beyond the float range."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _verified_id(interface_id: object) -> str | None:
    """`interface_id` when it matches the contract's id pattern, else None."""
    try:
        return INTERFACE_ID.validate_python(interface_id, strict=True)
    except pydantic.ValidationError:
        return None


def _malformed(path: str, message: str, *parts: str | int, subject: str | None = None) -> Finding:
    return error(MALFORMED, path, message, pointer=pointer(*parts), subject=subject)


def _product_margin(product: Product | None) -> tuple[float | None, list[Finding]]:
    if product is None or product.design is None:
        return DEFAULT_CLEARANCE_MARGIN_MM, []
    value = product.design.clearance_margin_mm
    if _well_formed(value):
        return float(value), []
    message = "design.clearance_margin_mm must be a finite number of at least 0"
    return None, [_malformed(documents.PRODUCT.path, message, "design", "clearance_margin_mm")]


def clearance_margins(
    product: Product | None, interfaces: Interfaces | None
) -> tuple[ClearanceMargins, list[Finding]]:
    """The margins product.yaml `design.clearance_margin_mm` and each clearance interface's `margin_mm` give, and
    an `interfaces.margin_malformed` finding for each malformed one. `product` and `interfaces` are the read
    documents, or None when a document is absent."""
    default, findings = _product_margin(product)
    by_interface: dict[str, float | None] = {}
    for index, interface in enumerate(interfaces.interfaces if interfaces is not None else []):
        if interface.min_clearance_mm is None:
            continue
        value = interface.margin_mm
        if value is None:
            by_interface[interface.id] = default
        elif _well_formed(value):
            by_interface[interface.id] = float(value)
        else:
            where = ("interfaces", index, "margin_mm")
            subject = _verified_id(interface.id)
            message = f"{subject or f'interfaces/{index}'} margin_mm must be a finite number of at least 0"
            findings.append(_malformed(documents.INTERFACES.path, message, *where, subject=subject))
            by_interface[interface.id] = None
    return ClearanceMargins(default, MappingProxyType(by_interface)), findings


def check(read: RecordRead) -> list[Finding]:
    """The clearance-margin findings at any stage. With product.yaml unread, a clearance interface without its
    own `margin_mm` has no margin to resolve: one `record.check_skipped` names that."""
    if read.product is None:
        interfaces = read.interfaces.interfaces if read.interfaces is not None else []
        if not any(item.min_clearance_mm is not None and item.margin_mm is None for item in interfaces):
            return []
        message = (
            f"{CHECK} skipped for interfaces without margin_mm: {documents.PRODUCT.path} doesn't read, "
            "so the product margin is unknown"
        )
        return [info("record.check_skipped", documents.PRODUCT.path, message)]
    return clearance_margins(read.product, read.interfaces)[1]


def _snapshot_document(layout: ProjectLayout, folder: str, spec: documents.DocumentSpec) -> Any:
    """The document `spec` of the snapshot in project folder `folder`, None when the snapshot has none. A
    RecordError names the snapshot's file."""
    named = replace(spec, path=f"{folder}/record/{spec.path.removeprefix(f'{documents.DESIGN}/')}")
    try:
        text = read_text(layout.root, named.path)
    except RecordMissingError:
        return None
    return document_from_text(named, text)


def load_clearance_margins(
    layout: ProjectLayout, label: str
) -> tuple[ClearanceMargins | None, list[Finding]]:
    """The clearance margins of sealed version `label`, read from its record snapshot. None, with the findings that
    say why, when the label names no sealed version or a snapshot document doesn't read: no default stands in."""
    try:
        version = layout.sealed_version(label)
    except ValueError:
        version = None
    if version is None or not version.is_dir():
        message = f"no sealed version {label}: its record snapshot can't be read for clearance margins"
        return None, [error(NOT_SEALED, label, message)]
    folder = version.relative_to(layout.root).as_posix()
    try:
        product = _snapshot_document(layout, folder, documents.PRODUCT)
        interfaces = _snapshot_document(layout, folder, documents.INTERFACES)
    except RecordError as failure:
        return None, failure.findings()
    margins, findings = clearance_margins(product, interfaces)
    return (None, findings) if findings else (margins, [])
