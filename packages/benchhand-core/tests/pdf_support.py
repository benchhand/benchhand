# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The recipient's PDF reader (``tests/_rc_pdf.py``, the standard library alone) for the core's tests: what each page
of a painted PDF shows, as a recipient reads it, not what its bytes happen to hold."""

from __future__ import annotations

import importlib.util
import sys
from functools import cache
from types import ModuleType

from repo_support import CHECKOUT

READER = CHECKOUT / "tests" / "_rc_pdf.py"


@cache
def _reader() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_rc_pdf", READER)
    assert spec is not None and spec.loader is not None, READER
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


def page_texts(pdf: bytes) -> list[str]:
    """The text of each page of ``pdf``, in page order."""
    return list(_reader().page_texts(pdf))
