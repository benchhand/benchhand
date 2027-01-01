# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Write one qualification leg's evidence record (spec 015, FR-049, FR-055; data-model.md, Qualification evidence;
research R10).

``freecad-qualification.yml`` runs this last on each platform leg, whatever the steps before it gave. Each leg is one
version on one platform, and writes one record for that platform and qualification key (FR-049), so two supported
versions on one platform each leave a record of their own. The record is a
JSON file the leg uploads as an artifact: the FreeCAD version and platform, the commit, the run's URL, the outcome of
each step, the counts of the tests' JUnit report, the result with each reason it isn't a pass, and the key of FR-049:

- ``archiveSha256``: the sha256 ``freecad-versions.toml`` pins for this platform's archive, which the install checked
  before it unpacked anything;
- ``runtimeDigest``: this spec's CI digest (FR-055) over ``RUNTIME_PATHS``;
- ``lockSha256``: the sha256 of the shipped provider's ``requirements.lock`` bytes;
- ``suiteRevision``: the same digest over ``SUITE_PATHS``, the suite this workflow runs.

The tests write five JUnit reports, one for the root workspace's cases, one for ``solver/mesh`` with the bundle's
gmsh and ``solver/solve`` with its ccx, which run in the solver provider's own uv project, one for the core's build job
solving the fixtures' load cases on that provider, one for the topology run with that gmsh (M3.21) and one for the
lamp's static analysis through an installed candidate (M3.18); ``--junit`` is given once for each, and the counts and
cases are those of all five.

A digest is the SHA-256 of the lines ``<sha256 of the file's bytes>  <repository-relative path>``, one for each file
Git tracks under its paths, sorted by path, each ending in a newline: what ``git ls-files -z -- <paths> | sort -z |
xargs -0 sha256sum | sha256sum`` prints under ``LC_ALL=C``. The paths stand in for ``tests/freecad_compat/inputs.toml``
until the compatibility suite lands it (``bhn-marll``); the gate job that reads the records is ``bhn-i3l0f``.

The result is ``pass`` only when the four steps, ``install``, ``tests``, ``mesh`` and ``topopt``, are given and
succeeded, the shipped lock matches its manifest's sha256, the platform is the leg's, the JUnit report holds no
failure, error or skip (a skipped FreeCAD test is no evidence), and each case of ``REQUIRED_CASES`` is in it and
passed: the version, lookup, import and
template checks, the export and read-back through the host's hand-off, the same export through a stamped
candidate's installed host, whose FreeCAD build takes benchhand's own pins from the downloaded wheel folder, each
sentence of the document builder's acceptance (M4.18) through that installed host's ``model.build`` on the lamp, the
three cases of M5.6's journey on lamp-fdm-full that read its one release (the guide, both sheets and the recipient's
opening of the zip and its viewer; the FCStd; the restored backup), so a leg that proves the FCStd alone is no pass, the
bundle's gmsh and ccx, ``solver/mesh`` on the fea-beam with the bundle's gmsh, ``solver/solve`` with its ccx against
the analytic cases, the build job's static analysis with both, and the topology run on the cantilever with that gmsh. A
green run of other tests is no evidence. Exit 0 for a pass and 1 otherwise, after the record is written and, on a
runner, added to the step summary; 2 for bad arguments.

Usage: ``python tools/ci/freecad_evidence.py --version 1.1.4 --platform linux-x86_64 --junit freecad-tests.xml
--junit freecad-mesh-tests.xml --junit freecad-analysis-tests.xml --junit freecad-topopt-tests.xml --junit
freecad-lamp-fea-tests.xml --step
install=success --step tests=success --step mesh=success --step topopt=success``. It writes
``freecad-evidence-1.1.4-linux-x86_64.json``, the name ``evidence_name`` gives; ``--out`` names another file.

