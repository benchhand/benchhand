# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider conformance run (spec 010 FR-060, SC-001): the kit's provider half against every built-in provider
and the reference provider. Run it as `just provider-conformance`, which calls::

    PYTHONPATH=tools/provider_conformance uv run python -m provider_conformance
"""
