---
title: "Showcase: a cable-harness anchor for a telescope mount"
description: A 3D-printed breakaway cable holder for a telescope mount, shown stage by stage from its design record, with its drawings and what the project found.
sidebar:
  order: 2
---

One real design, taken from its record: a printed holder that keeps the power cable of a telescope from snagging.
The project ran on the benchhand prototype, the version before this rewrite, and it is one of our own designs.
Nothing here was rebuilt for the page. Every image, drawing and number comes from the project's record.

## What the product is

A German equatorial telescope mount (a GEM) carries the telescope on one side and a counterweight on a shaft on the other.
The power cable runs from the telescope to a battery under the tripod.
During a slew, or when the mount flips over the meridian, that cable can catch on the mount, the tripod or itself.

The design is a **harness anchor** that sits on the counterweight shaft, close to the mount. It works as four assemblies:

- **A shaft collar** that clamps on the shaft with four brass thumbscrews. This kit is the class S size, for shafts of 18 to 25 mm. A class M kit for 26 to 35 mm is a separate project.
- **A ring on a ball bearing** that turns freely round the collar, so the cable follows the telescope instead of winding up.
- **A hinged hanger** under the ring, so the cable bundle swings out of the way when the telescope moves.
- **A magnetic drop tab** that holds the cable bundle with releasable ties. If something pulls hard on the cable, the tab comes off at a design force of about 30 N, which a pull test is to confirm. The release keeps the pull off the telescope, the mount and the connectors. You press the tab back on by hand.

Eight parts are printed in ASA on a desktop 3D printer: the collar, the ring, the hanger, the tab, a snap ring, a threaded retaining ring, and two small tools for the bearing. The bought parts are a ball bearing, brass thumbscrews, heat-set inserts, magnets, a bronze bush, a shoulder screw with its nut and washer, a tape shim and releasable cable ties.

## How far it got

The project went through the INTENT, VARIANT, LAYOUT, PARTS and DETAIL stages.
It is at DETAIL with a **provisional** gate, which means the owner approved moving on while some checks stay open. The final DETAIL gate waits on the printer calibration and on choosing suppliers for the bought parts.

It hasn't reached ANALYSIS, CRITIQUE, the design freeze or a release, so the record has no analysis results and no release.
The first prints and the pull tests are still to do. The numbers below come from the design and its checks. None is a measurement of a printed part.

## The stages

Each stage lists a key decision. The record holds a decision record for each, with the question, the options, who chose and why.

### Intent

The agent asked about the product and the mount, and recorded what the holder is for.
The main requirements were that the cable doesn't snag in slews or flips, that it moves as little as possible, and that the power runs from the battery and not through the mount.

- **Decision DR-001.** Five ideas went in. The through-mount power option failed the third requirement, because the mount doesn't supply enough power. The owner took the two variants that use a guide along the telescope's dovetail bar on to concept.
- **Decision DR-003.** The owner widened the scope: the holder must suit any mount with a counterweight shaft, and "any serious strain should cause a drop". That replaced a firm hold with a controlled breakaway at about 30 N, in 20 N and 45 N classes.

### Concept

The agent built two concept variants as one scene, to compare in the viewer: **D**, a swivel ring at the shaft root, and **B**, a fixed clamp.

![The concept viewer with two variants of the cable holder on a telescope mount, each with labelled parts.](/showcases/gem-harness-anchor/concept-variants.png)

- **Decision DR-004, the VARIANT gate.** The owner chose D, because the swivel works whether the mount's shaft turns with the declination axis.

![The concept viewer with variant D marked as chosen. A dovetail guide and its labels are shown with it.](/showcases/gem-harness-anchor/concept-chosen-variant.png)

### Layout

A layout skeleton fixed the envelopes and the interfaces between parts. This is the frozen layout, version 4, with the two size classes drawn as plain envelopes.

![The frozen layout build, with the two size classes drawn as plain envelopes.](/showcases/gem-harness-anchor/layout-v4-envelopes.png)

The same build, pulled apart, shows the parts that go in those envelopes.

![An exploded view of the layout build with its rings, collars, hangers, magnets and ties, for two size classes.](/showcases/gem-harness-anchor/layout-v4-exploded.png)

- **Decisions DR-009 and DR-010.** The owner made the hanging cradle more compact to save shaft space, and then dropped the dovetail guide ("we don't need to invent another one"). Fewer parts, and no reinvented commodity hardware.
- **Decision DR-024, the LAYOUT freeze.** After a full check with no collisions in the motion sweep, the owner froze the interfaces and moved on.

### Parts

Each part was modelled and the design was built as a version. The build ran as a motion check, a static check over every pair of parts and a bill of materials.

![An exploded view of the parts build, with the parts of both size classes in grey and dark.](/showcases/gem-harness-anchor/parts-v10-exploded.png)

A section through the hinge shows how the parts meet. Only the hanger turns on the pin, so one bush inside its tongue is enough.

