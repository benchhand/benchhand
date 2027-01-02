# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of doctor: the checks of benchhand doctor.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "doctor.check.fail": "a doctor check no other code names failed",
    "doctor.check.unknown": "a doctor check no other code names couldn't be assessed",
    "doctor.check.warn": "a doctor check no other code names gave a warning",
    "doctor.config.fail": "the configuration failed",
    "doctor.config.unknown": "the configuration couldn't be assessed",
    "doctor.config.warn": "the configuration gave a warning",
    "doctor.doctor_source.fail": "a check source the doctor refused to run failed",
    "doctor.doctor_source.unknown": "a check source the doctor refused to run couldn't be assessed",
    "doctor.doctor_source.warn": "a check source the doctor refused to run gave a warning",
    "doctor.fea.solver.fail": "the FEA solver check failed",
    "doctor.fea.solver.unknown": "the FEA solver check couldn't be assessed",
    "doctor.fea.solver.warn": "the FEA solver check gave a warning",
    "doctor.freecad.fail": "FreeCAD failed",
    "doctor.freecad.probe_output": "the FreeCAD version probe wrote more than its output cap, so FreeCAD's state is unknown",
    "doctor.freecad.probe_timeout": "the FreeCAD version probe didn't end within its time limit, so FreeCAD's state is unknown",
    "doctor.freecad.unknown": "FreeCAD couldn't be assessed",
    "doctor.freecad.warn": "FreeCAD gave a warning",
    "doctor.git.fail": "git failed",
    "doctor.git.probe_output": "the git version probe wrote more than its output cap, so git's state is unknown",
    "doctor.git.probe_timeout": "the git version probe didn't end within its time limit, so git's state is unknown",
    "doctor.git.unknown": "git couldn't be assessed",
    "doctor.git.warn": "git gave a warning",
    "doctor.host.fail": "an agent host registration failed",
    "doctor.host.unknown": "an agent host registration couldn't be assessed",
    "doctor.host.warn": "an agent host registration gave a warning",
    "doctor.kernel.readback.fail": "the print kernel's environment can't read print files back",
    "doctor.kernel.readback.lock.fail": "the print kernel's lock installs no lib3mf (py-lib3mf on Linux arm64) or no trimesh on this platform, so a build reads no print file back",
    "doctor.kernel.readback.lock.unknown": "the print kernel's lock can't be read as its manifest names it",
    "doctor.kernel.readback.lock.warn": "the print kernel's lock check gave a warning",
    "doctor.kernel.readback.unknown": "whether the print kernel's environment can read print files back isn't known until a probe there succeeds",
    "doctor.kernel.readback.warn": "the print-file readback check gave a warning",
    "doctor.provider.environment.fail": "a provider's environment check failed",
    "doctor.provider.environment.unknown": "a provider's environment check couldn't be assessed",
    "doctor.provider.environment.warn": "a provider's environment check gave a warning",
    "doctor.provider.manifest.fail": "a provider's manifest check failed",
    "doctor.provider.manifest.unknown": "a provider's manifest check couldn't be assessed",
    "doctor.provider.manifest.warn": "a provider's manifest check gave a warning",
    "doctor.provider.manifests.fail": "the provider manifests failed",
    "doctor.provider.manifests.unknown": "the provider manifests couldn't be assessed",
    "doctor.provider.manifests.warn": "the provider manifests gave a warning",
    "doctor.provider.names.fail": "the provider names failed",
    "doctor.provider.names.unknown": "the provider names couldn't be assessed",
    "doctor.provider.names.warn": "the provider names gave a warning",
    "doctor.uv.fail": "uv failed",
    "doctor.uv.probe_output": "the uv probe wrote more than its output cap, so uv's state is unknown",
    "doctor.uv.probe_timeout": "the uv probe didn't end within its time limit, so uv's state is unknown",
    "doctor.uv.unknown": "uv couldn't be assessed",
    "doctor.uv.warn": "uv gave a warning",
    "doctor.viewer.threejs.fail": "the viewer's three.js bundle failed",
    "doctor.viewer.threejs.unknown": "the viewer's three.js bundle couldn't be assessed",
    "doctor.viewer.threejs.warn": "the viewer's three.js bundle gave a warning",
}
