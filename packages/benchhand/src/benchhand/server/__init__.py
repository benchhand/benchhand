# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand's MCP server (spec 014): the transports, and the job thread its job tools run on.

``serve.serve()`` is the entry ``benchhand mcp`` hands over to (M1.7, bead bhn-yxm1r.7). An edge module here
reaches a tool body only through ``benchhand_core.middleware``, the gate (spec 011, FR-022)."""
