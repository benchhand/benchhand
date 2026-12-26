<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.5c: infill suggestion per part

Bead bhn-bn3w.9.17. Design-v8.8 M6.5c. It follows M3.17 (bhn-ni4ib.18, the converged `fea.strength`) and M3.18 (bhn-ni4ib.19, `lamp-fdm-fea`).

## Amendment: no suggestion from regional strength (bead bhn-1n1pz)

FEA no longer credits the whole part's strength: it reads no stress inside the exclusion zones, so `fea.strength` is `unknown` with the region's safety factor as evidence, or `fail` when the region fails. The suggestion scales only a whole-part credit, a passing `fea.strength` with a `measured` factor, so no FEA case gives one now. A regional "N % meets the limit" was not kept: the infill at which the region meets a limit is only a floor for the whole part, and a suggestion is read as an infill to print at. A failing regional factor gives none either. The scaling and the judging stay, and `tests/process/test_fdm_infill.py` covers them on whole-part credit; they give a suggestion again once a whole-part strength check exists.

## What landed

- **`process/fdm/infill.py`.** For each made FDM part with a load case whose `fea.strength` result holds a `measured` safety factor, and that a requirement judges, the lowest of 15, 25, 40, 60 and 100 % whose scaled factor, the solid's times (infill / 100) to the power 1.5, is at least the requirement's `limit.min`. A requirement judges a case when its `quantity` is `safety_factor`, its limit has a `min` in a ratio unit, and its `verified_by` names `fea.strength` on `<PN>/<case>`. Of several, the largest minimum judges. A part's infill is the highest of its cases' lowest, so it meets every limit, and it is "no infill meets the limit" when any case has none. A case without a measured factor, which only a converged and strength-eligible report sets, is left out.
- **`FdmInfillSuggestion` in `contracts/process/fdm.tsp`** (process/fdm 0.4.0) holds the label "suggestion; unvalidated scaling", the outcome, the infill, a message and the cases. `print/hints.json` gives it as the part's `infill_suggestion`, and `report/report.json` (report/report 0.4.0) as `infill`, which the HTML page and the PDF list under "Infill suggestions".
- **`print/hints.json` is published after the static analysis**, which the suggestion reads. It was published with the process stage before.
- **`fdm.infill_suggestion` in a `verified_by` is `requirement.suggestion_not_check`**, so the `references` save check fails it, as it does a topology field. The suggestion is never a check result, never `measured` and never credit.

## Acceptance

| Acceptance | Test |
| --- | --- |
| A suggestion follows its requirement's limit (since bhn-1n1pz, on whole-part credit only) | `tests/process/test_fdm_infill.py::test_the_part_s_infill_is_the_highest_of_its_cases_lowest_so_it_meets_every_limit` |
| A limit past the solid's figure gives "no infill meets the limit" | `tests/process/test_fdm_infill.py::test_one_case_that_no_infill_meets_leaves_the_part_with_none_though_another_is_met` |
| LMP-0001's regional strength, passing or failing, gives no suggestion (bhn-1n1pz) | `tests/kernel/test_build_infill.py::test_a_regional_strength_only_gives_no_suggestion`, `::test_a_failing_regional_safety_factor_fails_the_part_and_gives_no_suggestion` |
| An unconverged case gives no suggestion | `tests/kernel/test_build_infill.py::test_an_unconverged_case_gives_no_suggestion` |
| A `verified_by` naming the suggestion gives `references: fail` | `tests/project/checks/test_save_checks.py::test_a_verified_by_entry_naming_the_infill_suggestion_gives_references_fail` |
| `checks.json` is byte-identical with and without the suggestion code | removed by bhn-1n1pz: with no FEA suggestion, the build has none to compare |
| The report lists the same suggestion | removed by bhn-1n1pz, for the same reason |

## Known gaps

- The tests solve with a stand-in solver at a stress of 5 MPa. The real lamp on w2 gives `fea.not_converged` (M3.18), so on it no suggestion appears until its study converges.
- The Gibson-Ashby exponent of 1.5 is not validated for FDM. Every output says so.
- A part whose outputs change after the hints are published keeps its row. The suggestion is not credit, and `checks.json` withdraws that part's FEA results.
