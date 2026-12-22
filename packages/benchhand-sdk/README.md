# benchhand-sdk

The part SDK of benchhand: what a part's `model.py` imports to build its geometry, in CadQuery or build123d (spec 016, FR-043 to FR-049).

benchhand-sdk is MPL-2.0 and has no dependency of its own. The kernel comes from the environment the model runs in, and loads only when an edit runs: every module imports without loading one. benchhand publishes it to PyPI with each release, at benchhand's exact version, so a standalone build123d script can pin it (FR-050, FR-054).

## Safe edits

```python
from benchhand_sdk.safe import safe_cut, safe_fuse, safe_intersect

body = safe_cut(body, hole, slot)  # one Boolean, every tool at once
body = safe_fuse(body, boss)
web = safe_intersect(body, envelope)
```

Each takes raw OCCT shapes or CadQuery or build123d ones, in any mix, and returns its result at the level of its first argument: a new workplane for a CadQuery workplane, a `Part` for a build123d part or part builder. It checks its inputs in argument order and its result's volume against the bounds its inputs allow, with a slack of 1e-7 of the largest volume compared and never less than one millionth of a cubic millimetre. A refused edit raises `SafeEditError`, a `ValueError`, and accepts no result: a cut that adds volume, a fuse smaller than its largest input, an empty result, an invalid B-rep, or overlapping solid members. The rules are in `benchhand_sdk/safe.py`.

## Reporting values

```python
from benchhand_sdk.report import report

report(width=3.0, holes=[12.0, 24.0], finish="anodised")
```

`report` hands named values to the part's build record, under `report` (FR-013). A value is a number, a boolean, a string of at most 1,000 characters or a list of at most 64 numbers, under a lower-case name; a part reports at most 64 names and 102,400 bytes of JSON. Anything else raises `ValueError` at the call. What a model prints is not reported: it goes to the build job's log under the part's number. A list is copied at the call, so changing it afterwards changes nothing reported.

A kernel worker builds one part after another in the same process. A thread that `build()` starts must finish before `build()` returns: a helper still running when the part ends can print into the next part's log, or add an OCCT message to the next part's warnings.

## Fillets

```python
from benchhand_sdk import fillet_edge

body = fillet_edge(body, seat_edge, 2.0, functional=True, name="seat")  # refused: raises, body unchanged
body = fillet_edge(body, rim_edge, 1.0, retries=2, name="rim")  # may take 0.5 or 0.25 mm, and says so
```

A functional fillet has its one radius: when the kernel refuses it the kernel's failure is raised, so the build fails with a finding and the model is left as it was (FR-047). A cosmetic fillet halves its radius `retries` times, within `min_radius` when given, and logs the radius it got; when every attempt is refused it logs that and returns the shape unchanged. `carry_warnings(build)` adds those warnings to the part's result (FR-046).

## Holes, components and fonts

- `holes.holes(shape)` lists the bores of a shape, and `holes.bore_walls(shape)` the faces it measured. A bore whose rim at an end is no full circle perpendicular to its axis, such as one drilled at an angle to its face, raises `HoleError` naming the bore, since its entry and depth can't be measured exactly.
- `bind(shape, declared, features)` binds each disconnected solid of a manufacturing state to one declared component, by witness point, feature locator or multiplicity, and raises `BindingError` when it would have to guess. The members of a multiplicity are shortlisted by their volume, area and principal moments, then each is moved onto the bound one and must leave no symmetric difference.
- `font_path(path, sha256=None)` gives the path of the font a part's text uses, to pass to the kernel's text call. A standalone model passes its own font path. A missing path or a file the kernel can't load raises `FontError`, with a message that names the path. No system font is ever used (FR-027).

## Printed threads (build123d only)

```python
from benchhand_sdk.threads import ThreadCalibration, ThreadProfile, printed_thread

rod = printed_thread(
    10.0,
    1.5,
    12.0,
    profile=ThreadProfile(92.0),  # the process profile's included angle, 92 degrees or more
    calibration=ThreadCalibration(0.2),  # the printer's radial allowance in mm, 0 or more
    expected_volume_change_mm3=77.1289,  # what the ridge adds to the core
    tolerance_mm3=0.01,
)
```

`benchhand_sdk.threads` exists in the build123d environment only: importing it under CadQuery raises an `ImportError` that says so (FR-048). Every input is a finite number in millimetres or degrees, checked before any kernel call: a missing calibration is `sdk.thread_calibration_missing`, and any other bad value, such as an angle under 92 degrees, is `sdk.thread_input_invalid`. The guard has no switch: the result must be one valid solid whose volume change is within the tolerance of the expected one, or `sdk.thread_guard_failed` is raised and nothing is returned.

## Tests

Most tests need a kernel, so they run in each kernel provider's environment:

```sh
task kernel-test -- cadquery packages/benchhand-sdk/tests
task kernel-test -- build123d packages/benchhand-sdk/tests
```

The workspace run skips them and runs `tests/test_imports.py`, which imports every module without a kernel, and the fillet cases that use a stand-in shape.
