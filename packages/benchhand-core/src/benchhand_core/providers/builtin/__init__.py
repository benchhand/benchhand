# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The built-in providers' manifests, as package data: one `<provider>/benchhand-provider.toml` each.

`task provider-conformance` runs the conformance kit against every manifest found here (spec 010 FR-060).
"""

SHIPPED: tuple[str, ...] = ("dynamics-mujoco", "freecad", "sheet-flatmat", "solver-calculix", "topopt-scikit")
"""The folder of each built-in provider this package ships."""
