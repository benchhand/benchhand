# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A test-only ``cad-app`` provider on the FreeCAD job runner (spec 015, FR-056). Never shipped: only the test
manifest beside it declares its hooks.

It declares ``cad-app/drawing`` and ``cad-app/assembly``, two hooks so a test can give them two deadlines, and both
run ``cad_app_job.py`` through the production runner. It allows two requests in flight. The ``overlap`` input, which
the conformance kit sends to as many calls as ``maxInFlight``, waits until both are in flight before its job starts.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from benchhand_cad_app_freecad.runner import end_jobs, hook_result, run_job
from benchhand_provider import (
    Context,
    HookParamsBase,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
    claim_stdout,
)

JOB = Path(__file__).resolve().with_name("cad_app_job.py")
HOOKS = ("drawing", "assembly")
MAX_IN_FLIGHT = 2
OVERLAP_SECONDS = 60.0
ENVIRONMENT_VARIABLE = "BENCHHAND_FREECAD_TEST_ENVIRONMENT"
_overlap = threading.Barrier(MAX_IN_FLIGHT)


def hook(method: str, environment: Path) -> Callable[[HookParamsBase, Context], HookResultBase]:
    def run(params: HookParamsBase, ctx: Context) -> HookResultBase:
        if params.input.get("mode") == "overlap":
            _overlap.wait(OVERLAP_SECONDS)
        return hook_result(run_job(method, JOB, params, ctx, environment))

    return run


def selected_environment(provider: Provider) -> Path:
    """The folder the test selected, or an empty built-looking one that ``provider`` removes at its exit."""
    if named := os.environ.get(ENVIRONMENT_VARIABLE):
        return Path(named)
    folder = Path(tempfile.mkdtemp(prefix="freecad-test-environment-"))
    for name in ("site", "user", "Mod"):
        (folder / name).mkdir()
    provider.at_exit(lambda: shutil.rmtree(folder, ignore_errors=True))
    return folder


def main() -> None:
    claim_stdout()
    provider = Provider(
        "freecad-test",
        "0.0.0",
        ProviderOptions(
            needs=Needs(freecad=True, chromium=False, network=False), max_in_flight=MAX_IN_FLIGHT
        ),
    )
    provider.at_exit(end_jobs)
    environment = selected_environment(provider)
    for hook_id in HOOKS:
        provider.hook("cad-app", hook_id)(hook(f"cad-app/{hook_id}", environment))
    provider.run()
