# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM process plugin (design-v8.7 §6 FDM)."""

from benchhand_core.process.fdm.hints import hints_document
from benchhand_core.process.fdm.plugin import FdmPlugin

__all__ = ["FdmPlugin", "hints_document"]