Before a cut, ``python tools/ci/freecad_evidence.py credit --head <sha> freecad-evidence-*.json`` checks the legs'
records of a dispatch on the cut's head (``credit_problems``): each Linux leg needs a passing record of that commit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ElementTree
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchhand_core.freecad.versions import VersionList

ROOT = Path(__file__).resolve().parents[2]
BUILTIN = Path("packages/benchhand-core/src/benchhand_core/providers/builtin/freecad")
LOCK = BUILTIN / "requirements.lock"
MANIFEST = BUILTIN / "benchhand-provider.toml"
WORKFLOW = ".github/workflows/freecad-qualification.yml"
RUNTIME_PATHS = (
    "packages/benchhand-core/src/benchhand_core/freecad",
    "packages/benchhand-core/src/benchhand_core/providers",
    "packages/benchhand-core/src/benchhand_core/config",
    "packages/benchhand-provider",
    "packages/benchhand-contracts",
    "contracts",
    "providers/freecad",
    "providers/solver-calculix/src",
    "providers/solver-calculix/uv.lock",
    "packages/benchhand-core/src/benchhand_core/topopt",
    "packages/benchhand-core/src/benchhand_core/kernel/build_evidence.py",
    "providers/topopt-scikit/src",
    "providers/topopt-scikit/uv.lock",
    "uv.lock",
    WORKFLOW,
)
"""What the host runtime is, as research R10 lists it: the FreeCAD code with its version list, spec 010's launcher and
environment builder, the provider SDK, the contracts and their sources, the limit registry, the provider with its
lock, the solver provider that meshes with the bundle's gmsh, with its lock, the core's topology run, the build
evidence it takes its source from and the density provider with its lock, the workspace lock and this workflow."""
SUITE_PATHS = (
    "providers/freecad/tests/test_base_cases_freecad.py",
    "providers/freecad/tests/test_document_export_freecad.py",
    "providers/freecad/tests/test_solver_tools_freecad.py",
    "tests/test_solver_calculix_host.py",
    "tests/test_release_freecad.py",
    "tests/test_acceptance_document.py",
    "tests/_rc_mcp.py",
    "tests/fixtures/lamp-fdm",
    "tests/test_acceptance_journey.py",
    "tests/fixtures/lamp-fdm-full",
    "tests/_rc_candidate.py",
    "tests/_rc_release.py",
    "tests/_rc_pdf.py",
    "tests/_rc_m4.py",
    "ui/viewer/scripts/probe.mjs",
    "providers/solver-calculix/tests/test_mesh_gmsh.py",
    "providers/solver-calculix/tests/test_solve_ccx.py",
    "providers/solver-calculix/tests/conftest.py",
    "providers/solver-calculix/tests/fixtures/fea-beam",
    "providers/solver-calculix/tests/fixtures/fea-ear",
    "providers/solver-calculix/tests/fixtures/fea-beam-span",
    "providers/solver-calculix/tests/fixtures/fea-beam-neck",
    "packages/benchhand-core/tests/kernel/test_build_fea_ccx.py",
    "tests/fixtures/fea-beam",
    "tests/fixtures/fea-ear",
    "tests/fixtures/fea-beam-span",
    "tests/fixtures/fea-beam-neck",
    "tests/test_release_providers.py",
    "tests/_fea_evidence.py",
    "tests/fixtures/lamp-fdm-fea",
    "providers/solver-calculix/tests/fixtures/fea-kirsch",
    "tests/fixtures/fea-kirsch",
    "providers/topopt-scikit/host_tests/test_topopt_run.py",
    "providers/topopt-scikit/host_tests/support.py",
    "tools/pytest_env/staged_build_support.py",
    "providers/freecad/tests/freecad_stand_in.py",
    "tests/_rc_wheels.py",
    "tools/ci/install_freecad.py",
    "tools/ci/freecad_real.py",
    "tools/ci/freecad_evidence.py",
    WORKFLOW,
)
"""The suite the workflow runs: the base cases, the document export and read-back case, that export from an installed
candidate, the document builder's acceptance from installed wheels on the lamp (M4.18) with its MCP client, M5.6's
journey on lamp-fdm-full with the helpers, the recipient's checks and the viewer probe it runs, the gmsh and
CalculiX of the bundle, ``solver/mesh`` with that gmsh and ``solver/solve`` with that ccx on the fea-beam, the build job's
static analysis of the fea-beam, the fea-ear, the fea-beam-span and the fea-beam-neck on them, the lamp's static analysis
through an installed candidate with them and the judge of its results, the Kirsch plate's mesh and static analysis
(M3.18), the topology run on the cantilever with that gmsh, and the steps around them."""
REQUIRED_STEPS = ("install", "tests", "mesh", "topopt")
"""The steps a leg has to give, each ``success``: the pinned archive's install, the tests run on it, ``solver/mesh``
with its gmsh, ``solver/solve`` with its ccx and the build job's static analysis, and the topology run with its gmsh."""
BASE_CASES = "test_base_cases_freecad"
EXPORT_CASES = "test_document_export_freecad"
CANDIDATE_CASES = "test_release_freecad"
ACCEPTANCE_CASES = "test_acceptance_document"
JOURNEY_CASES = "test_acceptance_journey"
SOLVER_CASES = "test_solver_tools_freecad"
SOLVER_HOST_CASES = "test_solver_calculix_host"
SOLVER_TOOLS = ("ccx", "gmsh")
MESH_CASES = "test_mesh_gmsh"
SOLVE_CASES = "test_solve_ccx"
TOPOPT_CASES = "test_topopt_run"
ANALYSIS_CASES = "test_build_fea_ccx"
LAMP_FEA_CASES = "test_release_providers"
REQUIRED_CASES = (
    (BASE_CASES, "test_the_list_pins_an_archive_of_the_candidate_for_this_platform"),
    (BASE_CASES, "test_the_lookup_reads_exactly_the_version_and_follows_its_status"),
    (BASE_CASES, "test_freecad_starts_headless_and_reports_its_version"),
    (BASE_CASES, "test_part_techdraw_and_assembly_import"),
    (BASE_CASES, "test_the_techdraw_templates_are_there_and_a_page_loads_one"),
    (EXPORT_CASES, "test_the_host_builds_the_shipped_lock_and_exports_a_read_back_document"),
    (
        CANDIDATE_CASES,
        "test_an_installed_candidate_builds_freecad_from_the_downloaded_wheelhouse_and_exports_a_document",
    ),
    *(
        (ACCEPTANCE_CASES, case)
        for case in (
            "test_the_installed_model_build_succeeds_and_publishes_the_document_with_no_document_finding",
            "test_a_same_key_model_build_replays_the_credited_build",
            "test_the_document_is_labelled_after_the_saved_project_path_and_holds_one_assembly_at_its_root",
            "test_each_part_number_has_one_app_part_labelled_with_its_title",
            "test_each_app_part_holds_its_solid_of_its_steps_volume_and_its_material",
            "test_each_occurrence_has_one_link_to_its_app_part_in_its_subassembly_at_its_at_and_rot",
            "test_each_subassembly_is_an_assembly_labelled_with_its_title_in_its_parents",
            "test_the_meta_stamps_the_version_and_draft_and_no_field_holds_an_approval_word",
            "test_the_hooks_tree_is_the_expected_one_and_a_second_export_gives_the_same_tree",
        )
    ),
    *(
        (JOURNEY_CASES, case)
        for case in (
            "test_the_lamp_fdm_full_release_holds_its_assembly_guide_and_both_sheets_and_the_recipient_opens_it",
            "test_the_lamp_fdm_full_release_holds_the_freecad_document_its_build_made",
            "test_a_backup_of_the_lamp_holding_a_released_large_output_and_a_recovered_file_passes_benchhand_verify",
        )
    ),
    *(
        (SOLVER_CASES, f"{case}[{tool}]")
        for case in (
            "test_the_bundle_holds_the_tool_beside_freecadcmd_and_it_starts_with_nothing_but_path",
            "test_the_tool_loads_the_bundles_libraries_through_its_own_rpath_with_no_library_path_set",
        )
        for tool in SOLVER_TOOLS
    ),
    (SOLVER_CASES, "test_each_shipped_version_is_one_that_setup_and_the_provider_accept"),
    (SOLVER_CASES, "test_setup_finds_both_tools_in_the_managed_install_and_plans_no_step"),
    (
        SOLVER_HOST_CASES,
        "test_the_checkout_cli_starts_the_provider_and_it_runs_the_real_gmsh_and_ccx_of_the_managed_freecad",
    ),
    *(
        (ANALYSIS_CASES, case)
        for case in (
            "test_the_fea_beam_converges_within_five_levels_to_euler_bernoulli_s_tip_deflection",
            "test_the_fea_ear_wholly_inside_the_zone_gives_strength_ineligible_and_keeps_its_stiffness",
            "test_a_ccx_that_exits_1_leaves_both_checks_unknown_with_fea_solver_failed",
            "test_the_beam_built_in_at_both_ends_converges_to_the_analytic_mid_span_deflection",
            "test_the_beam_built_in_at_both_ends_gets_only_its_regional_strength_with_its_ends_named_as_rising",
            "test_the_necked_beam_s_peak_is_its_neck_s_bending_stress_with_every_band_below_80_percent_of_it",
            "test_the_necked_beam_s_requirement_gets_only_its_regional_safety_factor_and_no_whole_part_credit",
        )
    ),
    *(
        (LAMP_FEA_CASES, case)
        for case in (
            "test_an_installed_candidate_records_fea_strength_and_stiffness_of_lamp_fdm_fea_converged_with_measured_or_unknown_not_converged",
            "test_two_clean_builds_of_lamp_fdm_fea_on_one_host_give_identical_numbers",
        )
    ),
    (
        ANALYSIS_CASES,
        "test_the_kirsch_plate_converges_to_the_peak_at_its_hole_s_edge_on_straight_sided_elements",
    ),
    *(
        (MESH_CASES, case)
        for case in (
            "test_the_fea_beam_meshes_at_each_of_the_five_levels_and_each_level_has_more_nodes_than_the_last",
            "test_fixed_and_the_force_resolve_to_the_two_end_faces_and_each_holds_every_node_of_its_face",
            "test_two_runs_give_the_same_counts_groups_and_quality_and_each_map_names_its_mesh_s_digest",
            "test_a_step_gmsh_can_t_read_is_fea_mesh_failed",
            "test_a_load_witness_off_the_step_or_on_an_edge_is_fea_feature_unknown_with_no_output[off-the-end-face]",
            "test_a_load_witness_off_the_step_or_on_an_edge_is_fea_feature_unknown_with_no_output[on-the-end-face-s-edge]",
            "test_a_load_witness_left_from_an_earlier_step_on_a_face_with_another_normal_is_fea_feature_unknown",
            "test_the_revised_box_with_both_witnesses_on_its_ends_resolves_each_to_its_end_face",
        )
    ),
    (
        MESH_CASES,
        "test_the_kirsch_plate_s_curved_hole_meshes_to_straight_sided_elements_and_the_same_bytes_twice",
    ),
    *(
        (SOLVE_CASES, case)
        for case in (
            "test_at_the_finest_level_the_fea_beam_s_tip_deflection_lies_within_3_percent_of_euler_bernoulli_s_2_mm",
            "test_at_the_finest_level_the_fea_bar_extends_within_2_percent_of_f_l_over_e_a_0_005_mm",
            "test_with_a_20_mm_zone_the_largest_von_mises_stress_lies_within_5_percent_of_the_4_8_mpa_bending_stress",
            "test_the_reaction_and_the_resultant_each_equal_the_applied_10_n_within_a_tenth_of_a_percent[beam]",
            "test_the_reaction_and_the_resultant_each_equal_the_applied_10_n_within_a_tenth_of_a_percent[bar]",
            "test_a_ccx_that_drops_the_load_is_unknown_with_fea_load_mismatch_and_no_value",
            "test_two_solves_of_one_request_give_identical_numbers",
            "test_two_differently_loaded_faces_that_share_an_edge_solve_as_the_deck_of_their_summed_nodal_loads",
            "test_a_small_force_ccx_dropped_beside_a_large_one_on_a_shared_edge_is_a_load_mismatch",
        )
    ),
    *(
        (TOPOPT_CASES, case)
        for case in (
            "test_the_cantilever_converges_within_200_iterations_to_the_volume_target",
            "test_the_final_compliance_is_below_that_of_a_uniform_density_of_0_4_on_the_same_mesh",
            "test_the_record_names_the_mesh_digest_the_version_the_part_the_load_cases_and_the_keep_set",
            "test_two_runs_give_the_same_units_groups_mesh_quality_density_bounds_and_achieved_fraction",
            "test_the_field_is_one_vtu_with_one_value_for_each_element_and_no_step_stl_or_glb_is_written",
            "test_a_run_stopped_before_it_converges_returns_its_field_with_topopt_not_converged",
        )
    ),
)
"""The cases a pass needs, as (test module, test function, with its parameter): each in the JUnit reports and passed.
Counts alone would let a base-only run, or any other green tests, qualify a leg without the host's export and
read-back, without the document builder's acceptance on the lamp (a case deselected or left out of the run would
otherwise leave it green), without the bundle's gmsh and ccx started, by setup and through the real provider host, without a mesh
by that gmsh, without a solve by that ccx, without the build job's studies on both, or without the topology run on that
gmsh's mesh."""


