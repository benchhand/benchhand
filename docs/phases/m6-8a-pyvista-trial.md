<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.8a: the PyVista trial in `solver-calculix`

Bead bhn-bn3w.9.22. Design-v8.8 §M6.8 (the design file isn't on the build host; the bead's text is the source). A trial: PyVista 0.49.3 and VTK 9.7.3 in the solver provider's environment only, drawing the von Mises stress on the deformed mesh to a PNG. Nothing calls the render yet, and no hook writes an image. A render is a picture for a person. It is never evidence of a check and earns no credit.

## What landed

- `providers/solver-calculix/src/benchhand_solver_calculix/render.py`. `render(mesh, fields, out)` takes the parsed MSH and the `.frd` fields that `results.fields` gives, builds a VTK unstructured grid of the tetrahedra (linear, or quadratic with gmsh's last two mid-side nodes swapped into VTK's order), moves each node by the displacement, colours it by the von Mises stress at the node, and writes an 800 by 600 PNG, drawn offscreen. The displacement is scaled so the largest one is a tenth of the bounding diagonal, so the picture shows where the part bends and never by how much. A mesh with no tetrahedron, a node without a displacement or a stress, and a value that isn't finite are `RenderError`.
- The `render` extra of the provider (`pyvista==0.49.3`, `vtk==9.7.3`) and the same two pins in its `dev` group, so its tests run them. The shipped lock (`uv export --no-dev`, `lock.py`) leaves extras out, so `requirements.txt` and the manifest's `sha256` are unchanged and no host builds PyVista into the provider's environment yet.
- An import-linter contract, "No package loads PyVista or VTK", over `benchhand`, `benchhand_core`, `benchhand_provider` and `benchhand_contracts`. `rg -n 'import pyvista' packages/` finds nothing.
- `tests/test_render.py`, and two CI changes: the macOS job runs it, and the heavy tier's provider job installs Mesa's EGL when the runner lacks `libEGL.so.1`.

## The three figures

Measured on one Linux x86-64 host (Amazon Linux 2023, glibc 2.34, CPython 3.13.18), VTK's EGL window on Mesa 24.2.6 with the llvmpipe software renderer, no display. The mesh is a synthetic 100 by 10 by 10 mm bar of linear tetrahedra with a cantilever's displacement and stress written by formula. No ccx ran: the host has no ccx and no working gmsh, so no solve of the fea-beam was drawn. The render's cost depends on the surface and the image, not on the solve, but these are not the fea-beam's numbers.

| Mesh | Nodes | Tetrahedra | First render in a process | Later renders |
| --- | --- | --- | --- | --- |
| coarse | 99 | 240 | 1.77 s | 0.09 s |
| medium | 1,025 | 3,840 | 0.74 s | 0.09 s |
| fine | 12,221 | 60,000 | 0.81 to 0.84 s (three fresh processes) | 0.17 s |

The first render includes creating the EGL context. The import of PyVista and VTK, about 1 to 2 s, comes before it and isn't in these times.

Determinism. On Linux x86-64 with EGL and llvmpipe, five renders in one process and one render in each of three fresh processes gave the same bytes: sha256 prefix `281572828169648b` for the fine mesh, and the same across runs for the other two. That is one host, one Mesa and one VTK. `test_two_renders_of_the_same_results_write_the_same_bytes` asserts the same on every Linux CI run, and the macOS job now runs it too. On macOS arm64 (`macos-latest`, CPython 3.13.17, the nightly of 2026-12-31, `macos.yml` run 52953669079) all 12 cases of `tests/test_render.py` passed in 24 s, the same-bytes case among them: two renders of the same results wrote the same bytes. The run logs no hash, so there is no macOS digest to compare with the Linux one, and the test doesn't compare across hosts. An OSMesa build (the `vtk-osmesa` wheel) wasn't tried: VTK 9.7.3's PyPI wheel picked EGL by itself when `DISPLAY` was empty, and PyPI has no `vtk-osmesa` 9.7.3.

Wheel size. The extra adds 26 distributions to the provider's environment on Linux x86-64 (28 on macOS arm64, with `pyobjc-core` and `pyobjc-framework-cocoa`), from `uv.lock`:

| Platform | Wheels added (CPython 3.12 and 3.13 agree) | Largest |
| --- | --- | --- |
| Linux x86-64 | 178.0 MiB | vtk 133.2, numpy 15.0, matplotlib 9.4 |
| macOS arm64 | 132.6 MiB | vtk 98.2, numpy 10.3, matplotlib 8.9 |

One distribution, `pyvista-validation`, has only a source archive in the lock and is counted at that size. Installed, `vtkmodules` is 565 MB, matplotlib 30 MB and numpy 33 MB. The provider's own wheel stays the same size: it holds source only, and `render.py` is one more file in it. VTK is what costs: three quarters of the download.

## Verification

The trial ran as the tests do, with `uv run --project providers/solver-calculix` on the locked environment. `tests/test_render.py` and `tests/test_wheel.py`, 12 cases, passed. The image of the medium mesh looks right: the bar bends in Z, the stress is zero at the neutral axis and the free end, and the scale bar reads 0 to 50 MPa.

## Accepted (bhn-7np5b)

The owner accepted the trial on 2026-12-25 (OWNER-REVIEW Q1): FEA stress images ship in a normal install. `pyvista==0.49.3` and `vtk==9.7.3` moved from the `render` extra into the provider's `dependencies`, the extra is gone, and `lock.py` wrote them, with 28 other distributions (17 pins before, 47 now), into the shipped lock and the manifest's `sha256`. M6.8b (bhn-bn3w.9.23) wires the image into the build, the report and the zip. The trial's own macOS step is gone from `macos.yml`; `test_render.py` runs in the provider's macOS step beside `test_mesh.py` and `test_destinations.py`.

## Known gaps

- Nothing writes the image. A hook that does needs an artifact role in the contracts, and the owner's decision on the three figures first.
- No run on a Linux CI runner at the trial's time. Whether the hosted runner has Mesa's EGL is unknown: the new CI step installs it when `libEGL.so.1` is missing, and that is untested here.
- The figures come from a synthetic bar of 60,000 tetrahedra with an analytic field. The trial host had no ccx, so the fea-beam solve is drawn in M6.8b.
- PyVista and VTK pull numpy, matplotlib, pillow, pooch, requests and cyclopts into the provider's environment. The shipped lock doesn't carry them. Accepting the trial means moving the extra into `dependencies`, running `lock.py`, and passing the security job's licence and advisory scan over the new set.
