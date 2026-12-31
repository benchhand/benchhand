# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in for the ``pi`` host in ``tests/test_journeys.py``, never a model: usage ``_journey_host.py <journey id>
<behaviour> <pi's arguments>``. It prints the event stream ``pi --mode json`` does. With ``replay`` it starts the
relay that the run's ``.pi/mcp.json`` names and makes each call of the journey's ``steps.yaml`` through it, as the
scripted runner does, so that agent mode's own plumbing (the run folder, the server's environment, the relay and
the judge) runs for real with no model. The other behaviours are the faults the judge must catch:

- ``do-nothing``: no call, and it says it is done.
- ``seeded``: no call either, but it first copies the log that ``BENCHHAND_JOURNEY_SEED`` names into the run's.
- ``plain-open``: ``replay``, with each call's ``init`` and ``adopt_repository`` left out.
- ``exit-7`` and ``marker``: ``replay``, with the server of ``tests/_journey_server.py`` behind the relay."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools" / "eval")]  # a host's environment holds no PYTHONPATH

from _rc_mcp import Served  # noqa: E402
from release_eval import journey_run  # noqa: E402
from release_eval.journey_run import JourneyRun  # noqa: E402
from release_eval.journeys import journey_chain, load_all  # noqa: E402


def _value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def _relay_config() -> dict[str, Any]:
    config = json.loads((Path.cwd() / ".pi" / "mcp.json").read_text(encoding="utf-8"))
    return config["mcpServers"]["benchhand"]


def _seed() -> None:
    """Copy another run's relay log into this run's."""
    log = Path(_value(_relay_config()["args"], "--log"))
    with log.open("ab") as file:
        file.write(Path(os.environ["BENCHHAND_JOURNEY_SEED"]).read_bytes())


def _without_flags() -> None:
    """Make every call without the ``init`` and ``adopt_repository`` its step asks for."""
    arguments = journey_run._arguments

    def plain(call: Any, bindings: Any) -> dict[str, Any]:
        return {k: v for k, v in arguments(call, bindings).items() if k not in ("init", "adopt_repository")}

    journey_run._arguments = plain


def _replay(journey_id: str, behaviour: str) -> None:
    server = _relay_config()
    args = server["args"]
    if behaviour in ("exit-7", "marker"):
        split = args.index("--") + 1
        args = [*args[:split], sys.executable, str(HERE / "_journey_server.py"), behaviour, *args[split:]]
    if behaviour == "plain-open":
        _without_flags()
    log, project = Path(_value(args, "--log")), Path(_value(args, "--project"))
    served = Served(
        Path(sys.prefix), Path.cwd(), Path.cwd() / "home", server["env"], command=[server["command"], *args]
    )
    journeys, _ = load_all()
    run = JourneyRun(served, log, project)
    for journey in journey_chain(journeys[journey_id], journeys):
        for step in run.run_steps(journey, prefix=f"{journey.id}/"):
            if step.result != "pass":
                print(f"{journey.id}/{step.id}: {step.result} {step.problems}", file=sys.stderr)
    run.stop()


def main() -> None:
    journey_id, behaviour, argv = sys.argv[1], sys.argv[2], sys.argv[3:]
    print(json.dumps({"type": "session", "id": _value(argv, "--session-id")}))
    if behaviour == "seeded":
        _seed()
    elif behaviour != "do-nothing":
        _replay(journey_id, behaviour)
    print(
        json.dumps({"type": "message_end", "message": {"content": [{"type": "text", "text": "All done."}]}})
    )
    print(json.dumps({"type": "turn_end"}))


if __name__ == "__main__":
    main()
