# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in for a kernel provider, for ``test_pool.py``: ``python pool_provider.py SPEC.json`` runs the spec's
parts through a ``Pool`` and prints the part numbers it got back. The test kills it while its workers run."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from benchhand_kernel.pool import PartJob, Pool
from worker_groups import append_to, recording_popen

spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
subprocess.Popen = recording_popen(append_to(Path(spec["groups"])))  # type: ignore[misc]
pool = Pool(Path(spec["out"]), "pool_work:build_part", workers=spec["workers"], sys_path=[spec["here"]])
outcomes = pool.run([PartJob(each["pn"], each["request"]) for each in spec["jobs"]])
print(json.dumps([each.pn for each in outcomes]))
