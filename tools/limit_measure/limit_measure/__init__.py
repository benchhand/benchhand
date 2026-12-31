# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The limit measurement: the run of bead bhn-3muc.1 (spec 009, FR-071; ADR-0024). It measures the limits that
have built code, on a copy of a project record and on synthetic worst cases built to each bound, and prints the
registry's entries with the fixed constants beside them. It is a dev tool, not packaged. Run it as::

    PYTHONPATH=tools/limit_measure:tools/strict_yaml uv run python -m limit_measure --record-copy <copy of a project with hw/>
"""
