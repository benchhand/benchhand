# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The reference provider: ``python provider.py``, the example the "Writing a provider" guide cites.

It serves one hook, ``cli/run``, with one command, ``probe``. ``probe`` echoes its command and arguments back,
in the result's ``output`` and in an ``echo.json`` artifact. The arguments pick what a call does:

- no flag answers ``pass``;
- ``--outside`` answers coverage ``unknown`` with a reason, as a hook does for an input it can't assess;
- ``--slow`` works until the host cancels it, then answers ``request-cancelled``;
- ``--barrier`` answers only once ``MAX_IN_FLIGHT`` calls with it are in flight together, which shows that the
  provider takes as many requests at once as its ``initialize`` reply declares. A call that waits
  ``BARRIER_WAIT_SECONDS`` without the others fails with ``internal-error``, well inside the hook's deadline, so
  calls served one after another can never pass as overlapping ones.

The runtime does the rest: framing, the lifecycle, cancellation, progress and the writes under ``outDir``.
``benchhand-provider.toml`` beside this file is the manifest. ``just provider-conformance`` checks it with the
conformance kit, with ``conformance-inputs.json`` as the kit's inputs. The kit starts the provider in a scratch
folder, so a command line of your own names this file by its absolute path.
"""

from __future__ import annotations

import json
import threading

from benchhand_provider import (
    CliRunParams,
    Context,
    Coverage,
    HookResultBase,
    Needs,
    ProtocolError,
    Provider,
    ProviderOptions,
)

MAX_IN_FLIGHT = 4
"""How many requests the provider takes at once; ``benchhand-provider.toml`` doesn't repeat it, the
``initialize`` reply states it."""
BARRIER_WAIT_SECONDS = 10.0
"""The longest a ``--barrier`` call waits for the others: well under the 300 s deadline of ``cli/run``
(protocol section 8), and far longer than the others take to arrive when they really are in flight together."""
SLOW_WAIT_SECONDS = 60.0
"""The longest a ``--slow`` call works before it answers on its own."""

provider = Provider(
    "echo",
    "1.0.0",
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        max_in_flight=MAX_IN_FLIGHT,
    ),
)

_arrivals = threading.Condition()
_arrived = 0


def _wait_for_the_others(ctx: Context) -> None:
    """Count this call in, then wait until ``MAX_IN_FLIGHT`` calls are in. A call the host cancels, or that
    waits ``BARRIER_WAIT_SECONDS`` in vain, counts itself out again and fails."""
    global _arrived  # noqa: PLW0603 - the count is shared by the request threads
    with _arrivals:
        _arrived += 1
        _arrivals.notify_all()
        _arrivals.wait_for(lambda: _arrived >= MAX_IN_FLIGHT or ctx.cancelled, BARRIER_WAIT_SECONDS)
        in_flight = _arrived
        if in_flight < MAX_IN_FLIGHT:
            _arrived -= 1
    ctx.raise_if_cancelled()
    if in_flight < MAX_IN_FLIGHT:
        raise ProtocolError(
            "internal-error",
            f"only {in_flight} of {MAX_IN_FLIGHT} --barrier calls were in flight together "
            f"within {BARRIER_WAIT_SECONDS:g} s",
        )


@provider.cli("probe")
def probe(params: CliRunParams, ctx: Context) -> HookResultBase:
    args = params.input.args
    if "--barrier" in args:
        _wait_for_the_others(ctx)
    if "--slow" in args:
        ctx.wait_cancelled(SLOW_WAIT_SECONDS)
        ctx.raise_if_cancelled()
    echoed = {"command": params.input.command, "args": args}
    artifacts = []
    if ctx.artifacts:
        body = json.dumps(echoed, sort_keys=True).encode()
        artifacts.append(ctx.write_artifact("echo.json", body, "application/json", "report"))
    if "--outside" in args:
        coverage = {"status": "unknown", "reason": "the input is outside what this provider covers"}
    else:
        coverage = {"status": "pass"}
    return HookResultBase(coverage=Coverage.model_validate(coverage), artifacts=artifacts, output=echoed)


if __name__ == "__main__":
    provider.run()
