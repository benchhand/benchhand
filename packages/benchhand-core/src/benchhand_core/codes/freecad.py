# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of freecad: the FreeCAD runtime (spec 015).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "fcstd.freecad_missing": "no supported FreeCAD serves cad-app/document-export on this host, so the build plans no FreeCAD document and cad.document is unknown, which a release can waive",
    "fcstd.label_collision": "two objects of a build's FreeCAD document would share a Label, such as a part titled so that its App::Part has its solid's Label, which FreeCAD would change with a suffix, so no cad-app/document-export request is sent",
    "fcstd.tree_mismatch": "a build's FreeCAD document reads back as another tree than its scene's, so cad.document fails, naming each object that differs, and the document isn't published",
    "freecad.addon_digest_mismatch": "a FreeCAD addon's commit archive doesn't hash to the sha256 its provider's lock pins, so nothing of it was extracted",
    "freecad.addon_extract_refused": "a FreeCAD addon's commit archive can't be extracted inside its staging folder",
    "freecad.addon_fetch_failed": "a FreeCAD addon's commit archive couldn't be fetched within its bounds",
    "freecad.document_too_large": "a cad-app/document-export reply advertises more than 1 GiB, the bound of its one document, or an artifact with no size, so the host copies none of it",
    "freecad.download_digest_mismatch": "a FreeCAD download doesn't hash to the sha256 the version list pins, so nothing of it was unpacked",
    "freecad.download_failed": "a FreeCAD download couldn't be fetched or installed, and its staging was removed",
    "freecad.download_limit": "a FreeCAD download passed the fixed time or byte limit of the download step, or the step waited past its deadline for another installer",
    "freecad.install_unconfirmed": "a FreeCAD download was published in the managed folder, but the folder couldn't be synced after it, so the install may not survive a system crash",
    "freecad.lock_abi_mismatch": "a FreeCAD provider's lock pins a distribution with no wheel that FreeCAD's Python accepts",
    "freecad.staging_left": "a staging folder of the FreeCAD download step couldn't be removed, or its version lock is a link, so it was left",
    "freecad.version_list_invalid": "the FreeCAD version list breaks its contract or lists a version or a platform twice, so it offers nothing",
}
