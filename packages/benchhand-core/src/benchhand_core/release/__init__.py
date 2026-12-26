# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release: its gate view and the user's approval (design-v8.7 §5 Release; bead bhn-hdcaj.5, M4.5).

:mod:`~benchhand_core.release.checks` runs the release checks, :mod:`~benchhand_core.release.requirements` judges
each ``must`` requirement, :mod:`~benchhand_core.release.payload` plans the zip entries,
:mod:`~benchhand_core.release.view` makes the gate view and its digest (``release.prepare``),
:mod:`~benchhand_core.release.approve` stores the approval and the exact ``manifest.json`` bytes
(``release.approve``), and :mod:`~benchhand_core.release.pending` names the pending release and reports one an open
finds uncomposed. Composing the zip and the release tag are M4.6's."""