def digest(root: Path, paths: tuple[str, ...]) -> str:
    """The CI digest of the files Git tracks under ``paths`` in the checkout at ``root``. Refuses paths that hold no
    tracked file, so a renamed folder can't leave the digest empty."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", *paths],  # noqa: S607 - git from PATH, as CI's checkout has it
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    files = sorted({name for name in listed.split("\0") if name})
    if not files:
        raise ValueError(f"no tracked file under {', '.join(paths)}")
    lines = "".join(f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}\n" for name in files)
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class TestCounts:
    """The counts of a JUnit report, summed over its test suites."""

    total: int
    failures: int
    errors: int
    skipped: int


def junit_suites(paths: list[Path]) -> list[ElementTree.Element] | None:
    """The test suites of the JUnit reports at ``paths``, or None when one is missing or can't be read."""
    suites: list[ElementTree.Element] = []
    for path in paths:
        try:
            root = ElementTree.parse(path).getroot()  # noqa: S314 - the report this job's pytest wrote
        except (OSError, ElementTree.ParseError):
            return None
        suites += [root] if root.tag == "testsuite" else root.findall("testsuite")
    return suites


def junit_cases(suites: list[ElementTree.Element]) -> dict[tuple[str, str], str]:
    """The outcome, ``passed`` or the first problem found (``failed``, ``errored``, ``skipped``), of each case in
    ``suites``, by (test module, test function). A module is the last dotted part of the case's class name."""
    problems = {"failure": "failed", "error": "errored", "skipped": "skipped"}
    found: dict[tuple[str, str], str] = {}
    for case in (each for suite in suites for each in suite.iter("testcase")):
        module = case.get("classname", "").rsplit(".", 1)[-1]
        outcome = next((problems[child.tag] for child in case if child.tag in problems), "passed")
        key = (module, case.get("name", ""))
        if found.get(key, "passed") == "passed":
            found[key] = outcome
    return found


