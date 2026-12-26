# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand serve``: a standalone loopback preview host for a project's kept builds (spec 009, FR-003; owner
decision of 2026-12-24; bead bhn-dvcjf.10).

The viewer and the report are offline files of each build tree (design-v8.7 §10; M4.1, M4.2). This host lists the
saved versions of one project and serves the files of their kept builds over HTTP on ``127.0.0.1``, read-only
(:mod:`~benchhand_core.preview.kept` judges the builds, :mod:`~benchhand_core.preview.host` serves them)."""
