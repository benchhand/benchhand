---
title: "Tutorial: an assembly with a mechanism"
description: A worked example of an assembly with a moving joint, existing and bought parts, assembly steps and the checks that read them.
sidebar:
  order: 3
---

This tutorial walks through a small lamp: a printed base and head, three bought brass parts pressed into them, and an aluminium upper link that already exists.
The head tilts on the upper link, so the assembly has one joint that moves.
It follows on from [Tutorial: a bracket](/guides/tutorials/bracket/), which covers saving and building a part.

The project is the repository's `tests/fixtures/lamp-fdm-steps`.
Every result quoted here is from one real save and build of it, with a printer in the machine library.

## What you build

| Part | Supply | Role | What it is |
|---|---|---|---|
| `LMP-0001` | `make`, `fdm` | `product` | the base plate and pivot boss |
| `LMP-0003` | `existing` | `context` | the upper link, which is already there |
| `LMP-0004` | `make`, `fdm` | `product` | the lamp head housing |
| `LMP-0008`, `LMP-0009` | `buy` | `product` | two SPIROL brass bushings |
| `LMP-0010` | `buy` | `product` | the lampholder insert |

Each part has its folder under `parts/`, with its `part.toml` and its `model.py`.
The assembly is `assembly.toml`, and the interfaces between parts are `interfaces.toml`.
The [assembly](/reference/contracts/project/assembly/) and [interfaces](/reference/contracts/project/interfaces/) contracts list the fields.

## Say where each part comes from

`supply` in `part.toml` says where a part comes from:

- **`make`**: you make it, with its `process` and `material`, such as the printed base and head.
- **`buy`**: you buy it. A bought part is orderable by a `manufacturer` with its `mpn`, or by a `designation` that names a commodity item, and otherwise states its `sourcing`. A `supplier` is optional and sources nothing on its own: a part with only a supplier fails `references` with `part.sourcing_missing`.
- **`existing`**: it is there already, such as the upper link. It is checked against, and never bought or shipped.

The first bushing is identified by its maker and part number:

```toml
title = "Bushing SPIROL CMPL 4 X 8 EK CL8000"
supply = "buy"
material = "brass-c36000"
manufacturer = "SPIROL International Corporation"
mpn = "CMPL 4 X 8 EK CL8000"
designation = "Compression limiter CL8000, M4 x 8, brass (E), plain (K)"
model = "model.py"
```

A bought or existing part still needs geometry, a `model` or a `step` file, so that the scene holds it.
The lampholder insert has no catalogue part yet, so its `sourcing` is `unresolved` with the reason, and the save check `references` reads `unknown` with `part.sourcing_unresolved`.

## Set the roles

Each occurrence has a role, which sets what the outputs do with it:

- **`product`** is delivered: it is in `step/product.step`, the product GLB and the BOM. This is the default for a made or bought part.
- **`context`** is there to design against and isn't delivered. This is the default for an existing part.
- **`kit`** is delivered too, in the product tree with the `product` occurrences.
- **`tooling`** helps build the product, such as a jig, and isn't delivered.

Every occurrence, whatever its role, is in the scene that interference and the joint sweeps run on.
In this build, `step/` holds `LMP-0001.step`, `LMP-0004.step` and `product.step`, and the upper link is in neither.

## Place the occurrences and the joints

`assembly.toml` groups the occurrences into subassemblies and places them.
Here every part sits at the zero pose its model builds, so no occurrence has an `at` or a `rot`:

```toml
[subassembly.arm_sub]
title = "Arm subassembly (lower link, upper link, and head, with pins, bushing, insert, and rings)"

[occurrence.upper-link]
pn = "LMP-0003"
parent = "arm_sub"

[occurrence.head]
pn = "LMP-0004"
parent = "arm_sub"

[joint.j-003]
type = "revolute"
parent = "upper-link"
child = "head"
axis = [0, 1, 0]
origin = [360, 0, 40]
nominal = 0
range = [-45, 45]
```

A joint is `revolute`, `prismatic` or `fixed`, with its axis, origin, nominal value and range.
Each bushing and the insert sit on a `fixed` joint in the part they are pressed into.

