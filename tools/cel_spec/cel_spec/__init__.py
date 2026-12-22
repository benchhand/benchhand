# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CEL specification's simple tests on both engines, against committed failure baselines (spec 002, FR-037,
SC-008; bead bhn-mol-s83.1).

The suite is the research's subset, 1,640 of cel-spec's 2,344 simple tests, in protobuf JSON
(`tests/fixtures/cel/spec-simple/suite.json`). cel-go runs it through `tools/celcheck` (its `spec` command) and
cel-expr-python through the host's loaded scope, both in the environment of the shipped `flow.gate` profile. Each
engine has a baseline of the tests it fails, beside the suite. The run fails on a missing engine, a test that
fails and isn't in the baseline, and a baseline test that passes. Run it with `task cel-spec`.
"""
