# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs smoke: the Phase 2 review-gate run of spec 004 (quickstart.md section 7; bead bhn-f2xh).

It starts a short job and a long one through the job service on a copy of a real project record, from a process of
its own, with the real chain's finaliser. It kills that process outright while the long job runs, starts a new
service on the copy, and prints the service's start report and both jobs' answers. It is a dev tool, not packaged.
Run it as::

    PYTHONPATH=tools/jobs_smoke uv run python -m jobs_smoke <copy of a project folder>
"""
