# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's kernel check (spec 016, FR-008; bead bhn-75lt9), kernel-free: a part is checked against the
provider's declared kernel, the one its environment holds, and an environment that holds no kernel or both is no
provider's. Which kernels are visible is faked here; the kernel suites (``tests/kernel/test_build.py``) run the same
check where each kernel is really installed."""

from __future__ import annotations

import importlib.util
import tomllib
from collections.abc import Iterator
from importlib.machinery import ModuleSpec

import pytest
from benchhand_kernel import adapters
from repo_support import CHECKOUT

MANIFESTS = CHECKOUT / "providers" / "kernel" / "manifests"


@pytest.fixture
def visible(monkeypatch: pytest.MonkeyPatch) -> Iterator[set[str]]:
    """The kernels ``find_spec`` finds, which the test fills; every other name is looked up as usual."""
    shown: set[str] = set()
    real = importlib.util.find_spec

    def find_spec(name: str, package: str | None = None) -> ModuleSpec | None:
        if name in adapters.KERNELS:
            return ModuleSpec(name, None) if name in shown else None
        return real(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", find_spec)
    yield shown


@pytest.mark.parametrize("held", [set(), {"cadquery", "build123d"}], ids=["no kernel", "both kernels"])
def test_an_environment_with_no_kernel_or_both_refuses_every_part(visible: set[str], held: set[str]) -> None:
    """With both kernels visible, a check against what is importable would take a part of either kernel."""
    visible.update(held)

    for kernels in ({"TST-0001": "cadquery", "TST-0002": "build123d"}, {"TST-0001": "build123d"}):
        with pytest.raises(adapters.NotAKernelEnvironment, match="a kernel provider's holds exactly one"):
            adapters.refuse_foreign(kernels)
    with pytest.raises(adapters.NotAKernelEnvironment):
        adapters.adapter_for("build123d")


@pytest.mark.parametrize("kernel", adapters.KERNELS)
def test_a_part_is_checked_against_the_kernel_the_providers_manifest_declares(
    visible: set[str], kernel: str
) -> None:
    other = next(each for each in adapters.KERNELS if each != kernel)
    manifest = tomllib.loads((MANIFESTS / f"kernel-{kernel}.toml").read_text(encoding="utf-8"))
    pins = {each.split("==")[0] for each in manifest["environment"]["dependencies"]}
    visible.add(kernel)

    adapters.refuse_foreign({"TST-0001": kernel})
    with pytest.raises(adapters.KernelRefused) as refused:
        adapters.refuse_foreign({"TST-0001": kernel, "TST-0002": other})

    assert (adapters.own_kernel(), adapters.provider_name()) == (kernel, manifest["name"])
    assert (kernel in pins, other in pins) == (True, False)
    assert str(refused.value) == f"{manifest['name']} builds {kernel} and not TST-0002 ({other})"
    assert refused.value.code == "kernel.kernel_mismatch"
