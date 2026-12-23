# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of doctor: the checks of benchhand doctor.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "doctor.freecad.probe_output": "the FreeCAD version probe wrote more than its output cap, so FreeCAD's state is unknown",
    "doctor.freecad.probe_timeout": "the FreeCAD version probe didn't end within its time limit, so FreeCAD's state is unknown",
    "doctor.git.probe_output": "the git version probe wrote more than its output cap, so git's state is unknown",
    "doctor.git.probe_timeout": "the git version probe didn't end within its time limit, so git's state is unknown",
    "doctor.uv.probe_output": "the uv probe wrote more than its output cap, so uv's state is unknown",
    "doctor.uv.probe_timeout": "the uv probe didn't end within its time limit, so uv's state is unknown",
}
