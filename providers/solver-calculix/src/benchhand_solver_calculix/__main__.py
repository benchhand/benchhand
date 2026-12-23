# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m benchhand_solver_calculix``: serve the provider on standard input and output."""

from benchhand_solver_calculix.provider import provider

provider.run()
