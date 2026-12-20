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

## Tests

The safe edits' tests need a kernel, so they run in each kernel provider's environment:

```sh
just kernel-test cadquery -- packages/benchhand-sdk/tests/test_safe.py
just kernel-test build123d -- packages/benchhand-sdk/tests/test_safe.py
```

The workspace run skips them and runs `tests/test_imports.py`, which imports every module without a kernel.
