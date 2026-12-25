# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The built-in providers' manifests, as package data: one `<provider>/benchhand-provider.toml` each.

`task provider-conformance` runs the conformance kit against every manifest found here (spec 010 FR-060).
"""

SHIPPED: tuple[str, ...] = ("dynamics-mujoco", "freecad", "sheet-flatmat", "solver-calculix", "topopt-scikit")
"""The folder of each built-in provider this package ships. Discovery looks for each one's manifest in any built-in
folder, even when the provider's folder is missing, so restoring the folder later shows as a change: the provider
found instead, such as an entry point of the same name, is then refused rather than run."""
