# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand-sdk: the part SDK a model.py imports (spec 016, FR-043).

:mod:`benchhand_sdk.safe` holds the safe Booleans, ``safe_cut``, ``safe_fuse`` and ``safe_intersect``, and
:mod:`benchhand_sdk.report` the ``report(...)`` hook that hands a part's values to its build record. No module
loads a kernel when it is imported: OCP, CadQuery and build123d load only when an edit runs, from the environment
the model runs in.
"""
