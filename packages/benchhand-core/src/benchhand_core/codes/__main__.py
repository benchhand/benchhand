# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`python -m benchhand_core.codes`: print the registry as JSON (`benchhand_core.codes.main`)."""

import sys

from benchhand_core.codes import main

main(sys.argv[1:])
