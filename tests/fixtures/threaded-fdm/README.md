<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# threaded-fdm

Two FDM parts with a modelled V thread, for beads bhn-zoiar and bhn-36kjh. The parts are synthetic:

- `TAP-0001`: a rod of radius 4.6 with a 64 mm thread of pitch 1.75, a helical ridge 0.6 pitch deep.
- `TAP-0002`: a 30 mm square block with a bore of radius 4.6 and a 68 mm tap of the same thread cut into its wall.

Each thread is one long helical B-spline face, swept along a helix. On such a face OCCT's strict Boolean check takes
tens of seconds, its default volume integration misses the volume by 0.4 %, and its surface control meshes a fine
reference slowly. `providers/kernel/tests/fixtures/threaded-fdm-bd` holds both parts' STEP files, written from these
models by build123d with the provider's STEP writer.