def junit_counts(suites: list[ElementTree.Element]) -> TestCounts:
    """The counts of ``suites``, summed."""

    def total(name: str) -> int:
        return sum(int(suite.get(name, "0")) for suite in suites)

    return TestCounts(total("tests"), total("failures"), total("errors"), total("skipped"))


def lock_problem(root: Path) -> str | None:
    """Why the shipped lock doesn't match its manifest's sha256, or None when it does."""
    pinned = tomllib.loads((root / MANIFEST).read_text(encoding="utf-8"))["environment"]["lock"]["sha256"]
    actual = hashlib.sha256((root / LOCK).read_bytes()).hexdigest()
    return (
        None if actual == pinned else f"the shipped lock has sha256 {actual}, but its manifest pins {pinned}"
    )


def evidence_name(version: str, platform: str) -> str:
    """The file and artifact name of one record (FR-049): a record for each platform and qualification key, named by
    the version and the platform, so two supported versions on one platform each have their own."""
    return f"freecad-evidence-{version}-{platform}.json"


def archive_sha256(version: str, platform: str, versions: VersionList | None = None) -> str | None:
    """The sha256 ``freecad-versions.toml`` pins for ``version``'s archive on ``platform``, or None. ``versions`` is
    the shipped list unless a test gives one."""
    from benchhand_core.freecad.versions import downloads, shipped  # noqa: PLC0415 - the workspace's own

    entry = (shipped() if versions is None else versions).find(version)
    if entry is None:
        return None
    return next((each.sha256 for each in downloads(entry) if each.name.value == platform), None)


