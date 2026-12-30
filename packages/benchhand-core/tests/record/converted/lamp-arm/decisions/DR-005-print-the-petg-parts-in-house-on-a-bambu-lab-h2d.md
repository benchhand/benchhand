---
id: DR-005
kind: design
title: Print the PETG parts in-house on a Bambu Lab H2D
status: accepted
date: 2026-11-18
decision_makers:
- the user
---

# Print the PETG parts in-house on a Bambu Lab H2D

## Context and Problem Statement

LMP-0001 and LMP-0004 are the two FDM parts. Until now their print operations named no capability, so every
printability check stayed unknown (Q-010). The user prints them in-house on their own Bambu Lab H2D and accepts PETG
on it. The user decided this on 2026-11-18.

## Considered Options

* Leave the print operations without a capability
* Print both parts in-house on the Bambu Lab H2D with PETG

## Decision Outcome

Chosen option: "Print both parts in-house on the Bambu Lab H2D with PETG", because the user owns the machine and accepts PETG on it. Without a named capability the printability checks stay unknown.

### Consequences

- The capability-unknown findings of the two print operations are gone. The checks now ask for geometry, an
  approved print orientation and calibrations.
- The drilling or reaming of the bushing seats keeps no capability (Q-010 stays open for it, and for the CNC, coating
  and pin operations).
- The maximum flows sit in the tool descriptions, because the FDM parameter vocabulary has no flow parameter.
- The print orientation stays proposed; approving it is a separate decision.

## More Information

### Decision details

1. The print operations of LMP-0001 and LMP-0004 use the capability profile `h2d` (provider local, process fdm).
2. PETG is approved on `h2d`, and `petg` is the material profile of both parts. It is a family profile, not a
   filament grade. Bambu Lab's tech-specs page lists PETG under Supported Filament Type.
3. `h2d` records only what Bambu Lab publishes (tech specs https://bambulab.com/en/h2d/tech-specs and product page
   https://bambulab.com/en/h2d, both accessed 2026-11-18):

| Item | Value | Page section |
|---|---|---|
| Single-nozzle build volume | 325 x 320 x 325 mm | Body, Build Volume |
| Dual-nozzle build volume | 300 x 320 x 320 mm | Body, Build Volume |
| Total volume for two nozzles | 350 x 320 x 320 mm, identical filament in both nozzles, printing with both | Body, Build Volume; product page footnote |
| Nozzle diameter | 0.4 mm included; 0.2, 0.4, 0.6 and 0.8 mm supported | Toolhead |
| Maximum nozzle temperature | 350 °C | Toolhead |
| Maximum heatbed temperature | 120 °C | Heatbed |
| Maximum toolhead speed | 1000 mm/s | Speed |
| Maximum flow, standard hotend | 40 mm3/s | Speed |
| Maximum flow, optional high-flow hotend | 65 mm3/s | Speed |
| Maximum chamber temperature | 65 °C, active heating | Chamber Temperature Control |

4. Bambu Lab publishes no layer height, minimum wall or feature, overhang angle, bridge span, or hole and fit
   tolerance. They stay unknown, and no calibration is recorded. The checks that need them report them as
   uncalibrated until a calibration print measures them on this machine.
