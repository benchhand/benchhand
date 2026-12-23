<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.19: collision model and joint kinematics in the kernel

Bead bhn-ni4ib.20. Design-v8.7 §6 (Motion sweeps, Kinematics and collision model) and §14 (M3.19). This bead lands before M3.11, which sweeps over this model and these fixtures [C-57].

## What landed

- **The build123d lock** (`providers/kernel/locks/build123d/`) pins build123d 0.14.0, python-fcl 0.7.0.11 and pin 4.1.0 [C-26]. The cadquery lock is unchanged.
  - bd_warehouse 0.4.0, its latest release, caps build123d below 0.14. Its main branch already allows 0.14. The lock project overrides the cap (`override-dependencies`). `test_pins.py`'s bd_warehouse audit still passes on 0.14.
- **`benchhand_kernel.collision`**: the tessellation at δ = 0.05 mm, recorded on every mesh and on the model, and one FCL bounding-volume tree per part, placed per occurrence. `nearest_first` orders pairs by mesh distance. It never clears one.
- **`benchhand_kernel.kinematics`**: the Pinocchio model of the joint table. Each revolute or prismatic joint sits at its `origin` and along its `axis` in the parent occurrence's frame, and each occurrence gets a frame. A fixed joint's child rides on its parent's joint.
- **`no_interference`'s pairs** (`op_interference`) run nearest first in the build123d provider. The rows keep the request's order, so a result is the same with FCL as without it. A pair is still cleared without the Boolean only when its bounds are apart (`measure.overlap_components`). The cadquery environment has no FCL, so there the pairs run in the order given.
- **The sweep fixtures**, under `tests/fixtures/`, are build123d projects that pass the three save checks:
  - `hinge-sweep` has two plates on a revolute hinge (`range = [-45, 90]`). The pin and the bushing overlap by 0.01 mm inside the `fit` region of IF-001, which contains the joint's origin. The moving plate meets the stop block at 60.0°.
  - `hinge-sweep-clear` is `hinge-sweep` without the block.
  - `hinge-sweep-lug` adds a 0.05 mm lug on the moving plate and a 0.05 mm stop sheet on the bushing's plate. They overlap at 30.5° and not at 30° or 31°.
  - `slider-sweep` has a carriage on a prismatic joint along a rail (`range = [-20, 30]`). The carriage meets an end stop after 20.0 mm.

## Licences of the new wheels

Each licence was read from the installed wheel's metadata and its licence file, in the environment built from the test lock on Linux x86-64.

| Wheel | Version | Licence | Licence file in the wheel |
|---|---|---|---|
| python-fcl | 0.7.0.11 | BSD | `python_fcl-0.7.0.11.dist-info/licenses/LICENSE` |
| pin | 4.1.0 | BSD-3-Clause | `pin-4.1.0.dist-info/licenses/LICENSE` |
| libpinocchio | 4.1.0 | BSD-3-Clause | `libpinocchio-4.1.0.dist-info/licenses/LICENSE` |
| coal | 3.0.3 | BSD-3-Clause | `coal-3.0.3.dist-info/licenses/LICENSE` |
| libcoal | 3.0.3 | BSD-3-Clause | `libcoal-3.0.3.dist-info/licenses/LICENSE` |
| eigenpy | 3.13.0 | BSD-2-Clause | `eigenpy-3.13.0.dist-info/licenses/LICENSE` |
| cmeel | 0.62.0 | BSD-2-Clause | `cmeel-0.62.0.dist-info/licenses/LICENSE` |
| cmeel-boost | 1.90.0 | BSL-1.0 (metadata) | none in the wheel |
| cmeel-urdfdom | 6.0.0 | BSD-3-Clause (metadata) | none in the wheel |
| cmeel-console-bridge | 1.0.2.3 | Zlib (metadata) | none in the wheel |
| cmeel-tinyxml2 | 11.0.0 | Zlib (metadata) | none in the wheel |
| cmeel-assimp | 6.0.5 | BSD-3-Clause (metadata) | none in the wheel |
| cmeel-octomap | 1.10.0 | BSD-3-Clause (metadata) | none in the wheel |
| cmeel-qhull | 8.0.2.1 | Qhull licence (no metadata field) | `cmeel_qhull-8.0.2.1.dist-info/licenses/qhull/COPYING.txt` |
| cmeel-zlib | 1.3.2 | Zlib | `cmeel.prefix/share/doc/zlib/zlib/LICENSE` |
| cython | 3.3.2 | Apache-2.0 (metadata) | none in the wheel |
| build123d | 0.14.0 | Apache-2.0 | `build123d-0.14.0.dist-info/licenses/LICENSE`, `NOTICE` |

Each of these is permissive and compatible with MPL-2.0. python-fcl declares Cython as a runtime requirement, so the lock holds it too.

## Verification

- `task kernel-test -- build123d providers/kernel/tests/kernel/test_collision_kinematics.py providers/kernel/tests/kernel/test_inspect.py providers/kernel/tests/kernel/test_pins.py`: 72 passed. `test_inspect.py` holds M3.3b's fit, overlap, embedded, void and nested cases, and they pass unchanged through the FCL order.
- The lock carries a cp312 wheel, or a pure-Python one, of every package for macOS arm64, Linux x86-64 and Linux arm64. The exceptions are lib3mf on Linux arm64 and py-lib3mf elsewhere, which build123d 0.14 selects by platform marker.

## Known gaps

- The kernel imports both libraries in a clean environment on Linux x86-64 only. macOS arm64 and Linux arm64 were not run: this host is Linux x86-64, and no CI job runs the kernel suites on macOS or on arm64.
- `bracket-sheet` is M4.11's project. The drawing test projects the spike's study bracket, BRK-0001, from `research/drawing-layer/drawing_layer/bracket.py`.
- A containment test that would clear a pair whose meshes are apart without the Boolean isn't built. The Boolean still runs on every pair whose bounds meet, which is the stricter side of C-02.
- The interference result doesn't carry δ. The sweep's result records it in M3.11, which owns that contract.
