# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one rule for a file or folder name the evidence reader reads from a directory listing (bhn-xot0).

A name is safe when it encodes as strict UTF-8. A POSIX name that is not UTF-8 decodes to a lone surrogate,
which no finding, refusal reason or digest can carry (I-JSON). A refusal gives the fixed `UNSAFE_PROBLEM`,
never part of the name or its parent path.

PR #218 (bhn-5pc7) defines its own `safe_name` for check bundle folders. When it is shrunk, it should import
`safe_name` from here, so there is one rule."""

from __future__ import annotations

UNSAFE_PROBLEM = "A source file or folder has a name that is not valid UTF-8; rename it."
"""The whole refusal reason for a name `safe_name` refuses."""


def safe_name(name: str) -> bool:
    """Whether `name`, read from a directory listing, encodes as strict UTF-8."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True