![A section through the hinge along the pin, with the two fork lugs, the hanger tongue, the bush and the shoulder screw labelled.](/showcases/gem-harness-anchor/parts-hinge-section.png)

- **Decision DR-019.** A bought tape shim replaced a printed 0.4 mm one that needed a wall waiver. The owner asked for a bought part.
- **Decisions DR-027 to DR-034.** Four provisional PARTS gates were voided in a row. The first fell when a manufacturing review found that the recorded assembly order couldn't be built: the bearing was seated before the ring that has to go over it. The record keeps the voided gates, so you can see why a later approval holds.
- **Decision DR-037, the PARTS gate.** The owner approved the print route and the print orientation of each part, with the minor review findings left open for DETAIL.

### Motion study

The motion study moves each joint through its range and checks the parts for collisions. This one is from the PARTS build: the ring swings through half a turn each way and the hanger over its range, one joint at a time and then both.

![A looping animation of the motion study. The ring turns, and then the hanger swings, in ten steps.](/showcases/gem-harness-anchor/motion-study.gif)

The GIF is made from the ten frames of the study's contact sheet, one per step. Only the earlier builds have a study with frames. The latest build has the numbers: its full sweep checked 102 poses of the three joints and found no collisions. The gaps between the sampled poses aren't proven clear. The owner accepts that at the final gate, or asks for a finer run.

### Detail

DETAIL fits the parts together, writes the drawings and assembly steps, and checks each interface. Most of the project's versions (11 to 33) and decisions (DR-038 to DR-061) belong to this stage.

![The clamp collar of version 24 for the two size classes, from above, along the shaft and from the side, with the angled thumbscrew pair and two side knobs coloured.](/showcases/gem-harness-anchor/detail-clamp-collars-v24.png)

- **Decision DR-042.** A printer holds a part to about ±0.5 mm, and no ISO fit class works inside that band. So the bearing seats use small crush ribs, the clamp stack has printed clearance, and nothing is reamed.
- **Decision DR-043.** A tolerance stack of the clamp showed that the slit and a printed ring couldn't take up the clearance: the worst case fell 3.78 mm short in class S. The owner replaced the printed ring with a V-shaped seat and brass thumbscrews.
- **Decisions DR-050 and DR-051.** Two size classes with no threaded rods, and a clamp of two angled thumbscrews plus two optional side knobs.
- **Decision DR-058.** A waiver for the 0.8 mm wall at the nose of one printed tool, which is under the 1.2 mm guideline. The owner accepted it and recorded why.
- **Decision DR-055, the provisional DETAIL gate.** The owner approved moving on with the open items listed.

The print plate puts the eight printed parts on a 300 x 320 mm bed, each in its approved print orientation.

![A top view and an isometric view of eight printed parts laid out on a print bed, each labelled with its part number.](/showcases/gem-harness-anchor/detail-print-plate-v33.png)

### Analysis

The project hasn't reached ANALYSIS, so there are no finite-element results to show.
The record does hold 14 tolerance-stack cases, written during DETAIL. One of them checks that a stock M4 x 20 thumbscrew reaches every shaft from 18 to 25 mm and still has its full thread in the insert. The length of screw a shaft asks for must lie between 8.1 and 19.5 mm, and the angled pair governs both limits.

The checks on the latest build (class S) look like this:

| Check | Result |
|---|---|
| Build, static check of every pair, bill of materials | Pass |
| Motion sweep | 102 poses, no collisions |
| Drawings | 9 pass; 8 fail on procurement only, because the bought parts and the customer's reference parts have no chosen product |
| Assembly access | 74 pass, 11 not applicable, 6 unknown and 2 fail (the cable-tie steps) |
| Evidence at DETAIL | 451 obligations: 123 pass, 72 waived, 243 unknown, 11 not applicable and 2 fail |

The final gate stays closed on a short list:

- the printer calibration;
- the record entry for the nose waiver;
- the tie access model;
- chosen products for the generic parts;
- the unknown strength across print layers.

Most of the unknown obligations come from those items.

## The latest drawings

These are part drawings of the latest sealed version, version 33. Each preview links to the PDF of that sheet, and a part with more sheets lists them underneath.
The record holds a drawing for each made part. These five show the range. The notes on each sheet say how the part is to be printed and how to check it.

### GHA-0001, Shaft collar

[![Part drawing GHA-0001, sheet 1.](/showcases/gem-harness-anchor/drawing-GHA-0001-sheet-1.png)](/showcases/gem-harness-anchor/drawing-GHA-0001-sheet-1.pdf)

PDF: [sheet 1](/showcases/gem-harness-anchor/drawing-GHA-0001-sheet-1.pdf), [sheet 2](/showcases/gem-harness-anchor/drawing-GHA-0001-sheet-2.pdf), [sheet 3](/showcases/gem-harness-anchor/drawing-GHA-0001-sheet-3.pdf), [sheet 4](/showcases/gem-harness-anchor/drawing-GHA-0001-sheet-4.pdf).

