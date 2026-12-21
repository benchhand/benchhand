# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage run: the Phase 2 review-gate run of spec 003 (quickstart.md, scenario 11; bead bhn-nsrm).

It copies a record into a temporary git repository as `design/`, runs the storage setup, writes a staged build
with the staged-build writer (Phase 2 has no kernel provider) and two staged check results, seals, verifies, edits
a record file, verifies again, clones the repository, verifies the clone and runs `git status` in both. It is a
dev tool, not packaged. Run it as::

    PYTHONPATH=tools/storage_run uv run python -m storage_run --record-copy <copy of a record folder>

With `--through-chain` it stops after the setup, calls `version.parts` and `version.seal` through spec 011's registry
and chain (the seal in the call and as a job), and checks each envelope against its bundled output schema (spec 003
Phase 3 review gate, bead bhn-mol-9jv.5).

With `--collect` the run seals, collects garbage, seals again and collects again instead, and shows what collection
keeps and removes (spec 003 Phase 4 review gate, bead bhn-mol-9jv.6). The two flags are different runs and are
refused together.

A prototype `hw/` record is refused by the setup unless `--convert-prototype` converts it first.
"""