## Describe the interfaces

`interfaces.toml` holds one table per interface, `IF-nnn`, between two occurrences and the features they meet at:

```toml
[IF-001]
kind = "fit"
a = { occ = "base", feature = "seat" }
b = { occ = "base-bushing", feature = "knurl" }

[IF-006]
kind = "fit"
a = { occ = "upper-link", feature = "head_clevis" }
b = { occ = "head", feature = "knuckle_seating_face" }
clearance_mm = 0.2
```

An interface is a `fit`, `fastened` or `contact`.
A fit can declare its hole, a designation and its limits, and an end can state the `region` of its occurrence's frame where the intended overlap lies.
Each feature is one that the part's `drawing_features` names.

## Write the assembly steps

The steps that put the lamp together are `[[operation]]` tables in `assembly.toml`, in the order they happen.
A step has one of 13 kinds: `press_fit`, `heat_set`, `retaining_ring`, `insert`, `fasten`, `join`, `close`, `adjust`, `inspect`, `disassemble`, `place`, `bench` and `hold`.

```toml
[[operation]]
id = "heat_set_base_bushing"
kind = "heat_set"
part = "LMP-0008"
into = "LMP-0001"
interface = "IF-001"
direction = [0, 0, -1]
acceptance = { kind = "flush", features = ["top_end", "boss_top_face"] }
instructions = ["Press the bushing in with the iron at the insert's temperature until it sits flush"]

[[operation]]
id = "place_head"
kind = "place"
part = "LMP-0004"
into = "LMP-0003"
interface = "IF-006"
direction = [0, 0, -1]
acceptance = { kind = "engaged", features = ["knuckle_seating_face"] }
retained_by = { status = "unknown", reason = "the head pin and rings that hold the head on the upper link aren't in lamp-fdm" }
instructions = ["Set the head's knuckle into the upper link's clevis and hold it there"]
```

A joining step puts `part` into `into` along `direction` until its `acceptance` holds.
A `place` step installs a part without a joint, and `retained_by` names the later steps that hold it, or states an open fact with its reason, as here.
The existing upper link is in place from the start, so the head is placed onto it.
`instructions` are for the person who builds it, and no check reads them.
The fixture's file holds two more `heat_set` steps, for the head's bushing and the lampholder insert.

## Save: the step checks

`flow.toml` lists two save checks for the steps, `assembly_operations` for the fields of each kind and `assembly_order` for the order:

```toml
[save]
checks = ["schema", "references", "assembly_lint", "assembly_order", "assembly_operations"]
```

`version.save` returned:

- `assembly_operations` on `project`: `pass`.
- `assembly_order` on `PRODUCT` and on the three `heat_set` steps: `pass`.
- `assembly_order` on `place_head`: `unknown` with `order.undecided`, because `retained_by` is an open fact, so no step is known to hold the head.

## Build: interference and the sweep

`model.build` built the version, and the job's `attach.outcome` read `attached`.
Because the project has steps, the build wrote the build guide, `report/assembly.html`, which prints each step with its instructions.

Its `checks.json` held, among the rest:

- `no_interference`, one result per pair of occurrences, such as `base+head`. Most pairs `pass`. The three pressed-in pairs, such as `base+base-bushing`, are `unknown` with `interference.fit_unlocalized`: the parts overlap, and a fit interface names them but states no `region`, so the overlap can't be told from a collision. State the region at that interface to settle it.
- `joint_sweep` on `j-003/low` and `j-003/high`: `pass`, "swept 45 deg from nominal with no unintended overlap".
- `joint_sweep` on each fixed joint: `not_applicable` with `joint.fixed`.

`joint_sweep` establishes the quantity `travel`, so a requirement can be verified by it, with a limit in degrees for a revolute joint.
[Evidence](/concepts/record/evidence/) explains how.

## Release

`release.prepare` listed `assembly_order` on `place_head` and the three `no_interference` pairs in `waivable`, with the lamp's other open results, and nothing in `failed`.
Each needs a waiver with a reason, or a change that settles it: a step that holds the head, and a region on each fit.
[Versions and the freeze](/concepts/record/versions-and-freeze/) covers the release.
