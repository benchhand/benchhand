# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The standalone environment's smoke test (spec 016, FR-050): `task kernel-test -- standalone` runs it in an
environment with build123d and benchhand-sdk alone, on CPython 3.12. No benchhand provider code is there."""

from __future__ import annotations

import importlib.util
import os
import sys

import pytest

if os.environ.get("BENCHHAND_KERNEL_SUITE") != "standalone":
    pytest.fail("run this suite through `task kernel-test -- standalone`", pytrace=False)


def test_the_environment_holds_build123d_and_benchhand_sdk_and_no_provider_code() -> None:
    import benchhand_sdk
    import build123d

    assert sys.version_info[:2] == (3, 12)
    assert build123d.__name__ == "build123d"
    assert benchhand_sdk.__name__ == "benchhand_sdk"
    for absent in (
        "benchhand_kernel",
        "benchhand_provider",
        "benchhand_contracts",
        "benchhand_core",
        "cadquery",
    ):
        assert importlib.util.find_spec(absent) is None, absent