### GHA-0002, Rotating ring with hinge fork

[![Part drawing GHA-0002, sheet 1.](/showcases/gem-harness-anchor/drawing-GHA-0002-sheet-1.png)](/showcases/gem-harness-anchor/drawing-GHA-0002-sheet-1.pdf)

PDF: [sheet 1](/showcases/gem-harness-anchor/drawing-GHA-0002-sheet-1.pdf).

### GHA-0005, Hinge hanger

[![Part drawing GHA-0005, sheet 1.](/showcases/gem-harness-anchor/drawing-GHA-0005-sheet-1.png)](/showcases/gem-harness-anchor/drawing-GHA-0005-sheet-1.pdf)

PDF: [sheet 1](/showcases/gem-harness-anchor/drawing-GHA-0005-sheet-1.pdf), [sheet 2](/showcases/gem-harness-anchor/drawing-GHA-0005-sheet-2.pdf), [sheet 3](/showcases/gem-harness-anchor/drawing-GHA-0005-sheet-3.pdf), [sheet 4](/showcases/gem-harness-anchor/drawing-GHA-0005-sheet-4.pdf).

### GHA-0006, Drop tie tab

[![Part drawing GHA-0006, sheet 1.](/showcases/gem-harness-anchor/drawing-GHA-0006-sheet-1.png)](/showcases/gem-harness-anchor/drawing-GHA-0006-sheet-1.pdf)

PDF: [sheet 1](/showcases/gem-harness-anchor/drawing-GHA-0006-sheet-1.pdf), [sheet 2](/showcases/gem-harness-anchor/drawing-GHA-0006-sheet-2.pdf).

### GHA-0114, Threaded retaining ring

[![Part drawing GHA-0114, sheet 1.](/showcases/gem-harness-anchor/drawing-GHA-0114-sheet-1.png)](/showcases/gem-harness-anchor/drawing-GHA-0114-sheet-1.pdf)

PDF: [sheet 1](/showcases/gem-harness-anchor/drawing-GHA-0114-sheet-1.pdf), [sheet 2](/showcases/gem-harness-anchor/drawing-GHA-0114-sheet-2.pdf).

## What this project taught us

The project was also a trial of the flow. These three findings came out of it, and each one points at something benchhand should do better. We list them as they happened.

### Support scars ended up on a visible face

The hanger's print pose was ranked first by an independent manufacturing review, and it puts the supports under the hanger's plate back. Once the hanger is installed, the plate back is the face you see from above.
The record had judged that face on function only, and never on looks, so nothing flagged it. The drawing's note even tells the builder to scrape the plate back flat after printing.

What we take from it: a part should say which faces are visible in use. The ranking of print poses should count supports, bed texture and seams on those faces against a pose, and a pose that still puts supports on a visible face should need a recorded trade-off. benchhand doesn't do this yet. It is on the list for DETAIL.

### Infill and print settings had no place in the record

A printed part's strength depends on its infill, its walls and its top and bottom layers. The record's part schema had no field for any of them. The lead and a manufacturing reviewer settled them in a build sheet instead: 3 walls (4 on the collar), a gyroid infill of 15 to 20 %, and 5 top and bottom layers.
They also needed local rules, such as solid regions round the heat-set inserts, the bearing fits, the flexure pawls and the thin nose.

The material strengths in the profiles come from 100 % infill test coupons, and the mass checks assume solid parts. So a part printed at 20 % infill is weaker and lighter than the checks assume.

What we took from it, at the time of the prototype: the record should hold a recommended infill, walls and layers for each part, with local modifiers and a reason, and analysis should never pass a strength silently.
In 0.3.0, `[hints.fdm]` in `part.toml` holds `walls` and `infill_pct` beside the layer height. `mass_target` reports a part's nominal mass as an upper bound below 100 % infill. `fea.strength` models a homogeneous solid and is never a pass. What remains is the local modifiers, such as solid regions round inserts, and a strength derated for the infill.

### The 3MF came out as one object

The print plate above has eight parts. The 3MF file that the prototype wrote for it opened as one merged mesh, and FreeCAD showed a single body. A slicer couldn't treat the parts as separate objects.
The prototype's writer put a whole plate into one object with one build item. The project shipped a STEP file of the plate next to the 3MF as a workaround.

What we took from it, at the time of the prototype: the 3MF writer should write one named object for each part and one build item for each, with its position.
0.3.0's plate writer does this: `print/plates/<machine>-<n>.3mf` holds one object per part, named for it, and one build item each, and each plate is read back. A plate's objects carry no colour.

## About the files on this page

The images, drawings and the GIF are copied from the project's record. We didn't regenerate them.
They are published under the repository's licence, [MPL-2.0](repo:LICENSE), with the copyright held by Sjors Robroek, and [`REUSE.toml`](repo:REUSE.toml) records it.
No other file of the project is in the repository.

Want to add your own design? See [Submit a showcase](/showcases/#submit-a-showcase).
