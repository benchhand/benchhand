# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of checks: the build's check results and planned outputs (design-v8.7 §2, M3.2)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "bend.k_ambiguous": "two rows of a press brake's bend table have the same material, thickness to 0.01 mm, punch and die, so no K could be chosen between them and the machine isn't resolved or written",
    "check.duplicate": "a build has more than one result for one (check, subject) pair, where exactly one is expected",
    "check.excluded": "an applicable check that its flow.toml list leaves out isn't assessed, so no pass, warn or not_applicable credits it and its result is unknown",
    "check.not_applicable_undeclared": "a check reported not_applicable where the check registry declares no such exemption, so its result is unknown",
    "check.not_built": "an applicable check, or one flow.toml lists, isn't built in this benchhand yet, so its result is unknown",
    "check.not_run": "an expected check gave no result for a subject, so its result is unknown",
    "check.subject_ambiguous": "the record names one subject of a check twice, such as two load cases of one part with one id, so no result can be told to be of one of them and the pair fails",
    "enclosure.not_required": "a made part's resolved material needs no enclosure, so the check registry declares fdm.enclosure not applicable to it",
    "hint.missing": "a part states none of the hints a process check judges, so the check has nothing to assess and its result is unknown",
    "interference.fit_boundary": "an overlap of two parts reaches the face of a fit region within the rounding of the kernel's bounds, so it can't be told inside the region and the result is unknown",
    "interference.fit_unlocalized": "two parts overlap and a fit interface that names them states no region, so the overlap can't be told from a collision and the result is unknown",
    "interference.reply_inconsistent": "the kernel's interference reply for a pair gives an overlap total that isn't the sum of its components, or a component box that is inside out, so the pair can't be judged and the result is unknown",
    "joint.fixed": "a fixed joint has no travel to sweep, so the check registry declares joint_sweep not applicable to it and it needs no waiver",
    "limit.missing": "no source gives a check the limit it judges a figure by, such as a machine field the machine omits, so its result is unknown",
    "machine.bend_k_form": "a bend row's K table of a press brake gives two points at one r_over_t, so its K is unclear and the machine isn't resolved or written",
    "machine.bend_stale": "an update of a press brake, a project's override or a machine.edit, gives a punch or a die another geometry under the same name while it keeps a bend row that names the tool, so the row was measured on another tool: the edit writes nothing, and the project's machine resolves without the row, so it never counts as calibration",
    "machine.bend_tool_unknown": "a bend row of a press brake names a punch or a die that the entry doesn't hold, so the machine isn't resolved or written",
    "machine.exists": "machine.new names an id that the machine library already holds, so nothing is written",
    "machine.field_missing": "machine.new leaves out a field every machine of its process must have, so it returns the missing fields and writes nothing",
    "machine.invalid": "a machine, as the library holds it or as a project's override merges it, breaks the machine contract or lacks a required field, so it isn't resolved or written",
    "machine.layer_range": "a machine's layer range breaks a sanity rule: layer_min_mm must be below layer_max_mm, and layer_max_mm at most 0.8 times the largest nozzle, so it isn't resolved or written",
    "machine.library_invalid": "the machine library, machines.toml in the user's benchhand config folder, isn't valid TOML, is past the size bound or breaks the machine library contract, so no machine is taken from it and nothing is written to it",
    "machine.library_unavailable": "benchhand knows no home folder, so it can't find the machine library",
    "machine.library_unreadable": "the machine library can't be read, because it isn't a regular file, is past the size bound or the system refused the read, so no machine is taken from it",
    "machine.material_slots": "a machine holds fewer material_slots than hotends, so it isn't resolved or written",
    "machine.missing": "the project has no machine for a made part's process, so the process checks that need one are unknown",
    "machine.no_project": "machine.show without an id needs the project whose machine is in use, and no project is open in the session",
    "machine.not_found": "a machine id that a call or a project names is in neither the machine library nor the project's machines.toml",
    "machine.process_mismatch": "benchhand.toml's [machines] names, for a process, a machine of another process, such as a printer for sheet, so no machine of that process is resolved",
    "machine.rules_relabel": "an update of a press brake's rules table, a project's override or a machine.edit, gives another source while keeping a figure the table holds, which would then read as coming from that source, so the machine isn't resolved or written",
    "machine.tool_duplicate": "a press brake's entry holds two punches or two dies of one name, so a bend row or a part's hints couldn't name one of them and the machine isn't resolved or written",
    "machine.tool_geometry": "a gooseneck punch's throat doesn't sit between its tip and its height, with throat_bottom_mm under throat_top_mm, so the machine isn't resolved or written",
    "material.missing": "a made part has no material sub-table for its process, so the process checks that need one are unknown",
    "measurement.missing": "a check's measurement is missing or isn't a finite number, so the check's result is unknown",
    "mount.off_contact": "a fixed joint's mount point lies more than 0.01 mm from the boundary of its parent's solid or its child's, by the kernel's exact distance, so the mount check fails and names each part it misses",
    "mount.unmeasured": "a fixed joint's mount point has no usable measurement, because the kernel's reply has none for the joint, names another occurrence or part, or holds a distance that isn't a finite number, so the mount check is unknown",
    "orientation.unexact": "a part's rotation isn't a whole number of quarter turns about a coordinate axis, so its extent is only an upper bound and a part that exceeds the build volume by it is unknown, or its rotation can't be applied at all",
    "output.missing": "a planned output of a build has no bytes in the build tree",
    "output.unplanned": "a process plugin returned an output for a role it didn't plan for that part, so the build doesn't write it and outputs_present fails",
    "process.result_unexpected": "a process plugin returned a result for a pair that isn't one of its own expected pairs for the part it ran on, so the result is dropped and credits nothing",
    "process.unsupported": "a made part's process has no plugin, so its process checks are unknown",
    "readback.inconsistent": "a kernel's print-file readback for a part contradicts itself, such as a pass that lists a failure or gives a reason, a fail that lists none, or two readbacks of one part, so fdm.print_readback is unknown",
    "readback.missing": "no print-file readback came back for a part, as for a part exported in one format only, so fdm.print_readback has nothing to judge and is unknown",
    "readback.not_compared": "the kernel couldn't hold a part's print files to its STEP in space, as the meshes were past its bounded comparison or the STEP's reference mesh lay beyond its budget, so fdm.print_readback is unknown",
    "readback.oracle_missing": "the kernel host lacks lib3mf or trimesh, the libraries that read print files back, as lib3mf is missing on Linux arm64, so fdm.print_readback is unknown",
    "sheet.provider_outdated": "a cad-app/unfold request gives the K table, DIN 6935 or the check block to a provider that doesn't list rich-unfold, so it isn't sent and every check it would have needed is unknown",
    "sweep.clearance_unbounded": "the clearance bound of a joint's sweep reached its floor with neither a collision nor a clear bound on an interval, so its travel isn't certified and the result is unknown",
    "sweep.collision": "a joint's sweep found an unintended overlap at a pose before the end of its range, so the side fails with the travel certified clear up to it",
    "sweep.fit_boundary": "a joint's sweep found an overlap that reaches the face of a fit region, with no collision, so it can't be told inside the region and the result is unknown",
    "sweep.reply_inconsistent": "the kernel's sweep reply for a joint contradicts the record's joint table, such as a unit, a travel or a pose that doesn't fit the joint, so nothing is credited and the result is unknown",
    "wall.indeterminate": "a part's wall thickness sampling is indeterminate, because a face went unsampled or fewer than 95 % of its rays hit an opposite face, so no wall limit is judged and the result is unknown until waived",
    "wall.sampled": "a part's wall thickness is only sampled, which bounds nothing between samples, so a wall check that finds no thin sample is unknown and never a pass",
}
