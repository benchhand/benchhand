# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product's identity as a reader gives it: each of ``title``, ``maker``, ``contact`` and ``licensor`` of the
``[project]`` table known with its value, or unknown (design-v8.7 §2, Product identity [INV-5]).

A field the table doesn't hold, in a project with no ``[project]`` table or with one that omits it, is ``Unknown``.
A blank value counts as unknown, never as a known empty string. The reader never gives a placeholder such as
"UNKNOWN" or "TBD": a writer that needs words for an unknown field chooses them itself."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.config.benchhand_schema import ProjectSettings


@dataclass(frozen=True)
class Known:
    """A field the project holds, with its value exactly as written."""

    value: str


@dataclass(frozen=True)
class Unknown:
    """A field the project doesn't hold. It carries no value and no placeholder text."""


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


def read_identity(settings: ProjectSettings | None) -> Identity:
    """Each identity field of the ``[project]`` table ``settings``, known or unknown."""
    if settings is None:
        return Identity(Unknown(), Unknown(), Unknown(), Unknown())
    return Identity(
        title=_field(settings.title),
        maker=_field(settings.maker),
        contact=_field(settings.contact),
        licensor=_field(settings.licensor),
    )
