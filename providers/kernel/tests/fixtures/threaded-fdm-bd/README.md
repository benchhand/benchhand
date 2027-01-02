<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# threaded-fdm-bd

The parts of `tests/fixtures/threaded-fdm`, the threaded rod `TAP-0001` and the tapped block `TAP-0002`, built by
build123d from their models and parameters and written with `benchhand_kernel.step.write_step`, for both kernel
suites, since the cadquery environment has no build123d. `test_threaded_parts.py` exports and measures them, and
`test_inspect.py` inspects the block.
