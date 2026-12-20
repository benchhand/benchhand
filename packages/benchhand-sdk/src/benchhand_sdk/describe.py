# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The SDK's signature listing, which ``sdk.describe`` reads (spec 016, FR-049; research R15).

The listing is ``describe.json`` beside this module. The wheel ships one generated when it is built, by the
package's hatch build hook (``hatch_build.py``), in place of the committed file, which an editable install reads. It
names each public function
of each public module, one whose name has no leading ``_``: every function its ``__all__`` exports, with its
signature, its docstring's first line and the kernels that support it. A module states those kernels in
``__kernels__``, and one that doesn't supports both. A class, such as an exception, isn't a function, so it isn't
listed. A public module without ``__all__`` stops the listing, so a module can't be left out by mistake.

Run ``python -m benchhand_sdk.describe`` to write the listing after a public function changes;
``tests/test_describe.py`` regenerates it and fails on a difference. Generating it imports the SDK's modules, which
load no kernel (FR-043). The SDK's version isn't in the listing: ``sdk.describe`` reads it from the installed
distribution, so a release that sets the version doesn't change the listing.
"""

from __future__ import annotations

import importlib
import inspect
import json
import pkgutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

__all__ = ["KERNELS", "LISTING", "listing", "main", "render"]

LISTING = Path(__file__).with_name("describe.json")
"""The listing beside this module: in a checkout the committed one, in a wheel the one generated at its build."""

KERNELS = ("cadquery", "build123d")
"""The kernels a public module's functions support when it names none in ``__kernels__``."""

_SKIPPED = frozenset({"benchhand_sdk.describe"})
"""The modules that aren't the model's API: this one, which writes the listing."""


class _Written:
    """An annotation written as its source text, so a signature reads ``source: Any``, not ``source: 'Any'``."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __repr__(self) -> str:
        return self._text


def _written(annotation: Any) -> Any:
    return _Written(annotation) if isinstance(annotation, str) else annotation


def _signature(function: Any) -> str:
    """``function``'s signature as Python writes it, with each annotation as its source text."""
    signature = inspect.signature(function)
    parameters = [
        parameter.replace(annotation=_written(parameter.annotation))
        for parameter in signature.parameters.values()
    ]
    written = signature.replace(
        parameters=parameters, return_annotation=_written(signature.return_annotation)
    )
    return str(written)


def _summary(function: Any) -> str:
    doc = inspect.getdoc(function) or ""
    return doc.strip().splitlines()[0].strip() if doc.strip() else ""


def _public_modules() -> list[ModuleType]:
    """Each public module of the SDK, imported, by name."""
    package = importlib.import_module("benchhand_sdk")
    names = sorted(
        info.name
        for info in pkgutil.walk_packages(package.__path__, f"{package.__name__}.")
        if not any(part.startswith("_") for part in info.name.split(".")[1:])
    )
    return [importlib.import_module(name) for name in names if name not in _SKIPPED]


def _functions(module: ModuleType) -> list[dict[str, Any]]:
    """The listing's entry of each function ``module`` exports. Raises ValueError for a module without
    ``__all__``."""
    exported = getattr(module, "__all__", None)
    if exported is None:
        raise ValueError(f"{module.__name__} is public but has no __all__, so its functions can't be listed")
    kernels = list(getattr(module, "__kernels__", KERNELS))
    entries = []
    for name in sorted(exported):
        function = getattr(module, name)
        if not inspect.isfunction(function):
            continue
        entries.append(
            {
                "module": module.__name__,
                "name": name,
                "signature": _signature(function),
                "summary": _summary(function),
                "kernels": kernels,
            }
        )
    return entries


def listing() -> dict[str, Any]:
    """The listing: ``functions``, each public function by module and then name."""
    return {"functions": [entry for module in _public_modules() for entry in _functions(module)]}


def render() -> bytes:
    """The listing's bytes as the committed file holds them."""
    return (json.dumps(listing(), indent=2, sort_keys=True) + "\n").encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    """Write the listing to ``LISTING``, or to the one path ``argv`` names."""
    arguments = sys.argv[1:] if argv is None else argv
    target = Path(arguments[0]) if arguments else LISTING
    target.write_bytes(render())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
