# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand's MCP server (spec 014): the transports, and the job thread its job tools run on.

``serve()``, the entry spec 009's launcher hands over to, isn't built yet (plan, B2). An edge module here reaches
a tool body only through ``benchhand_core.middleware``, the gate (spec 011, FR-022)."""
