# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One build in a process of its own: ``python build_in_process.py '<json>'``, for the tests of builds across
processes. The JSON holds ``uv``, ``cache``, ``request`` (the ``BuildRequest`` fields), ``ready`` and ``go``: the
process creates the file ``ready`` when it is set up, waits for the file ``go``, builds, and prints one JSON line,
``{"key", "built"}`` or ``{"failed", "state"}``."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from benchhand_core.providers.environments.builder import (
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)

config = json.loads(sys.argv[1])
fields = config["request"]
request = BuildRequest(
    fields["provider"], fields["requires_python"], tuple(fields["dependencies"]), fields.get("lock")
)
builder = EnvironmentBuilder(config["uv"], Path(config["cache"]))
Path(config["ready"]).touch()
while not Path(config["go"]).exists():
    time.sleep(0.01)
try:
    built = builder.build(request)
    print(json.dumps({"key": built.key.digest, "built": built.built}), flush=True)
except EnvironmentBuildFailure as failure:
    print(json.dumps({"failed": str(failure), "state": failure.state}), flush=True)
