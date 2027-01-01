# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel environment's smoke test (spec 016, FR-006, FR-063): `task kernel-test -- cadquery|build123d` runs it
in the provider's environment, built from its lock. It imports the suite's kernel and benchhand_kernel from the
installed wheel, on CPython 3.12 and the suite's OCP, and the other kernel is absent."""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import os
import platform
import sys
from pathlib import Path

import pytest
from manifest_pins import manifest_pins

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
OCP = {"cadquery": ("cadquery-ocp", "7.9."), "build123d": ("cadquery-ocp-novtk", "8.0.")}
OTHER = {"cadquery": "build123d", "build123d": "cadquery"}

if SUITE not in OCP:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)


def test_the_environment_imports_its_kernel_and_benchhand_kernel_on_cpython_3_12() -> None:
    kernel = importlib.import_module(SUITE)
    import benchhand_kernel

    assert sys.version_info[:2] == (3, 12)
    assert kernel.__name__ == SUITE
    assert benchhand_kernel.__version__ == importlib.metadata.version("benchhand-kernel")
    distribution, prefix = OCP[SUITE]
    assert importlib.metadata.version(distribution).startswith(prefix)
    import OCP as ocp  # noqa: N811 - the kernel's own name

    assert Path(ocp.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())


def test_benchhand_kernel_comes_from_the_wheel_not_the_checkout() -> None:
    import benchhand_kernel

    assert Path(benchhand_kernel.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())


def test_the_other_kernel_is_not_in_the_environment() -> None:
    assert importlib.util.find_spec(OTHER[SUITE]) is None


@pytest.mark.skipif(SUITE != "build123d", reason="lib3mf and trimesh are in the build123d lock only")
def test_the_print_readback_oracles_load_on_every_host() -> None:
    """fdm.print_readback reads the 3MF with lib3mf and the STL with trimesh (design-v8.7 §6 FDM, M3.20a). lib3mf has
    no Linux arm64 wheel, so the lock leaves the official distribution out there and build123d's ``py-lib3mf``, the
    same binding over the same library, gives the module: the readback opens a model with either, on every host, or
    CI fails (bhn-g0han)."""
    import trimesh
    from benchhand_kernel import print_readback

    pins = manifest_pins()
    assert trimesh.__version__ == pins["trimesh"]
    arm64 = sys.platform == "linux" and platform.machine().lower() in {"aarch64", "arm64"}
    installed = {name for name in print_readback.LIB3MF_DISTRIBUTIONS if _installed(name)}
    assert installed == ({"py-lib3mf"} if arm64 else {"lib3mf"})
    assert importlib.metadata.version(next(iter(installed))) == pins["lib3mf"]
    assert print_readback.oracle_available() is True
    lib3mf, wrapper, _ = print_readback.oracles()
    assert wrapper.GetLibraryVersion() == tuple(int(part) for part in pins["lib3mf"].split("."))
    assert wrapper.CreateModel().GetUnit() == lib3mf.ModelUnit.MilliMeter


def _installed(name: str) -> bool:
    try:
        importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return False
    return True
