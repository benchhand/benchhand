# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m benchhand_sheet_flatmat``: serve the provider on standard input and output.

Standard output is claimed before flatmat is imported, because OCP writes its STEP statistics to descriptor 1.
"""

from benchhand_provider import claim_stdout

claim_stdout()

from benchhand_sheet_flatmat.provider import provider  # noqa: E402 - after claim_stdout

provider.run()
