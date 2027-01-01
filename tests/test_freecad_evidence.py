# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A qualification leg's evidence record (spec 015, FR-049, FR-055; ``tools/ci/freecad_evidence.py``): its key, and
that only a leg with every step successful and every required case in its reports, passed, is a pass."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import freecad_evidence
import pytest
from benchhand_core.freecad.versions import downloads, read_versions, shipped

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="needs git")
EXPORT = "test_the_host_builds_the_shipped_lock_and_exports_a_read_back_document"
CANDIDATE = "test_an_installed_candidate_builds_freecad_from_the_downloaded_wheelhouse_and_exports_a_document"


def report(
    cases: list[tuple[str, str]], *, skipped: tuple[str, ...] = (), failed: tuple[str, ...] = ()
) -> str:
    """A pytest JUnit report of ``cases`` (test module, test function), as pytest writes class names."""
    body = "".join(
        f'<testcase classname="providers.freecad.tests.{module}" name="{name}">'
        + ("<skipped/>" if name in skipped else "<failure/>" if name in failed else "")
        + "</testcase>"
        for module, name in cases
    )
    count = len(cases)
    return (
        f'<testsuites><testsuite tests="{count}" failures="{len(failed)}" errors="0" skipped="{len(skipped)}">'
        f"{body}</testsuite></testsuites>"
    )


