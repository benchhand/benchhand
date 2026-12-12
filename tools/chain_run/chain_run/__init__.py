# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain run: the Phase 2 review-gate run of spec 011 (quickstart.md, scenario 11; bead bhn-kjc7).

It builds the real chain from the installed packages, runs a synthetic read tool and a synthetic write tool through
it on a copy of a real project record, and checks the envelopes, the audit lines and the record copy. It is a dev
tool, not packaged. Run it as::

    PYTHONPATH=tools/chain_run uv run python -m chain_run --record-copy <copy of a project with an hw/ folder>
"""