def this_platform() -> str | None:
    from benchhand_core.freecad.host import Host  # noqa: PLC0415 - the workspace's own

    found = Host.current().platform
    return None if found is None else found.value


def case_problems(cases: dict[tuple[str, str], str]) -> list[str]:
    """Each of ``REQUIRED_CASES`` that is missing from ``cases`` or didn't pass."""
    return [
        f"the required case {module}::{name} {cases.get((module, name), 'is not in the report')}"
        for module, name in REQUIRED_CASES
        if cases.get((module, name)) != "passed"
    ]


def reasons(
    steps: dict[str, str],
    suites: list[ElementTree.Element] | None,
    *,
    platform: str,
    archive: str | None,
    root: Path,
) -> list[str]:
    """Each reason the leg isn't a pass; none for a pass."""
    found = [f"the step {name} was not given" for name in REQUIRED_STEPS if name not in steps]
    found += [
        f"the step {name} gave {outcome}" for name, outcome in sorted(steps.items()) if outcome != "success"
    ]
    if suites is None:
        found.append("the tests wrote no JUnit report")
    elif (counts := junit_counts(suites)).total == 0 or counts.failures or counts.errors or counts.skipped:
        found.append(
            f"the tests ran {counts.total} with {counts.failures} failed, {counts.errors} errors and "
            f"{counts.skipped} skipped; a pass needs at least one, all passed and none skipped"
        )
    if suites is not None:
        found += case_problems(junit_cases(suites))
    if (problem := lock_problem(root)) is not None:
        found.append(problem)
    if archive is None:
        found.append(f"freecad-versions.toml pins no archive for {platform}")
    if (machine := this_platform()) != platform:
        found.append(f"the leg is {platform}, but this machine is {machine}")
    return found


