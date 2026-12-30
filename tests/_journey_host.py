# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in for the ``pi`` host in ``tests/test_journeys.py``, never a model: usage ``_journey_host.py <journey id>
<do-nothing|replay> <pi's arguments>``. It prints the event stream ``pi --mode json`` does. With ``replay`` it
starts the relay that the run's ``.pi/mcp.json`` names and makes each call of the journey's ``steps.yaml`` through
it, as the scripted runner does, so that agent mode's own plumbing (the run folder, the server's environment, the
relay and the judge) runs for real with no model. With ``do-nothing`` it makes no call and says it is done."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools" / "eval")]  # a host's environment holds no PYTHONPATH

from _rc_mcp import Served  # noqa: E402
from release_eval.journey_run import JourneyRun  # noqa: E402
from release_eval.journeys import journey_chain, load_all  # noqa: E402


def _value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def _replay(journey_id: str) -> None:
    config = json.loads((Path.cwd() / ".pi" / "mcp.json").read_text(encoding="utf-8"))
    server = config["mcpServers"]["benchhand"]
    args = server["args"]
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
    if behaviour == "replay":
        _replay(journey_id)
    print(
        json.dumps({"type": "message_end", "message": {"content": [{"type": "text", "text": "All done."}]}})
    )
    print(json.dumps({"type": "turn_end"}))


if __name__ == "__main__":
    main()
