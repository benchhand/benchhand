# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel provider does with a part's ``model.py`` (spec 016, FR-008, FR-010; bead bhn-75lt9): the kernel
adapters load a model, call its ``build`` and return the kernel's shape, and a part whose kernel isn't the
provider's is refused before any model or kernel runs. `just kernel-test cadquery|build123d` runs it in each
kernel's environment, with the other kernel absent, so the part of the other kernel is the case a mixed record
sends to the other provider (the host splits a record by header: ``test_header.py``)."""

from __future__ import annotations

import importlib.util
import os
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest
from benchhand_kernel import adapters
from benchhand_kernel.model import ModelError

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `just kernel-test cadquery|build123d`", pytrace=False)
OTHER = next(kernel for kernel in adapters.KERNELS if kernel != SUITE)
MANIFEST = tomllib.loads(
    (Path(__file__).resolve().parents[2] / "manifests" / f"kernel-{SUITE}.toml").read_text(encoding="utf-8")
)
"""The manifest of this suite's provider: its name and the kernel its environment declares."""
DECLARED = next(
    kernel
    for kernel in adapters.KERNELS
    if any(each.split("==")[0] == kernel for each in MANIFEST["environment"]["dependencies"])
)

HEADERS = {
    "cadquery": '# /// script\n# requires-python = ">=3.12,<3.13"\n# dependencies = ["cadquery==2.8.0"]\n# ///\n',
    # What default_header() gives a part a benchhand tool scaffolds (FR-010); test_header.py pins the same text.
    "build123d": (
        "# /// script\n"
        '# requires-python = ">=3.12,<3.13"\n'
        "# dependencies = [\n"
        '#     "build123d==0.13.0",\n'
        '#     "cadquery-ocp-novtk==8.0.1.1.0",\n'
        "# ]\n"
        "# ///\n"
    ),
}
BODIES = {
    "cadquery": (
        "import cadquery as cq\n\nPARAMS = {'width': 20.0}\n\n\n"
        "def build(params):\n    return cq.Workplane('XY').box(params['width'], 10.0, 5.0)\n"
    ),
    "build123d": (
        "from build123d import Box\n\nPARAMS = {'width': 20.0}\n\n\n"
        "def build(params):\n    return Box(params['width'], 10.0, 5.0)\n"
    ),
}


def _model(folder: Path, kernel: str, body: str | None = None) -> Path:
    path = folder / "model.py"
    path.write_text(HEADERS[kernel] + (body or BODIES[kernel]), encoding="utf-8")
    return path


def _adapter() -> ModuleType:
    return adapters.adapter_for(SUITE)


def _volume(shape: object) -> float:
    return float(shape.Volume() if SUITE == "cadquery" else shape.volume)  # type: ignore[attr-defined]


def test_the_environment_holds_its_own_kernel_and_not_the_other() -> None:
    assert adapters.installed_kernels() == (SUITE,)
    assert importlib.util.find_spec(OTHER) is None
    assert (adapters.own_kernel(), adapters.provider_name()) == (SUITE, MANIFEST["name"])


def test_the_adapter_loads_a_model_calls_its_build_and_returns_the_kernels_shape(tmp_path: Path) -> None:
    shape = _adapter().load_shape(_model(tmp_path, SUITE))

    assert round(_volume(shape), 6) == 1000.0


def test_a_parameter_the_call_overrides_reaches_build_and_one_the_model_lacks_is_refused(
    tmp_path: Path,
) -> None:
    path = _model(tmp_path, SUITE)

    assert round(_volume(_adapter().load_shape(path, {"width": 30.0})), 6) == 1500.0
    with pytest.raises(ModelError, match=r"PARAMS has no depth"):
        _adapter().load_shape(path, {"depth": 3.0})


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("PARAMS = {}\n", "it has no build(params) function"),
        ("PARAMS = {}\nbuild = 3\n", "it has no build(params) function"),
        ("PARAMS = 3\n\n\ndef build(params):\n    return None\n", "PARAMS isn't a dict"),
        ("PARAMS = {}\n\n\ndef build(params):\n    return 'a box'\n", "build returned a str, not a "),
    ],
)
def test_a_model_that_breaks_the_contract_is_refused_with_its_file(
    tmp_path: Path, body: str, message: str
) -> None:
    path = _model(tmp_path, SUITE, body)

    with pytest.raises(ModelError) as refused:
        _adapter().load_shape(path)

    assert str(path) in str(refused.value)
    assert message in str(refused.value)


def test_an_exception_the_model_raises_keeps_the_models_file_and_line(tmp_path: Path) -> None:
    path = _model(
        tmp_path, SUITE, "PARAMS = {}\n\n\ndef build(params):\n    raise ZeroDivisionError('boom')\n"
    )

    with pytest.raises(ZeroDivisionError) as raised:
        _adapter().load_shape(path)

    frame = raised.traceback[-1]
    assert (str(frame.path), frame.lineno + 1) == (str(path), HEADERS[SUITE].count("\n") + 5)


def test_explicit_kernel_must_match_every_part() -> None:
    """A part is held against the provider's declared kernel, the one its manifest's environment pins, and one of
    the other kernel is refused before that kernel or its adapter is imported. The host refuses an explicit kernel
    that differs from a part's header before dispatch (``test_header.py``); this is the provider's own check of
    what reaches it."""
    adapters.refuse_foreign({"TST-0001": DECLARED})
    with pytest.raises(adapters.KernelRefused) as refused:
        adapters.refuse_foreign({"TST-0001": DECLARED, "TST-0002": OTHER, "TST-0003": OTHER})
    with pytest.raises(adapters.KernelRefused):
        adapters.adapter_for(OTHER)

    assert DECLARED == SUITE
    assert str(refused.value) == (
        f"{MANIFEST['name']} builds {DECLARED} and not TST-0002 ({OTHER}), TST-0003 ({OTHER})"
    )
    assert refused.value.code == "kernel.kernel_mismatch"
    assert OTHER not in sys.modules
    assert f"benchhand_kernel.adapters.{OTHER}" not in sys.modules


def test_mixed_default_a_new_part_with_the_default_header_builds_beside_a_part_of_the_other_kernel(
    tmp_path: Path,
) -> None:
    """A record holds a new part, which has the default header, beside an existing part of the other kernel. This
    provider builds the part that names its kernel and refuses the other, which the host sends to the other
    provider. The default is build123d, so in the CadQuery environment the new part is the one it leaves out."""
    parts = {"NEW-0001": "build123d", "OLD-0001": "cadquery"}
    own = {pn: kernel for pn, kernel in parts.items() if kernel == SUITE}
    left_out = {pn: kernel for pn, kernel in parts.items() if kernel != SUITE}
    folder = tmp_path / next(iter(own))
    folder.mkdir()
    path = _model(folder, SUITE)

    adapters.refuse_foreign(own)
    with pytest.raises(adapters.KernelRefused) as refused:
        adapters.refuse_foreign(parts)

    assert round(_volume(_adapter().load_shape(path)), 6) == 1000.0
    assert str(refused.value) == f"{MANIFEST['name']} builds {SUITE} and not {next(iter(left_out))} ({OTHER})"
