<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.5c: infill suggestion per part

Bead bhn-bn3w.9.17. Design-v8.8 M6.5c. It follows M3.17 (bhn-ni4ib.18, the converged `fea.strength`) and M3.18 (bhn-ni4ib.19, `lamp-fdm-fea`).

## What landed

- **`process/fdm/infill.py`.** For each made FDM part with a load case whose `fea.strength` result holds a `measured` safety factor, and that a requirement judges, the lowest of 15, 25, 40, 60 and 100 % whose scaled factor, the solid's times (infill / 100) to the power 1.5, is at least the requirement's `limit.min`. A requirement judges a case when its `quantity` is `safety_factor`, its limit has a `min` in a ratio unit, and its `verified_by` names `fea.strength` on `<PN>/<case>`. Of several, the largest minimum judges. A part's infill is the highest of its cases' lowest, so it meets every limit, and it is "no infill meets the limit" when any case has none. A case without a measured factor, which only a converged and strength-eligible report sets, is left out.
- **`FdmInfillSuggestion` in `contracts/process/fdm.tsp`** (process/fdm 0.4.0) holds the label "suggestion; unvalidated scaling", the outcome, the infill, a message and the cases. `print/hints.json` gives it as the part's `infill_suggestion`, and `report/report.json` (report/report 0.4.0) as `infill`, which the HTML page and the PDF list under "Infill suggestions".
- **`print/hints.json` is published after the static analysis**, which the suggestion reads. It was published with the process stage before.
- **`fdm.infill_suggestion` in a `verified_by` is `requirement.suggestion_not_check`**, so the `references` save check fails it, as it does a topology field. The suggestion is never a check result, never `measured` and never credit.

## Acceptance

| Acceptance | Test |
| --- | --- |
| LMP-0001 gets a suggestion that follows its REQ-102 limit | `tests/kernel/test_build_infill.py::test_the_suggestion_follows_the_limit_of_its_requirement`, `::test_a_converged_load_case_gives_the_lowest_infill_that_meets_its_requirement_s_limit` |
| A limit past the solid's figure gives "no infill meets the limit" | `::test_a_limit_past_the_solid_s_figure_gives_no_infill_meets_the_limit` |
| An unconverged case gives no suggestion | `::test_an_unconverged_case_gives_no_suggestion` |
| A `verified_by` naming the suggestion gives `references: fail` | `tests/project/checks/test_save_checks.py::test_a_verified_by_entry_naming_the_infill_suggestion_gives_references_fail` |
| `checks.json` is byte-identical with and without the suggestion code | `tests/kernel/test_build_infill.py::test_checks_json_is_the_same_bytes_with_and_without_the_suggestion_code` |
| The report lists the same suggestion | `::test_the_report_lists_the_same_suggestion_as_the_hints` |

## Known gaps

- The tests solve with a stand-in solver at a stress of 5 MPa. The real lamp on w2 gives `fea.not_converged` (M3.18), so on it no suggestion appears until its study converges.
- The Gibson-Ashby exponent of 1.5 is not validated for FDM. Every output says so.
- A part whose outputs change after the hints are published keeps its row. The suggestion is not credit, and `checks.json` withdraws that part's FEA results.
