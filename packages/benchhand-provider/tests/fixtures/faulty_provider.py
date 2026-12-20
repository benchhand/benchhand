# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider built on the runtime with one deliberate defect, chosen by ``argv[1]``, for the kit's tests.

Each mode is a defect a provider author can make with the runtime: the runtime can't prevent it, so the kit
must catch it. ``claims-early``, ``prints-at-startup``, ``returns-after-cancel`` and ``requires-*`` are
conformant and must pass (``prints-at-startup`` only while Python buffers its standard output).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import threading
from collections.abc import Callable
from pathlib import Path

if len(sys.argv) > 1 and sys.argv[1] == "claims-early":
    from benchhand_provider import claim_stdout

    claim_stdout()  # before anything that may write to standard output
    print("loading the faulty provider", flush=True)
if len(sys.argv) > 1 and sys.argv[1] == "prints-at-startup":
    print("loading the faulty provider")  # buffered while stdout is a pipe, unless python -u

from benchhand_provider import (
    CliRunParams,
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    InputUnsupported,
    Needs,
    Provider,
    ProviderOptions,
    contract,
)
from benchhand_provider import provider as runtime

MODE = sys.argv[1]

if MODE == "strict-extras":
    contract.receive = lambda definition, instance: (instance, contract.check(definition, instance))  # type: ignore[assignment]
if MODE == "drops-bad-responses":
    runtime._is_response = lambda message: True  # type: ignore[assignment]

REQUIRED = {
    "requires-cancel": ("cancel",),
    "requires-progress": ("progress",),
    "requires-artifacts": ("artifacts",),
}

provider = Provider(
    "faulty",
    "0.0.0",
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=MODE == "needs-network"),
        required_features=REQUIRED.get(MODE, ()),
    ),
)
NEVER = threading.Event()


def _nested(depth: int) -> dict[str, object]:
    """A dict whose nesting depth is ``depth``."""
    nested: dict[str, object] = {}
    for _ in range(depth - 1):
        nested = {"n": nested}
    return nested


def _passing(output: dict[str, object] | None = None) -> HookResultBase:
    return HookResultBase(coverage=Coverage.model_validate({"status": "pass"}), artifacts=[], output=output)


def _unknown_without_reason() -> HookResultBase:
    # The generated model can't express the schema's if/then; the runtime's validation catches it.
    return HookResultBase(coverage=Coverage.model_validate({"status": "unknown"}), artifacts=[])


def _raise(error: Exception) -> HookResultBase:
    raise error


def _flood(ctx: Context) -> HookResultBase:
    for _ in range(200):  # about 8 MB queued for a host that isn't reading
        ctx.log("info", "flood", data="x" * 40000)
    print("flooding", file=sys.stderr, flush=True)
    NEVER.wait()
    raise AssertionError("unreachable")


EARLY: dict[str, Callable[[Context], HookResultBase]] = {
    "unknown-without-reason": lambda ctx: _unknown_without_reason(),
    "deep-output": lambda ctx: _passing(_nested(70)),
    # The result itself is 64 deep, the limit; the reply around it is 65.
    "depth-64-result": lambda ctx: _passing(_nested(63)),
    "deep-error-detail": lambda ctx: _raise(InputUnsupported("too deep", detail=_nested(70))),
    "raises": lambda ctx: _raise(RuntimeError("a hook bug")),
    "crash": lambda ctx: os._exit(3),
    "floods": _flood,
}


def _defect(params: CliRunParams, ctx: Context) -> HookResultBase | None:
    """The early-return defects; None when the mode doesn't return early."""
    slow = "--slow" in params.input.args
    if MODE == "hang" and slow:
        NEVER.wait()  # ignores the cancel; the request stays pending
    if MODE == "returns-after-cancel" and slow:
        ctx.wait_cancelled(60)  # a single result after the cancel is allowed
    if MODE in EARLY:
        return EARLY[MODE](ctx)
    _write_defect(params)
    return None


def _write_defect(params: CliRunParams) -> None:
    root, out_dir = Path(params.project_root), Path(params.out_dir)
    writes = {
        "write-outside": root / "stray.txt",
        "edit-existing": root / "hw" / "product.yaml",
        "write-tmp": Path(os.environ["TMPDIR"]) / "stray.txt",
        "unlisted-file": out_dir / "unlisted.txt",
    }
    if MODE in writes:
        writes[MODE].write_text("written by the faulty provider", encoding="utf-8")
    if MODE == "delete-existing":
        (root / "benchhand.toml").unlink()
    if MODE == "fifo-in-out-dir":
        os.mkfifo(out_dir / "pipe")  # nobody ever writes to it: reading it would block
    if MODE == "deletes-earlier-out-dir":
        for sibling in out_dir.parent.iterdir():
            if sibling != out_dir:
                shutil.rmtree(sibling)


@provider.cli("probe")
def run(params: CliRunParams, ctx: Context) -> HookResultBase:
    early = _defect(params, ctx)
    if early is not None:
        return early
    if MODE == "stray-stdout":
        os.write(FRAMES_FD, b"hello\n")
    artifacts = []
    if ctx.artifacts or MODE == "ignores-artifacts-feature":
        path = Path(params.out_dir) / "out.txt"
        path.write_text("out", encoding="utf-8")
        digest = "0" * 64 if MODE == "bad-digest" else hashlib.sha256(b"out").hexdigest()
        artifact = ctx._describe(path, 3, digest, "text/plain", "report")
        artifacts.append(artifact)
    if MODE == "ignores-artifacts-feature":
        provider._granted |= {"artifacts"}  # get past the runtime's own guard
    return HookResultBase(coverage=Coverage.model_validate({"status": "pass"}), artifacts=artifacts)


if MODE == "kernel-hook":

    @provider.hook("kernel", "build")
    def build(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return HookResultBase(coverage=Coverage.model_validate({"status": "pass"}), artifacts=[])


FRAMES_FD = 1

if __name__ == "__main__":
    if MODE == "stray-stdout":
        # The runtime moves descriptor 1 to stderr; keep a duplicate of the real one to write junk to.
        FRAMES_FD = os.dup(1)
    provider.run()