def record(
    args: argparse.Namespace, root: Path = ROOT, versions: VersionList | None = None
) -> dict[str, object]:
    """The evidence record of this leg."""
    steps = dict(step.split("=", 1) for step in args.step)
    suites = junit_suites(args.junit)
    counts = None if suites is None else junit_counts(suites)
    archive = archive_sha256(args.version, args.platform, versions)
    failed = reasons(steps, suites, platform=args.platform, archive=archive, root=root)
    server, repository, run = (
        os.environ.get(name) for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    )
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],  # noqa: S607 - git from PATH
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return {
        "version": args.version,
        "platform": args.platform,
        "commit": commit,
        "runUrl": f"{server}/{repository}/actions/runs/{run}" if server and repository and run else None,
        "key": {
            "archiveSha256": archive,
            "runtimeDigest": digest(root, RUNTIME_PATHS),
            "lockSha256": hashlib.sha256((root / LOCK).read_bytes()).hexdigest(),
            "suiteRevision": digest(root, SUITE_PATHS),
        },
        "steps": steps,
        "tests": None if counts is None else asdict(counts),
        "result": "fail" if failed else "pass",
        "reasons": failed,
    }


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Write a FreeCAD qualification leg's evidence record.")
    parser.add_argument("--version", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument(
        "--junit", type=Path, action="append", required=True, help="once for each JUnit report"
    )
    parser.add_argument(
        "--step", action="append", default=[], help="<name>=<outcome>, as steps.<id>.outcome gives"
    )
    parser.add_argument(
        "--out", type=Path, help="the record's file, by default evidence_name(version, platform)"
    )
    args = parser.parse_args(argv)
    if args.out is None:
        args.out = Path(evidence_name(args.version, args.platform))
    if any("=" not in step for step in args.step):
        parser.error("each --step is <name>=<outcome>")
    return args


def summary(evidence: dict[str, object]) -> str:
    """The record as the leg's step summary, in Markdown."""
    key, reasons = evidence["key"], evidence["reasons"]
    assert isinstance(key, dict) and isinstance(reasons, list)
    lines = [
        f"### FreeCAD {evidence['version']} on {evidence['platform']}: {evidence['result']}",
        f"- commit: `{evidence['commit']}`",
        *(f"- {name}: `{value}`" for name, value in key.items()),
        *(f"- not a pass: {reason}" for reason in reasons),
    ]
    return "\n".join(lines) + "\n"


CUT_PLATFORMS = ("linux-x86_64", "linux-aarch64")
"""The legs whose records a cut needs, at its head: the Linux ones. macOS stays report-only (owner decision D22)."""


def credit_problems(records: list[dict[str, object]], head: str) -> list[str]:
    """Why ``records`` don't qualify the commit ``head`` for a cut; none when they do. Each platform of
    ``CUT_PLATFORMS`` needs a record of ``head`` that passed: a missing, failed or skipped leg is no evidence, and nor
    is a record of another commit, which proves another suite."""
    found = []
    for platform in CUT_PLATFORMS:
        own = [each for each in records if each.get("platform") == platform]
        if not own:
            found.append(f"no evidence record of {platform}")
            continue
        at_head = [each for each in own if each.get("commit") == head]
        if not at_head:
            commits = ", ".join(sorted(str(each.get("commit")) for each in own))
            found.append(f"the {platform} record is of {commits}, not of the head {head}")
        elif not any(each.get("result") == "pass" and each.get("reasons") == [] for each in at_head):
            found.append(f"the {platform} record of {head} is no pass: {at_head[0].get('reasons')}")
    return found


def credit(argv: list[str]) -> int:
    """``credit --head <sha> <record>...``: exit 0 when the records qualify ``head`` for a cut, else 1 with each
    problem on stderr; 2 for bad arguments."""
    parser = argparse.ArgumentParser(description="Check the qualification records a cut needs, at its head.")
    parser.add_argument("--head", required=True, help="the commit the cut is of")
    parser.add_argument("records", type=Path, nargs="*", help="the legs' evidence records")
    args = parser.parse_args(argv)
    records = []
    for path in args.records:
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            print(f"{path}: unreadable record: {error}", file=sys.stderr)
            return 1
    problems = credit_problems(records, args.head)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["credit"]:
        return credit(argv[1:])
    args = parse(argv)
    evidence = record(args)
    args.out.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2))
    if summary_file := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary_file).open("a", encoding="utf-8") as handle:
            handle.write(summary(evidence))
    return 0 if evidence["result"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
