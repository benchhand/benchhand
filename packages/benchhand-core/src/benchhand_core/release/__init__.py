# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release: its gate view, the user's approval, the zip and the release tag (design-v8.7 §5 Release; beads
bhn-hdcaj.5 and bhn-hdcaj.6, M4.5 and M4.6).

:mod:`~benchhand_core.release.checks` runs the release checks, :mod:`~benchhand_core.release.requirements` judges
each ``must`` requirement, :mod:`~benchhand_core.release.payload` plans the zip entries,
:mod:`~benchhand_core.release.view` makes the gate view and its digest (``release.prepare``),
:mod:`~benchhand_core.release.approve` stores the approval and the exact ``manifest.json`` bytes
(``release.approve``), :mod:`~benchhand_core.release.compose` composes the zip (:mod:`~benchhand_core.release.archive`)
and creates the release tag (:mod:`~benchhand_core.release.tag`) (``release.compose``), and
:mod:`~benchhand_core.release.pending` names the pending release and settles one an open finds."""
