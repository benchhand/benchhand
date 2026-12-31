# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The Phase 3 setup step source (spec 009, B5; research R8).

:class:`UvSource` plans a manual step for ``SetupPlanner`` to install uv when no ``uv`` is on the absolute ``PATH``
entries: the provider environments are built with it, and setup doesn't install it. The old layout's storage
source, which planned the managed files and the main line from ``design/product.yaml``, went with that layout
(M5.7 slice (f2)).

Setup installs no system libraries or browser (design-v8.7 section 13, ``env/``). A refusal names the
:class:`NotBuilt` exception, never a path or a value read from the host."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence

from benchhand_contracts.models.env.setup_schema import SetupStep

from benchhand_core.env.probe import resolve_program
from benchhand_core.env.setup import (
    SetupContext,
    StepOutcome,
)
from benchhand_core.providers.environments.builder import GET_UV

__all__ = ["NotBuilt", "UvSource"]

UV_STEP = "uv.install"
"""The manual step that installs uv, planned when no uv is on ``PATH``."""


class NotBuilt(RuntimeError):  # noqa: N818 - named for what it says, not as an error suffix.
    """A step that can't run here was run: a manual step is never run, so the step refuses (fail closed)."""


class UvSource:
    """The uv step: a manual step when no ``uv`` is on the absolute ``PATH`` entries of ``environ``, the caller's
    environment, and none when one is. benchhand builds every provider environment with uv and doesn't ship it, so
    the user installs it."""

    name = UV_STEP

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._environ = os.environ if environ is None else environ

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:  # noqa: ARG002 - the protocol's signature.
        if resolve_program("uv", self._environ) is not None:
            return []
        reason = (
            f"benchhand builds provider environments with uv, and no uv is on PATH: {GET_UV}, then run "
            "benchhand setup again."
        )
        return [
            SetupStep.model_validate(
                {
                    "id": UV_STEP,
                    "title": "Install uv yourself",
                    "reason": reason,
                    "kind": "manual",
                    "needs_freecad": False,
                    "state": "planned",
                }
            )
        ]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        # A manual step is never run (env/setup.py): reaching here is a bug, so it refuses.
        raise NotBuilt
