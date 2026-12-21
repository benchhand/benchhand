# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-sdk: the part SDK a model.py imports (spec 016, FR-043).

- :mod:`benchhand_sdk.safe`: the safe Booleans, ``safe_cut``, ``safe_fuse`` and ``safe_intersect``.
- :mod:`benchhand_sdk.fillets`: ``fillet_edge``, the fillet rule (FR-047).
- :mod:`benchhand_sdk.holes`: ``holes`` and ``bore_walls``, the bores of a shape, read as ``holes.holes(shape)``,
  and ``HoleError``, a bore it refuses to measure.
- :mod:`benchhand_sdk.components`: ``bind``, a part's solids bound to its declared components.
- :mod:`benchhand_sdk.fonts`: ``font_path``, the pinned font of a part's text (FR-027).
- :mod:`benchhand_sdk.warnings`: the kernel's Boolean warnings, and ``carry_warnings``, the SDK's warnings in a
  part's result (FR-046).
- :mod:`benchhand_sdk.report`: the ``report(...)`` hook that hands a part's values to its build record.

The names below are the stable imports; the modules are imported as ``benchhand_sdk.<module>``. No module loads a kernel when it is imported: OCP, CadQuery and build123d
load only when an edit runs, from the environment the model runs in. The printed-thread helper,
``benchhand_sdk.threads``, is the one module that needs a kernel to import, and it is build123d's only (FR-048).
"""

from . import components as components
from . import fillets as fillets
from . import fonts as fonts
from . import holes as holes
from . import safe as safe
from . import warnings as warnings
from .components import BindingError, bind
from .fillets import fillet_edge
from .fonts import FontError, font_path
from .holes import HoleError
from .safe import SafeEditError, safe_cut, safe_fuse, safe_intersect
from .warnings import carry_warnings

__all__ = [
    "BindingError",
    "FontError",
    "HoleError",
    "SafeEditError",
    "bind",
    "carry_warnings",
    "fillet_edge",
    "font_path",
    "safe_cut",
    "safe_fuse",
    "safe_intersect",
]
