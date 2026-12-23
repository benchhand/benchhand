# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product's identity as a reader gives it: each field known with its value, or unknown (spec 005, FR-024).

`read(product)` takes the typed `Product` of the record store. Its `identity` group is optional and so is each
field in it. A field the record doesn't hold, in a product with no `identity` or with one that omits it, is
`Unknown`. The reader never gives a placeholder such as "UNKNOWN" or "TBD" in its place: a writer that needs
words for an unknown field chooses them itself. A value that is empty or only blank (a contract-checked record
can't hold one) counts as unknown, never as a known empty string. `legal_owner` is no part of the four.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from benchhand_core.record.model import Product

__all__ = ["Identity", "IdentityGroup", "Known", "Unknown", "of_group", "read"]


@dataclass(frozen=True)
class Known:
    """A field the record holds, with its value exactly as recorded."""

    value: str


@dataclass(frozen=True)
class Unknown:
    """A field the record doesn't hold. It carries no value and no placeholder text."""


Field = Known | Unknown


@dataclass(frozen=True)
class Identity:
    """The four identity fields of a product."""

    title: Field
    maker: Field
    contact: Field
    licensor: Field


def _field(value: str | None) -> Field:
    if value is None or not value.strip():
        return Unknown()
    return Known(value)


class IdentityGroup(Protocol):
    """What holds the four identity fields: the record's ``identity`` group and the project's ``[project]`` table."""

    @property
    def title(self) -> str | None: ...
    @property
    def maker(self) -> str | None: ...
    @property
    def contact(self) -> str | None: ...
    @property
    def licensor(self) -> str | None: ...


def of_group(group: IdentityGroup | None) -> Identity:
    """Each of title, maker, contact and licensor of ``group``, known or unknown; all four are unknown without a group."""
    if group is None:
        return Identity(Unknown(), Unknown(), Unknown(), Unknown())
    return Identity(
        title=_field(group.title),
        maker=_field(group.maker),
        contact=_field(group.contact),
        licensor=_field(group.licensor),
    )


def read(product: Product) -> Identity:
    """Each of title, maker, contact and licensor of `product.identity`, known or unknown."""
    return of_group(product.identity)
