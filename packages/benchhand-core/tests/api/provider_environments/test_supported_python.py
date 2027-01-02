# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a provider's ``requires-python`` meets a CPython benchhand supports (bhn-yy42e).

The real builder, with ``uv`` doubled at the process boundary: its ``python list`` reports the CPythons the test names
as installed (each a link to the test's interpreter) and as downloadable, and its ``python find`` picks among the
installed ones. The answer is the intersection of the provider's specifier set and ``>=3.12,<3.15`` over those
versions, prereleases included: a clause's endpoint that no CPython has decides nothing.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)

from ..wheel_support import FakeUv, lock_for
from .support import builder_in, request

Cpythons = tuple[tuple[str, ...], tuple[str, ...]]
"""The CPythons a host has installed and the ones its uv lists for download."""
UNSUPPORTED = "provider synthetic requires an unsupported Python: its requires-python is "


def host_with(
    tmp_path: Path, fake_uv: FakeUv, installed: tuple[str, ...], downloads: tuple[str, ...]
) -> dict[str, str]:
    """A host whose uv has the CPythons ``installed``, each a link to the test's interpreter, and lists
    ``downloads`` as the ones it could download."""
    found = {}
    for version in installed:
        link = tmp_path / f"python-{version}" / "bin" / "python"
        link.parent.mkdir(parents=True)
        link.symlink_to(sys.executable)
        found[version] = str(link)
    fake_uv.set(FAKE_UV_PYTHONS=json.dumps(found), FAKE_UV_DOWNLOADS=json.dumps(list(downloads)))
    return found


def asking(declared: str, wheels: Path) -> BuildRequest:
    return replace(request("synthpkg", lock=lock_for(wheels, "1.0")), requires_python=declared)


def builder_of(tmp_path: Path, fake_uv: FakeUv) -> EnvironmentBuilder:
    return builder_in(tmp_path, fake_uv.path)


@pytest.mark.parametrize(
    ("declared", "cpythons"),
    [
        pytest.param(
            "!=3.12.*,<3.13.1", (("3.13.0",), ("3.12.5", "3.13.1")), id="the-one-patch-no-endpoint-names"
        ),
        pytest.param("==3.14.0rc1", (("3.14.0rc1",), ("3.13.1",)), id="an-installed-prerelease"),
        pytest.param("~=3.14.1", (("3.14.2",), ("3.14.0", "3.14.1")), id="compatible-release"),
        pytest.param("==3.14.*", (("3.14.0",), ("3.14.1",)), id="a-whole-minor"),
        pytest.param(
            "<3.12.1", (("3.12.0",), ("3.12.1", "3.13.0")), id="below-the-first-patch-after-a-minor"
        ),
    ],
)
def test_a_requires_python_that_some_selectable_cpython_meets_is_resolved(
    tmp_path: Path,
    wheels: Path,
    fake_uv: FakeUv,
    declared: str,
    cpythons: Cpythons,
) -> None:
    installed, downloads = cpythons
    found = host_with(tmp_path, fake_uv, installed, downloads)

    resolved = builder_of(tmp_path, fake_uv).resolve(asking(declared, wheels))

    assert resolved.interpreter == found[installed[0]]
    assert fake_uv.listings() == 2
    assert fake_uv.commands() == ["python find"]


@pytest.mark.parametrize(
    ("declared", "cpythons"),
    [
        pytest.param(
            ">=3.12.0.1,<3.12.1",
            (("3.12.5",), ("3.12.0", "3.12.1")),
            id="a-four-part-version-is-not-a-cpython",
        ),
        pytest.param("===vendor-build", (("3.13.0",), ("3.14.0",)), id="arbitrary-equality-no-cpython-has"),
        pytest.param(">=3.15", (("3.14.2",), ("3.15.0",)), id="above-the-supported-range"),
        pytest.param(
            "!=3.12.*,!=3.13.*,!=3.14.*",
            (("3.13.0", "3.14.2"), ("3.12.0",)),
            id="every-supported-minor-excluded",
        ),
        pytest.param("==3.14.0rc1", (("3.14.0",), ("3.14.1",)), id="a-prerelease-no-host-has"),
    ],
)
def test_a_requires_python_that_no_selectable_cpython_meets_is_refused_before_any_uv_tool_runs(
    tmp_path: Path,
    wheels: Path,
    fake_uv: FakeUv,
    declared: str,
    cpythons: Cpythons,
) -> None:
    host_with(tmp_path, fake_uv, *cpythons)
    builder = builder_of(tmp_path, fake_uv)

    for refuse in (
        lambda: builder.resolve(asking(declared, wheels), install_python=True),
        lambda: builder.require_supported_python(asking(declared, wheels)),
    ):
        with pytest.raises(EnvironmentBuildFailure) as failed:
            refuse()
        assert failed.value.diagnostic == "provider-environment-failed"
        assert failed.value.state == "finished"
        assert failed.value.message.startswith(
            f"{UNSUPPORTED}{declared!r} and benchhand supports CPython 3.12 to 3.14"
        )
        assert failed.value.fix == (
            "Use a release of provider synthetic whose requires-python allows CPython 3.12 to 3.14."
        )
    assert fake_uv.commands() == []


def test_a_version_list_uv_cannot_give_leaves_the_range_to_uv_and_refuses_on_no_guess(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """With no list to intersect over (uv failed, here), ``>=3.15`` is passed on in the combined range, as before:
    uv's own failure is the refusal, and the builder claims no knowledge of what uv can select."""
    host_with(tmp_path, fake_uv, ("3.14.2",), ())
    fake_uv.set(FAKE_UV_LIST_FAIL="1")

    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder_of(tmp_path, fake_uv).resolve(asking(">=3.15", wheels))

    assert failed.value.message.startswith(
        "no supported CPython (3.12 to 3.14) satisfies '>=3.15,>=3.12,<3.15'"
    )
    assert fake_uv.commands() == ["python find"]
    assert fake_uv.listings() == 1


def test_a_host_that_lists_no_cpython_at_all_is_not_taken_for_one_that_has_none(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    host_with(tmp_path, fake_uv, (), ())

    with pytest.raises(EnvironmentBuildFailure) as failed:
        builder_of(tmp_path, fake_uv).resolve(asking(">=3.15", wheels))

    assert failed.value.message.startswith("no supported CPython")
    assert fake_uv.commands() == ["python find"]


def test_the_resolution_of_a_range_that_met_does_not_list_again_but_each_preflight_does(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """Bead bhn-thd1c: a resolution runs before every launch, and each listed every interpreter on the host. The
    preflight a caller prepares locks and wheels on lists afresh, so a CPython removed or installed since is seen
    there; the resolution that follows in a build trusts what the preflight found."""
    host_with(tmp_path, fake_uv, ("3.13.0",), ())
    builder = builder_of(tmp_path, fake_uv)
    declared = asking("==3.13.*", wheels)

    builder.resolve(declared)
    builder.resolve(declared)
    assert fake_uv.listings() == 2  # the two lists of the first resolution only
    assert fake_uv.commands() == ["python find", "python find"]

    host_with(tmp_path, fake_uv, ("3.12.5",), ())  # the one CPython that met is gone
    with pytest.raises(EnvironmentBuildFailure) as removed:
        builder.require_supported_python(declared)
    assert removed.value.message.startswith(f"{UNSUPPORTED}'==3.13.*'")
    assert fake_uv.listings() == 2 + 2

    host_with(tmp_path, fake_uv, ("3.13.1",), ())  # another is installed
    builder.require_supported_python(declared)
    assert fake_uv.listings() == 4 + 2
    builder.resolve(declared)
    assert fake_uv.listings() == 6  # a resolution after the preflight lists nothing