REQUIRED = list(freecad_evidence.REQUIRED_CASES)
BASE = "test_base_cases_freecad"
BASE_NAMES = (
    "test_the_list_pins_an_archive_of_the_candidate_for_this_platform",
    "test_the_lookup_reads_exactly_the_version_and_follows_its_status",
    "test_freecad_starts_headless_and_reports_its_version",
    "test_part_techdraw_and_assembly_import",
    "test_the_techdraw_templates_are_there_and_a_page_loads_one",
)
TOOLS_MODULE = "test_solver_tools_freecad"
SOLVER = [
    (
        TOOLS_MODULE,
        "test_the_bundle_holds_the_tool_beside_freecadcmd_and_it_starts_with_nothing_but_path[ccx]",
    ),
    (
        TOOLS_MODULE,
        "test_the_bundle_holds_the_tool_beside_freecadcmd_and_it_starts_with_nothing_but_path[gmsh]",
    ),
    (
        TOOLS_MODULE,
        "test_the_tool_loads_the_bundles_libraries_through_its_own_rpath_with_no_library_path_set[ccx]",
    ),
    (
        TOOLS_MODULE,
        "test_the_tool_loads_the_bundles_libraries_through_its_own_rpath_with_no_library_path_set[gmsh]",
    ),
    (TOOLS_MODULE, "test_each_shipped_version_is_one_that_setup_and_the_provider_accept"),
    (TOOLS_MODULE, "test_setup_finds_both_tools_in_the_managed_install_and_plans_no_step"),
    (
        "test_solver_calculix_host",
        "test_the_checkout_cli_starts_the_provider_and_it_runs_the_real_gmsh_and_ccx_of_the_managed_freecad",
    ),
]
"""The bundle's solver cases, by name as pytest's JUnit report gives each, with its parameter."""
ACCEPTANCE_MODULE = "test_acceptance_document"
ACCEPTANCE = [
    (ACCEPTANCE_MODULE, name)
    for name in (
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
]
"""The document builder's acceptance from installed wheels on the lamp (M4.18), one case per sentence of it."""
JOURNEY_MODULE = "test_acceptance_journey"
FCSTD = "test_the_lamp_fdm_full_release_holds_the_freecad_document_its_build_made"
JOURNEY = [
    (JOURNEY_MODULE, name)
    for name in (
        "test_the_lamp_fdm_full_release_holds_its_assembly_guide_and_both_sheets_and_the_recipient_opens_it",
        FCSTD,
        "test_a_backup_of_the_lamp_holding_a_released_large_output_and_a_recovered_file_passes_benchhand_verify",
    )
]
"""M5.6's journey on lamp-fdm-full: the three cases that read its one release, with this FreeCAD."""
ANALYSIS = [
    (
        "test_build_fea_ccx",
        "test_the_fea_beam_converges_within_five_levels_to_euler_bernoulli_s_tip_deflection",
    ),
    (
        "test_build_fea_ccx",
        "test_the_fea_ear_wholly_inside_the_zone_gives_strength_ineligible_and_keeps_its_stiffness",
    ),
    ("test_build_fea_ccx", "test_a_ccx_that_exits_1_leaves_both_checks_unknown_with_fea_solver_failed"),
    (
        "test_build_fea_ccx",
        "test_the_beam_built_in_at_both_ends_converges_to_the_analytic_mid_span_deflection",
    ),
    (
        "test_build_fea_ccx",
        "test_the_beam_built_in_at_both_ends_gets_only_its_regional_strength_with_its_ends_named_as_rising",
    ),
    (
        "test_build_fea_ccx",
        "test_the_necked_beam_s_peak_is_its_neck_s_bending_stress_with_every_band_below_80_percent_of_it",
    ),
    (
        "test_build_fea_ccx",
        "test_the_necked_beam_s_requirement_gets_only_its_regional_safety_factor_and_no_whole_part_credit",
    ),
    *(
        ("test_release_providers", name)
        for name in (
            "test_an_installed_candidate_records_fea_strength_and_stiffness_of_lamp_fdm_fea_converged_with_measured_or_unknown_not_converged",
            "test_two_clean_builds_of_lamp_fdm_fea_on_one_host_give_identical_numbers",
        )
    ),
    (
        "test_build_fea_ccx",
        "test_the_kirsch_plate_converges_to_the_peak_at_its_hole_s_edge_on_straight_sided_elements",
    ),
]
"""The static analysis with the bundle's gmsh and ccx, from the reports of the build job's own cases, the Kirsch
plate's among them, and of the lamp's build through an installed candidate (M3.18)."""
MESH_MODULE = "test_mesh_gmsh"
SOLVE_MODULE = "test_solve_ccx"
WITNESS_CASE = "test_a_load_witness_off_the_step_or_on_an_edge_is_fea_feature_unknown_with_no_output"
MESH = [
    (
        MESH_MODULE,
        "test_the_fea_beam_meshes_at_each_of_the_five_levels_and_each_level_has_more_nodes_than_the_last",
    ),
    (
        MESH_MODULE,
        "test_fixed_and_the_force_resolve_to_the_two_end_faces_and_each_holds_every_node_of_its_face",
    ),
    (
        MESH_MODULE,
        "test_two_runs_give_the_same_counts_groups_and_quality_and_each_map_names_its_mesh_s_digest",
    ),
    (MESH_MODULE, "test_a_step_gmsh_can_t_read_is_fea_mesh_failed"),
    (MESH_MODULE, f"{WITNESS_CASE}[off-the-end-face]"),
    (MESH_MODULE, f"{WITNESS_CASE}[on-the-end-face-s-edge]"),
    (
        MESH_MODULE,
        "test_a_load_witness_left_from_an_earlier_step_on_a_face_with_another_normal_is_fea_feature_unknown",
    ),
    (MESH_MODULE, "test_the_revised_box_with_both_witnesses_on_its_ends_resolves_each_to_its_end_face"),
    (
        MESH_MODULE,
        "test_the_kirsch_plate_s_curved_hole_meshes_to_straight_sided_elements_and_the_same_bytes_twice",
    ),
    (
        SOLVE_MODULE,
        "test_at_the_finest_level_the_fea_beam_s_tip_deflection_lies_within_3_percent_of_euler_bernoulli_s_2_mm",
    ),
    (SOLVE_MODULE, "test_at_the_finest_level_the_fea_bar_extends_within_2_percent_of_f_l_over_e_a_0_005_mm"),
    (
        SOLVE_MODULE,
        "test_with_a_20_mm_zone_the_largest_von_mises_stress_lies_within_5_percent_of_the_4_8_mpa_bending_stress",
    ),
    (
        SOLVE_MODULE,
        "test_the_reaction_and_the_resultant_each_equal_the_applied_10_n_within_a_tenth_of_a_percent[beam]",
    ),
    (
        SOLVE_MODULE,
        "test_the_reaction_and_the_resultant_each_equal_the_applied_10_n_within_a_tenth_of_a_percent[bar]",
    ),
    (SOLVE_MODULE, "test_a_ccx_that_drops_the_load_is_unknown_with_fea_load_mismatch_and_no_value"),
    (SOLVE_MODULE, "test_two_solves_of_one_request_give_identical_numbers"),
    (
        SOLVE_MODULE,
        "test_two_differently_loaded_faces_that_share_an_edge_solve_as_the_deck_of_their_summed_nodal_loads",
    ),
    (SOLVE_MODULE, "test_a_small_force_ccx_dropped_beside_a_large_one_on_a_shared_edge_is_a_load_mismatch"),
]
"""``solver/mesh`` with the bundle's gmsh and ``solver/solve`` with its ccx, from the solver provider's own report."""
TOPOPT_MODULE = "test_topopt_run"
TOPOPT = [
    (TOPOPT_MODULE, name)
    for name in (
        "test_the_cantilever_converges_within_200_iterations_to_the_volume_target",
        "test_the_final_compliance_is_below_that_of_a_uniform_density_of_0_4_on_the_same_mesh",
        "test_the_record_names_the_mesh_digest_the_version_the_part_the_load_cases_and_the_keep_set",
        "test_two_runs_give_the_same_units_groups_mesh_quality_density_bounds_and_achieved_fraction",
        "test_the_field_is_one_vtu_with_one_value_for_each_element_and_no_step_stl_or_glb_is_written",
        "test_a_run_stopped_before_it_converges_returns_its_field_with_topopt_not_converged",
    )
]
"""The topology run with the bundle's gmsh (M3.21), from its own report."""
GREEN = ("install=success", "tests=success", "mesh=success", "topopt=success")
ROOT_CASES = [case for case in REQUIRED if case not in ANALYSIS and case not in MESH and case not in TOPOPT]
"""The cases of the root workspace's report."""
PASSED = report(REQUIRED)
SKIPPED = report(REQUIRED, skipped=tuple(name for _, name in REQUIRED[:5]))


def repository(root: Path, files: dict[str, bytes]) -> Path:
    assert GIT is not None
    subprocess.run([GIT, "init", "-q", str(root)], check=True)
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    subprocess.run([GIT, "-C", str(root), "add", "."], check=True)
    return root


def run(tmp_path: Path, junit: str | list[str | None] | None, *steps: str) -> tuple[int, dict[str, object]]:
    """The tool run on this checkout for this machine's platform, with a JUnit report of ``junit``, or one of each
    of a list of them (none for None)."""
    platform = freecad_evidence.this_platform()
    assert platform is not None
    given: list[str | None] = [junit] if isinstance(junit, str) else junit or [None]
    reports = []
    for index, body in enumerate(given):
        reports.append(tmp_path / f"junit-{index}.xml")
        if body is not None:
            reports[-1].write_text(body)
    out = tmp_path / "evidence.json"
    argv = [
        "--version",
        "1.1.4",
        "--platform",
        platform,
        *(f"--junit={each}" for each in reports),
        "--out",
        str(out),
    ]
    code = freecad_evidence.main([*argv, *(f"--step={step}" for step in steps)])
    return code, json.loads(out.read_text())


def test_the_digest_is_sha256sum_over_the_tracked_files_sorted_by_path(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo", {"b/two.txt": b"2\n", "a/one.txt": b"1\n", "c/other.txt": b"3\n"})
    (root / "a" / "untracked.txt").write_text("not tracked\n")
    lines = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        for name, data in (("a/one.txt", b"1\n"), ("b/two.txt", b"2\n"))
    )
    assert freecad_evidence.digest(root, ("b", "a")) == hashlib.sha256(lines.encode()).hexdigest()


def test_a_renamed_file_with_equal_bytes_changes_the_digest(tmp_path: Path) -> None:
    before = freecad_evidence.digest(repository(tmp_path / "one", {"a/one.txt": b"1\n"}), ("a",))
    after = freecad_evidence.digest(repository(tmp_path / "two", {"a/renamed.txt": b"1\n"}), ("a",))
    assert before != after


def test_paths_that_hold_no_tracked_file_are_refused(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo", {"a/one.txt": b"1\n"})
    with pytest.raises(ValueError, match="no tracked file"):
        freecad_evidence.digest(root, ("missing",))


def test_a_leg_whose_steps_succeeded_and_whose_tests_all_passed_is_a_pass_keyed_by_four_inputs(
    tmp_path: Path,
) -> None:
    code, evidence = run(tmp_path, PASSED, *GREEN)

    platform = freecad_evidence.this_platform()
    entry = shipped().find("1.1.4")
    assert entry is not None
    pinned = next(each.sha256 for each in downloads(entry) if each.name.value == platform)
    lock = (ROOT / freecad_evidence.LOCK).read_bytes()
    assert (code, evidence["result"], evidence["reasons"]) == (0, "pass", [])
    assert evidence["key"] == {
        "archiveSha256": pinned,
        "runtimeDigest": freecad_evidence.digest(ROOT, freecad_evidence.RUNTIME_PATHS),
        "lockSha256": hashlib.sha256(lock).hexdigest(),
        "suiteRevision": freecad_evidence.digest(ROOT, freecad_evidence.SUITE_PATHS),
    }
    assert evidence["tests"] == {"total": len(REQUIRED), "failures": 0, "errors": 0, "skipped": 0}


def test_skipped_tests_are_no_evidence(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, SKIPPED, *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        f"the tests ran {len(REQUIRED)} with 0 failed, 0 errors and 5 skipped; a pass needs at least one, all passed "
        "and none skipped",
        *(f"the required case {module}::{name} skipped" for module, name in REQUIRED[:5]),
    ]


def test_a_failed_install_and_no_junit_report_fail_the_leg(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, None, "install=failure", "tests=skipped", "mesh=skipped", "topopt=skipped")
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        "the step install gave failure",
        "the step mesh gave skipped",
        "the step tests gave skipped",
        "the step topopt gave skipped",
        "the tests wrote no JUnit report",
    ]
    assert evidence["tests"] is None


def test_the_required_cases_are_the_base_checks_the_export_and_read_back_and_the_bundles_solver_tools() -> (
    None
):
    assert REQUIRED[:7] == [
        *((BASE, name) for name in BASE_NAMES),
        ("test_document_export_freecad", EXPORT),
        ("test_release_freecad", CANDIDATE),
    ]
    assert REQUIRED[7:] == [*ACCEPTANCE, *JOURNEY, *SOLVER, *ANALYSIS, *MESH, *TOPOPT]


def test_a_green_leg_without_solver_cases_is_not_qualified(tmp_path: Path) -> None:
    """The seven cases of FreeCAD and the provider, all passed, with every step a success: no evidence that the
    bundle's gmsh and ccx start, so no pass."""
    code, evidence = run(tmp_path, report(REQUIRED[:7]), *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        f"the required case {module}::{name} is not in the report"
        for module, name in [*ACCEPTANCE, *JOURNEY, *SOLVER, *ANALYSIS, *MESH, *TOPOPT]
    ]


def test_a_leg_with_the_mesh_and_topology_cases_in_their_own_reports_is_a_pass(tmp_path: Path) -> None:
    """The workflow's four reports: the root workspace's, the solver provider's ``solver/mesh`` one, the build job's
    static analysis and the topology run's."""
    code, evidence = run(
        tmp_path, [report(ROOT_CASES), report(MESH), report(ANALYSIS), report(TOPOPT)], *GREEN
    )
    assert (code, evidence["result"], evidence["reasons"]) == (0, "pass", [])
    assert evidence["tests"] == {"total": len(REQUIRED), "failures": 0, "errors": 0, "skipped": 0}


def test_a_leg_whose_mesh_cases_all_skipped_or_whose_mesh_report_is_missing_is_not_qualified(
    tmp_path: Path,
) -> None:
    """The review's gap (PR #1185, round 1): a mesh step whose every case skipped, as it does without a gmsh, left a
    passing record, since its outcome and its report weren't evidence."""
    skipped = report(MESH, skipped=tuple(name for _, name in MESH))
    code, evidence = run(tmp_path, [report(ROOT_CASES), skipped, report(ANALYSIS), report(TOPOPT)], *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        f"the tests ran {len(REQUIRED)} with 0 failed, 0 errors and {len(MESH)} skipped; a pass needs at least one, "
        "all passed and none skipped",
        *(f"the required case {module}::{name} skipped" for module, name in MESH),
    ]
    (tmp_path / "none").mkdir()
    code, evidence = run(
        tmp_path / "none", [report(ROOT_CASES), None, report(ANALYSIS), report(TOPOPT)], *GREEN
    )
    assert (code, evidence["reasons"]) == (1, ["the tests wrote no JUnit report"])


@pytest.mark.parametrize("missing", [*SOLVER, *ANALYSIS, *MESH, *TOPOPT], ids=lambda case: case[1])
def test_a_green_leg_without_any_one_solver_case_is_not_qualified(
    tmp_path: Path, missing: tuple[str, str]
) -> None:
    code, evidence = run(tmp_path, report([case for case in REQUIRED if case != missing]), *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [f"the required case {missing[0]}::{missing[1]} is not in the report"]


def test_a_missing_install_outcome_fails_the_leg(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, PASSED, "tests=success", "mesh=success", "topopt=success")
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == ["the step install was not given"]


def test_no_step_outcome_fails_the_leg_for_each_missing_step(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, PASSED)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        "the step install was not given",
        "the step tests was not given",
        "the step mesh was not given",
        "the step topopt was not given",
    ]


def test_a_green_run_without_the_host_export_and_read_back_fails_the_leg(tmp_path: Path) -> None:
    base_only = report([case for case in REQUIRED if case[1] != EXPORT])
    code, evidence = run(tmp_path, base_only, *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        f"the required case test_document_export_freecad::{EXPORT} is not in the report"
    ]


def test_a_green_run_without_the_installed_candidates_export_fails_the_leg(tmp_path: Path) -> None:
    """The checkout's export passes and the candidate's doesn't run: no evidence that an installed release builds
    the FreeCAD environment from its own wheels, so no pass."""
    without = report([case for case in REQUIRED if case[1] != CANDIDATE])
    code, evidence = run(tmp_path, without, *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        f"the required case test_release_freecad::{CANDIDATE} is not in the report"
    ]


@pytest.mark.parametrize("missing", ACCEPTANCE, ids=lambda case: case[1])
def test_a_green_run_with_an_acceptance_case_deselected_fails_the_leg(
    tmp_path: Path, missing: tuple[str, str]
) -> None:
    """PR #1237 review (P2): every other case passed, and one case of the document builder's acceptance isn't in the
    report, as a ``-k`` or a deselect leaves it: no evidence for that sentence of M4.18's acceptance, so no pass."""
    code, evidence = run(tmp_path, report([case for case in REQUIRED if case != missing]), *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [f"the required case {missing[0]}::{missing[1]} is not in the report"]


def test_the_suite_revision_covers_the_acceptance_module_its_mcp_client_and_its_lamp() -> None:
    """PR #1237 review (P2): an edit of the acceptance's test, of the MCP client it drives the installed host with,
    or of the lamp it builds, changes the suite digest, so a record of another suite never stands for this one."""
    tracked = subprocess.run(
        ["git", "ls-files", "--", *freecad_evidence.SUITE_PATHS],  # noqa: S607 - git from PATH, as CI's checkout has it
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert {
        "tests/test_acceptance_document.py",
        "tests/_rc_mcp.py",
        "tests/fixtures/lamp-fdm/benchhand.toml",
        "tests/test_acceptance_journey.py",
        "tests/fixtures/lamp-fdm-full/benchhand.toml",
        "tests/_rc_m4.py",
        "tests/_rc_release.py",
        "ui/viewer/scripts/probe.mjs",
    } <= set(tracked)


def test_a_green_run_of_other_tests_fails_the_leg_for_every_required_case(tmp_path: Path) -> None:
    other = report([("test_other", "test_one")] * 5)
    code, evidence = run(tmp_path, other, *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert len(evidence["reasons"]) == len(REQUIRED)  # type: ignore[arg-type]


def test_a_required_case_that_failed_fails_the_leg(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, report(REQUIRED, failed=(EXPORT,)), *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert f"the required case test_document_export_freecad::{EXPORT} failed" in evidence["reasons"]  # type: ignore[operator]


def test_a_leg_that_gives_no_topology_step_or_cases_is_not_qualified(tmp_path: Path) -> None:
    """P2 regression (PR #1207, round 1): the topology step ran without its outcome or its report in the evidence,
    so a leg whose topology run failed, or never ran, still left a passing record."""
    code, evidence = run(tmp_path, [report(ROOT_CASES), report(MESH), report(ANALYSIS)], *GREEN[:3])
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        "the step topopt was not given",
        *(f"the required case {module}::{name} is not in the report" for module, name in TOPOPT),
    ]
    failed = report(TOPOPT, failed=(TOPOPT[0][1],))
    (tmp_path / "failed").mkdir()
    code, evidence = run(
        tmp_path / "failed", [report(ROOT_CASES), report(MESH), report(ANALYSIS), failed], *GREEN
    )
    assert (code, evidence["reasons"]) == (
        1,
        [
            f"the tests ran {len(REQUIRED)} with 1 failed, 0 errors and 0 skipped; a pass needs at least one, all "
            "passed and none skipped",
            f"the required case {TOPOPT_MODULE}::{TOPOPT[0][1]} failed",
        ],
    )


def two_supported_entries(platform: str) -> str:
    """A list that holds two supported versions, each with its own archive on ``platform``."""
    kind = "dmg" if platform.startswith("macos") else "appimage"
    return "".join(
        f"""
[[versions]]
version = "{version}"
status = "supported"
release_url = "https://example.com/{version}"
checksums_url = "https://example.com/{version}/"

[[versions.platforms]]
name = "{platform}"
kind = "{kind}"
url = "https://example.com/{version}/freecad.{kind}"
sha256 = "{fill * 64}"
"""
        for version, fill in (("1.2.0", "a"), ("1.1.4", "b"))
    )


def test_two_supported_versions_on_one_platform_each_leave_a_passing_record_of_their_own(
    tmp_path: Path,
) -> None:
    """FR-049: one record for each platform and qualification key, so a second supported version on a platform neither
    overwrites the first one's record nor shares its key."""
    platform = freecad_evidence.this_platform()
    assert platform is not None
    listed = read_versions(two_supported_entries(platform).encode())
    assert listed.findings == ()
    (tmp_path / "junit.xml").write_text(PASSED)
    records = {}
    for version in ("1.2.0", "1.1.4"):
        args = freecad_evidence.parse(
            ["--version", version, "--platform", platform, f"--junit={tmp_path / 'junit.xml'}"]
            + [f"--step={step}" for step in GREEN]
        )
        records[version] = (args.out.name, freecad_evidence.record(args, versions=listed))
    assert {version: name for version, (name, _) in records.items()} == {
        "1.2.0": f"freecad-evidence-1.2.0-{platform}.json",
        "1.1.4": f"freecad-evidence-1.1.4-{platform}.json",
    }
    assert {version: (found["result"], found["reasons"]) for version, (_, found) in records.items()} == {
        "1.2.0": ("pass", []),
        "1.1.4": ("pass", []),
    }
    keys = {version: found["key"] for version, (_, found) in records.items()}
    assert {version: key["archiveSha256"] for version, key in keys.items()} == {  # type: ignore[index]
        "1.2.0": "a" * 64,
        "1.1.4": "b" * 64,
    }
    assert keys["1.2.0"] != keys["1.1.4"]


def test_a_leg_that_proves_the_fcstd_alone_is_no_pass(tmp_path: Path) -> None:
    """PR #1742 review (P1 #4): a dispatch that selects only the journey's FCStd case leaves the guide, the sheets,
    the recipient's opening and the restored backup of that same release unproven, so the leg is no pass."""
    fcstd_only = [case for case in REQUIRED if case[0] != JOURNEY_MODULE or case[1] == FCSTD]
    code, evidence = run(tmp_path, report(fcstd_only), *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        f"the required case {module}::{name} is not in the report"
        for module, name in JOURNEY
        if name != FCSTD
    ]


def test_a_leg_whose_journey_cases_skipped_without_a_freecad_is_no_pass(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, report(REQUIRED, skipped=(FCSTD,)), *GREEN)
    assert (code, evidence["result"]) == (1, "fail")
    assert f"the required case {JOURNEY_MODULE}::{FCSTD} skipped" in evidence["reasons"]  # type: ignore[operator]


def records(tmp_path: Path, junit: str) -> list[dict[str, object]]:
    """A leg's record of this checkout's HEAD from ``junit``, as each Linux leg of the cut would write it."""
    tmp_path.mkdir()
    _, evidence = run(tmp_path, junit, *GREEN)
    return [{**evidence, "platform": platform} for platform in freecad_evidence.CUT_PLATFORMS]


def test_the_cut_credits_only_passing_linux_records_of_its_head(tmp_path: Path) -> None:
    """PR #1742 review (P1 #4): the cut needs head-bound Linux evidence for the whole release. A full same-head pass
    credits it; a missing leg, a skipped or FCStd-only leg, and a record of another commit don't."""
    passed = records(tmp_path / "passed", PASSED)
    head = str(passed[0]["commit"])
    skipped = records(tmp_path / "skipped", report(REQUIRED, skipped=(FCSTD,)))
    fcstd_only = records(
        tmp_path / "fcstd", report([c for c in REQUIRED if c[0] != JOURNEY_MODULE or c[1] == FCSTD])
    )
    other = "0" * 40

    assert freecad_evidence.credit_problems(passed, head) == []
    assert freecad_evidence.credit_problems(passed[:1], head) == ["no evidence record of linux-aarch64"]
    assert freecad_evidence.credit_problems([], head) == [
        f"no evidence record of {platform}" for platform in freecad_evidence.CUT_PLATFORMS
    ]
    for failed in (skipped, fcstd_only):
        problems = freecad_evidence.credit_problems(failed, head)
        assert [problem.split(":")[0] for problem in problems] == [
            f"the {platform} record of {head} is no pass" for platform in freecad_evidence.CUT_PLATFORMS
        ]
    assert freecad_evidence.credit_problems(passed, other) == [
        f"the {platform} record is of {head}, not of the head {other}"
        for platform in freecad_evidence.CUT_PLATFORMS
    ]


def test_the_credit_command_reads_the_records_and_exits_1_on_a_problem(tmp_path: Path) -> None:
    passed = records(tmp_path / "passed", PASSED)
    head = str(passed[0]["commit"])
    paths = []
    for each in passed:
        paths.append(tmp_path / f"{each['platform']}.json")
        paths[-1].write_text(json.dumps(each))

    assert freecad_evidence.main(["credit", "--head", head, *map(str, paths)]) == 0
    assert freecad_evidence.main(["credit", "--head", head, str(paths[0])]) == 1
    assert freecad_evidence.main(["credit", "--head", head, str(tmp_path / "missing.json")]) == 1
