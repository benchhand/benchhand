# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a provider's ``requires-python`` meets the supported CPythons (bhn-yy42e)."""

from __future__ import annotations

import pytest
from benchhand_core.providers.environments.python_range import NotPep440, meets_supported, parse_specifiers

SUPPORTED = ">=3.12,<3.15"


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        ("", True),
        (">=3.12", True),
        (">=3.12,<3.13", True),
        ("==3.13.*", True),
        ("~=3.14.1", True),
        (">=3.14.2", True),
        (">3.14.5", True),
        ("!=3.12.*,!=3.13.*", True),
        (">=3.15", False),
        ("==3.15.*", False),
        ("<3.12", False),
        ("!=3.12.*,!=3.13.*,!=3.14.*", False),
        (">=3.13,<3.13", False),
    ],
)
def test_a_requirement_meets_the_supported_range_when_some_cpython_in_it_satisfies_both(
    declared: str, expected: bool
) -> None:
    assert meets_supported(declared, SUPPORTED) is expected


@pytest.mark.parametrize("bare", ["3.12", "3", "python3.12", ">=3.12 <3.14", "latest"])
def test_a_text_that_is_not_a_specifier_set_is_not_pep_440(bare: str) -> None:
    with pytest.raises(NotPep440):
        parse_specifiers(bare)
