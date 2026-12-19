# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Recheck verify, run with real git in temporary repositories (spec 013 B6: FR-034 to FR-038, FR-048, FR-052,
FR-060, FR-061, FR-063, FR-064, FR-072, FR-073, FR-077, FR-079; security SEC-004, SEC-006; IR-087).

Each case stamps the project of ``recheck_support.make_project`` (the template record at stage ``detail``, its
parts gate decision staged, HEAD at stage ``ground``) and then judges it. The verify cases of the prototype's
``test_recheck.py`` are ported here; the table that lists all 61 of them is in the pull request."""

from __future__ import annotations

import functools
import json
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.env.probe import ProbeLimits, ProbeResult
from benchhand_core.env.probe import run_probe as real_run_probe
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.recheck import git as recheck_git
from benchhand_core.recheck import limits
from benchhand_core.recheck import stamp as recheck_stamp
from benchhand_core.recheck.git import GIT_UNAVAILABLE, READ_LIMIT, SNAPSHOT_MOVED, SNAPSHOT_UNAVAILABLE
from benchhand_core.recheck.stamp import STAMP_PATH, STRAY_FILE, RecheckStamp, stamp
from benchhand_core.recheck.verify import (
    BASELINE_UNREADABLE,
    MALFORMED,
    NO_TARGET,
    STAMP_MISSING,
    STAMP_STAGE,
    STAMP_STALE,
    THRESHOLD_MISSING,
    THRESHOLD_RAISED,
    RecheckMode,
    RecheckVerdict,
    verify,
)
from benchhand_core.record import documents
from benchhand_core.record.store import save_decision
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.tools import recheck_verify as recheck_verify_tool
from benchhand_core.tools.recheck_verify import TOOL
from recheck_support import (
    APPROVING,
    DAY,
    FLAGS_FILE,
    V1_MANIFEST_PATH,
    decision,
    git,
    init,
    make_project,
    set_stage,
    write_v1_manifest,
)

STAGED, COMMITTED = RecheckMode.staged, RecheckMode.committed
_NEXT_DAY = DAY.replace(day=DAY.day + 1)
_INTERFACES = f"{documents.DESIGN}/interfaces.yaml"
_ASSEMBLY = f"{documents.DESIGN}/assembly.yaml"
_DECISION = f"{documents.DECISIONS_DIR}/DR-001-parts-gate.md"


# --- the project and what the tests do to it ------------------------------------------------------------------


def _stamped(root: Path, today: Any = DAY) -> RecheckStamp:
    with ProjectLock.hold(root) as lock:
        written = stamp(root, lock, assessor=APPROVING, today=today)
    assert isinstance(written, RecheckStamp), written
    return written


def _verdict(root: Path, mode: RecheckMode = STAGED) -> RecheckVerdict:
    result = verify(root, mode, assessor=APPROVING, today=DAY)
    assert isinstance(result, RecheckVerdict), result
    assert all(finding.severity is Severity.error for finding in result.findings)  # FR-065
    return result


def _no_verdict(root: Path, code: str, mode: RecheckMode = STAGED) -> Finding:
    result = verify(root, mode, assessor=APPROVING, today=DAY)
    assert isinstance(result, Finding), result
    assert (result.code, result.severity) == (code, Severity.error)
    return result


def _codes(verdict: RecheckVerdict) -> list[str]:
    return [finding.code for finding in verdict.findings]


def _commit(root: Path, message: str = "commit") -> None:
    git(root, "commit", "-q", "-m", message)


def _product(root: Path) -> Path:
    return root / documents.PRODUCT.path


def _set_threshold(root: Path, stage: str | None) -> None:
    """The index's product with ``flow.recheck_from`` at ``stage`` (the line is removed for None)."""
    product = _product(root)
    text = re.sub(
        r"^  recheck_from: .*\n",
        "" if stage is None else f"  recheck_from: {stage}\n",
        product.read_text(),
        flags=re.M,
    )
    product.write_text(text)
    git(root, "add", documents.PRODUCT.path)


def _edit(root: Path, path: str) -> None:
    with (root / path).open("a") as file:
        file.write("# edited\n")
    git(root, "add", path)


def _write_staged(root: Path, path: str, content: str = "added\n") -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    git(root, "add", path)


def _stamp_json(root: Path) -> dict[str, Any]:
    return json.loads((root / STAMP_PATH).read_text())


def _rewrite_stamp(root: Path, **fields: Any) -> None:
    wire = {**_stamp_json(root), **fields}
    (root / STAMP_PATH).write_text(json.dumps(wire))


def _project_over(
    tmp_path: Path, template_design: Path, head_product: Callable[[str], str] | None = lambda text: text
) -> Path:
    """The ``make_project`` project with another product record at HEAD: ``head_product`` maps the template's
    text to HEAD's, and None leaves HEAD with no product record."""
    root = tmp_path / "project"
    assert init(root)
    shutil.copytree(template_design, root / documents.DESIGN)
    product = _product(root)
    text = product.read_text()
    if head_product is None:
        product.unlink()
    else:
        product.write_text(head_product(text))
    write_v1_manifest(root)
    git(root, "add", documents.DESIGN, V1_MANIFEST_PATH)
    git(root, "commit", "-q", "-m", "the record at ground")
    product.write_text(text)
    set_stage(root, "detail")
    save_decision(root, decision())
    git(root, "add", documents.DESIGN)
    return root


def _first_commit_project(tmp_path: Path, template_design: Path) -> Path:
    """The staged record, its decision and v1's sealed manifest in a repository with no commit."""
    root = tmp_path / "project"
    assert init(root)
    shutil.copytree(template_design, root / documents.DESIGN)
    write_v1_manifest(root)
    set_stage(root, "detail")
    save_decision(root, decision())
    git(root, "add", documents.DESIGN, V1_MANIFEST_PATH)
    return root


def _threshold_at(stage: str) -> Callable[[str], str]:
    return lambda text: text.replace("  recheck_from: ground\n", f"  recheck_from: {stage}\n")


# --- a verdict (FR-034, FR-035, FR-064; IR-087) ---------------------------------------------------------------


def test_a_stamp_that_matches_the_staged_record_passes(project: Path) -> None:
    """Ported from test_matching_passing_stamp_is_accepted and test_the_committed_stamp_verifies."""
    _stamped(project)

    assert _verdict(project).model_dump(mode="json") == {
        "mode": "staged",
        "required": True,
        "status": "pass",
        "changed_inputs": [],
        "changed_inputs_omitted": 0,
        "findings": [],
    }


def test_a_stamp_bound_to_one_transition_is_stale_for_a_decision_with_another(project: Path) -> None:
    """FR-032: the stamp binds the transition of DR-001, parts to detail. A stamp bound to another one is stale
    for that decision, though no record file changed."""
    _stamped(project)
    _rewrite_stamp(project, transition={"from": "layout", "to": "parts"})
    _commit(project)

    for mode in (STAGED, COMMITTED):
        verdict = _verdict(project, mode)
        assert (verdict.status.value, _codes(verdict), verdict.changed_inputs) == ("fail", [STAMP_STALE], [])
        assert verdict.findings[0].message == (
            "the recheck stamp binds another transition than decision DR-001 states"
        )


def test_a_stamp_made_before_midnight_verifies_after_it(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR-087's acceptance: the stamp binds the decision, never a date. Stamped once at 23:59 UTC on the clock
    the recheck reads, the unchanged stamp and staged tree still pass once that clock has passed midnight. Ported
    from test_the_stamp_day_is_its_utc_day in the one way that still applies."""
    now = [datetime(DAY.year, DAY.month, DAY.day, 23, 59, tzinfo=UTC)]

    class _Clock(date):
        @classmethod
        def today(cls) -> date:
            return now[0].date()

    monkeypatch.setattr(recheck_stamp, "date", _Clock)
    _stamped(project, today=None)
    stamped_before = (project / STAMP_PATH).read_bytes()
    index_before = git(project, "write-tree")
    now[0] += timedelta(minutes=2)
    assert _Clock.today() == _NEXT_DAY

    verdict = _verdict(project)

    assert (verdict.required, verdict.status.value, _codes(verdict)) == (True, "pass", [])
    assert (project / STAMP_PATH).read_bytes() == stamped_before
    assert git(project, "write-tree") == index_before


def test_a_missing_stamp_at_the_threshold_fails_even_when_the_work_tree_is_below_it(project: Path) -> None:
    """Ported from test_staged_release_requires_stamp_even_when_worktree_is_below_threshold and
    test_at_or_after_threshold_refuses_missing_stamp."""
    set_stage(project, "ground")  # the work tree only; the index is at detail

    verdict = _verdict(project)

    assert (verdict.required, verdict.status.value, _codes(verdict)) == (True, "fail", [STAMP_MISSING])
    assert verdict.findings[0].path == STAMP_PATH


def test_a_stage_below_the_threshold_needs_no_stamp_even_when_the_work_tree_is_at_it(
    tmp_path: Path, template_design: Path
) -> None:
    """Ported from test_staged_pre_threshold_does_not_require_stamp_even_when_worktree_is_at_threshold."""
    root = _project_over(tmp_path, template_design, _threshold_at("release"))
    _set_threshold(root, "release")
    set_stage(root, "release")  # the work tree only

    assert _verdict(root).model_dump(mode="json") == {
        "mode": "staged",
        "required": False,
        "status": "not_required",
        "changed_inputs": [],
        "changed_inputs_omitted": 0,
        "findings": [],
    }


def test_a_missing_threshold_fails_with_threshold_missing(project: Path) -> None:
    """Ported from test_missing_recheck_threshold_is_refused. The baseline's threshold still makes a recheck
    required, so the missing stamp is reported too."""
    _set_threshold(project, None)

    verdict = _verdict(project)

    assert (verdict.required, _codes(verdict)) == (True, [THRESHOLD_MISSING, STAMP_MISSING])
    assert verdict.findings[0].path == documents.PRODUCT.path


def test_a_product_with_no_threshold_is_not_checked_against_its_contract_and_fails_on_the_threshold(
    project: Path,
) -> None:
    """The one case where verify skips the product contract check: with no known ``recheck_from`` the verdict is
    ``recheck.threshold_missing`` (a fail, so never a pass) and a field the record also lacks is not reported."""
    _set_threshold(project, None)
    text = _product(project).read_text()
    assert "id: example-product\n" in text
    _product(project).write_text(text.replace("id: example-product\n", ""))
    git(project, "add", documents.PRODUCT.path)

    verdict = _verdict(project)

    assert (verdict.required, verdict.status.value, _codes(verdict)) == (
        True,
        "fail",
        [THRESHOLD_MISSING, STAMP_MISSING],
    )


@pytest.mark.parametrize(
    "flow",
    [
        pytest.param("flow:\n  stage: nowhere\n", id="no threshold"),
        pytest.param("flow:\n  stage: nowhere\n  recheck_from: [ground]\n", id="a list threshold"),
        pytest.param("flow:\n  stage: [layout]\n  recheck_from: nowhere\n", id="an unknown threshold"),
    ],
)
def test_a_missing_threshold_wins_over_an_unknown_stage_in_each_mode(project: Path, flow: str) -> None:
    """Ruling 3 of #364: the threshold is checked before the stage, so a product with both faults gets
    ``recheck.threshold_missing``, and the verdict fails."""
    product = _product(project)
    product.write_text(re.sub(r"^flow:\n(?:  .*\n)*", flow, product.read_text(), flags=re.M))
    git(project, "add", documents.PRODUCT.path)

    staged = _verdict(project)
    _commit(project)
    committed = _verdict(project, COMMITTED)

    for verdict in (staged, committed):
        assert verdict.required is True
        assert _codes(verdict)[0] == THRESHOLD_MISSING
        assert verdict.status.value == "fail"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("flow: [\n", id="unparsable"),
        pytest.param("id: x\n", id="no flow"),
        pytest.param("flow:\n  stage: nowhere\n  recheck_from: ground\n", id="an unknown stage"),
        pytest.param("flow: layout\n", id="a flow that isn't a mapping"),
        pytest.param("- a\n", id="not a mapping"),
        pytest.param("", id="empty"),
    ],
)
def test_an_unreadable_product_gives_one_malformed_finding_in_each_mode(project: Path, text: str) -> None:
    """Ported from test_unparsable_staged_product_is_refused (SC-006)."""
    _product(project).write_text(text)
    git(project, "add", documents.PRODUCT.path)

    staged = _no_verdict(project, MALFORMED)
    _commit(project)
    committed = _no_verdict(project, MALFORMED, COMMITTED)

    assert staged.path == committed.path == documents.PRODUCT.path


@pytest.mark.parametrize(
    "line", ["id: example-product\n", "record_version: 3\n"], ids=["no id", "no version"]
)
def test_a_product_with_its_threshold_but_not_its_contract_is_malformed_below_the_threshold_too(
    tmp_path: Path, template_design: Path, line: str
) -> None:
    """The judged product record is checked whole against ``record/product``, so a required field it lacks gives
    no verdict even where no recheck is required; only a missing threshold is FR-063's failing verdict."""
    root = _project_over(tmp_path, template_design, _threshold_at("release"))
    _set_threshold(root, "release")
    assert _verdict(root).required is False
    text = _product(root).read_text()
    assert line in text
    _product(root).write_text(text.replace(line, ""))
    git(root, "add", documents.PRODUCT.path)

    staged = _no_verdict(root, MALFORMED)
    _commit(root)
    committed = _no_verdict(root, MALFORMED, COMMITTED)

    assert staged.path == committed.path == documents.PRODUCT.path


def test_a_product_of_an_unsupported_record_version_gives_one_malformed_finding_in_each_mode(
    project: Path,
) -> None:
    """Ported from test_a_record_without_the_current_version_is_neither_stamped_nor_committed_at_the_threshold:
    the judged product's record_version is checked as the record loader checks it."""
    _stamped(project)
    text = _product(project).read_text()
    _product(project).write_text(text.replace("record_version: 3\n", "record_version: 2\n"))
    git(project, "add", documents.PRODUCT.path)

    staged = _no_verdict(project, MALFORMED)
    _commit(project)
    committed = _no_verdict(project, MALFORMED, COMMITTED)

    assert staged.path == committed.path == documents.PRODUCT.path


def test_a_committed_verify_judges_heads_product_record_and_not_the_index(project: Path) -> None:
    """Ported from test_committed_verify_reads_the_profile_of_head_and_refuses_when_head_lacks_it: HEAD's product
    record doesn't parse while the index holds a valid one. Committed mode judges HEAD, so it gives one malformed
    error; staged mode judges the index and reads HEAD only as its baseline."""
    text = _product(project).read_text()
    _product(project).write_text("flow: [\n")
    git(project, "add", documents.PRODUCT.path)
    _commit(project)
    _product(project).write_text(text)
    git(project, "add", documents.PRODUCT.path)

    assert _no_verdict(project, MALFORMED, COMMITTED).path == documents.PRODUCT.path
    assert _no_verdict(project, BASELINE_UNREADABLE).path == documents.PRODUCT.path


def _with_pin(text: str, pin: str) -> str:
    """The product text with ``flow.definition``, the flow profile pin, set to ``pin``."""
    assert "  recheck_from: ground\n" in text
    return text.replace("  recheck_from: ground\n", f"  recheck_from: ground\n  definition: {pin}\n")


def test_verify_reads_the_flow_profile_pin_from_the_judged_tree_and_not_the_work_tree(project: Path) -> None:
    """Ported from test_verify_reads_the_profile_decision_from_the_index and
    test_verify_judges_the_profile_by_the_parts_of_the_index (FR-035): a pin in the work tree that differs from
    the judged tree's changes no verdict, and a pin in the judged tree that fails its contract gives no verdict."""
    product = _product(project)
    text = product.read_text()
    valid, invalid = "{id: hybrid, revision: 2}", "{id: Hybrid, revision: 0}"
    product.write_text(_with_pin(text, valid))
    git(project, "add", documents.PRODUCT.path)
    _stamped(project)
    product.write_text(_with_pin(text, invalid))  # the work tree only

    assert _codes(_verdict(project)) == []
    _commit(project)
    assert _codes(_verdict(project, COMMITTED)) == []

    git(project, "add", documents.PRODUCT.path)  # the judged tree takes the invalid pin
    product.write_text(_with_pin(text, valid))  # and the work tree the valid one

    assert _no_verdict(project, MALFORMED).path == documents.PRODUCT.path


def test_a_tree_with_no_product_record_gives_one_malformed_finding(project: Path) -> None:
    git(project, "rm", "-q", "-f", documents.PRODUCT.path)

    assert _no_verdict(project, MALFORMED).path == documents.PRODUCT.path


# --- the threshold (FR-036, FR-063; SEC-004) ------------------------------------------------------------------


def test_the_recheck_threshold_may_move_earlier_but_never_later(
    tmp_path: Path, template_design: Path
) -> None:
    """Ported from test_the_recheck_threshold_may_move_earlier_but_never_later."""
    root = _project_over(tmp_path, template_design, _threshold_at("layout"))
    _set_threshold(root, "release")

    later = _verdict(root)

    assert THRESHOLD_RAISED in _codes(later)
    _set_threshold(root, "intent")
    _stamped(root)

    earlier = _verdict(root)

    assert (earlier.required, earlier.status.value, _codes(earlier)) == (True, "pass", [])


def test_a_raise_that_would_exempt_the_staged_change_still_requires_the_stamp(
    tmp_path: Path, template_design: Path
) -> None:
    """FR-063: the earlier threshold decides whether a stamp is needed, so raising recheck_from past the stage
    can't skip it."""
    root = _project_over(tmp_path, template_design, _threshold_at("layout"))
    _set_threshold(root, "release")  # the stage, detail, is below release and at layout

    exempted = _verdict(root)

    assert (exempted.required, _codes(exempted)) == (True, [THRESHOLD_RAISED, STAMP_MISSING])
    assert exempted.findings[0].path == documents.PRODUCT.path
    _stamped(root)
    assert _codes(_verdict(root)) == [THRESHOLD_RAISED]


def test_a_raise_committed_since_the_parent_commit_fails_in_committed_mode(project: Path) -> None:
    _set_threshold(project, "release")
    _commit(project)  # HEAD raises ground to release; its first parent is the ground commit

    verdict = _verdict(project, COMMITTED)

    assert (verdict.required, _codes(verdict)) == (True, [THRESHOLD_RAISED, STAMP_MISSING])


def test_a_stamp_below_the_threshold_fails_in_staged_and_committed_mode(
    tmp_path: Path, template_design: Path
) -> None:
    """Ported from test_a_stamp_below_recheck_from_is_refused and
    test_a_fresh_committed_stamp_below_recheck_from_is_refused_in_committed_mode."""
    root = _project_over(tmp_path, template_design, _threshold_at("detail"))
    _set_threshold(root, "detail")
    _stamped(root)
    _rewrite_stamp(root, stage="parts")  # the stage before detail, but below the threshold detail
    message = "the stamp's stage parts is below flow.recheck_from detail"

    staged = _verdict(root)
    _commit(root)
    committed = _verdict(root, COMMITTED)

    for verdict in (staged, committed):
        assert _codes(verdict) == [STAMP_STAGE]
        assert verdict.findings[0].message == message


def test_a_first_commit_in_staged_mode_has_no_raise_check(tmp_path: Path, template_design: Path) -> None:
    """FR-073: an unborn HEAD has no baseline."""
    root = _first_commit_project(tmp_path, template_design)
    _set_threshold(root, "layout")
    _stamped(root)
    assert _verdict(root).model_dump(mode="json")["status"] == "pass"

    _set_threshold(root, "release")  # later than any baseline would be, and past the stage

    assert _verdict(root).model_dump(mode="json") == {
        "mode": "staged",
        "required": False,
        "status": "not_required",
        "changed_inputs": [],
        "changed_inputs_omitted": 0,
        "findings": [],
    }


def test_a_first_commit_with_no_threshold_fails_with_only_threshold_missing(
    tmp_path: Path, template_design: Path
) -> None:
    root = _first_commit_project(tmp_path, template_design)
    _set_threshold(root, None)

    verdict = _verdict(root)

    assert (verdict.required, _codes(verdict)) == (False, [THRESHOLD_MISSING])


def test_a_first_commit_in_committed_mode_judges_its_tree_with_no_raise_check(
    tmp_path: Path, template_design: Path
) -> None:
    """FR-077: a root commit has a judged tree and no parent."""
    root = _first_commit_project(tmp_path, template_design)
    _stamped(root)
    _commit(root, "the first commit")

    first = _verdict(root, COMMITTED)

    assert (first.required, first.status.value, _codes(first)) == (True, "pass", [])
    _edit(root, _INTERFACES)
    _commit(root, "an edit")
    assert _codes(_verdict(root, COMMITTED)) == [STAMP_STALE]


def test_a_root_commit_that_sets_a_late_threshold_is_not_a_raise(
    tmp_path: Path, template_design: Path
) -> None:
    root = _first_commit_project(tmp_path, template_design)
    _set_threshold(root, "release")
    _commit(root, "the first commit")

    verdict = _verdict(root, COMMITTED)

    assert (verdict.required, verdict.status.value, _codes(verdict)) == (False, "not_required", [])


def test_a_committed_verify_of_an_unborn_head_refuses_with_no_target_and_no_verdict(
    tmp_path: Path, template_design: Path
) -> None:
    """FR-077: it never counts as passing."""
    root = _first_commit_project(tmp_path, template_design)
    _stamped(root)

    _no_verdict(root, NO_TARGET, COMMITTED)

    assert _verdict(root).status.value == "pass"  # staged mode on the same repository still judges


@pytest.mark.parametrize(
    "baseline",
    [
        pytest.param(lambda text: "flow: [\n", id="an unparsable product"),
        pytest.param(lambda text: text.replace("  recheck_from: ground\n", ""), id="no recheck_from"),
        pytest.param(
            lambda text: text.replace("recheck_from: ground", "recheck_from: nowhere"), id="an unknown stage"
        ),
        pytest.param(lambda text: text.replace("id: example-product\n", ""), id="a product with no id"),
    ],
)
def test_a_baseline_that_doesnt_read_as_a_product_gives_one_baseline_unreadable_error_in_each_mode(
    tmp_path: Path, template_design: Path, baseline: Callable[[str], str]
) -> None:
    """FR-063, FR-064: one error with no verdict, never joined by the missing stamp a verdict would add."""
    root = _project_over(tmp_path, template_design, baseline)

    staged = _no_verdict(root, BASELINE_UNREADABLE)
    _commit(root)
    committed = _no_verdict(root, BASELINE_UNREADABLE, COMMITTED)

    assert staged.path == committed.path == documents.PRODUCT.path


def test_a_baseline_blob_that_cant_be_read_gives_one_baseline_unreadable_error(
    tmp_path: Path, template_design: Path
) -> None:
    root = _project_over(tmp_path, template_design)
    blob = git(root, "rev-parse", f"HEAD:{documents.PRODUCT.path}").strip()
    assert (
        blob != git(root, "rev-parse", f":{documents.PRODUCT.path}").strip()
    )  # HEAD's product is its own blob
    (root / ".git" / "objects" / blob[:2] / blob[2:]).unlink()

    _no_verdict(root, BASELINE_UNREADABLE)


def test_a_baseline_product_past_the_file_bound_gives_read_limit_and_no_verdict(
    tmp_path: Path, template_design: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    padding = "#" * 4096 + "\n"
    root = _project_over(tmp_path, template_design, lambda text: text + padding)
    largest = max(
        (root / path).stat().st_size for path in git(root, "ls-files", documents.DESIGN).splitlines()
    )
    head_size = int(git(root, "cat-file", "-s", f"HEAD:{documents.PRODUCT.path}"))
    assert largest < head_size
    monkeypatch.setattr(limits, "RECHECK_MAX_FILE_BYTES", largest)  # no judged file is over it

    assert "RECHECK_MAX_FILE_BYTES" in _no_verdict(root, READ_LIMIT).message


_YAML_LIMIT = 1_048_576  # record.yaml_max_bytes by default


def _past_the_yaml_limit(text: str) -> str:
    """`text` padded by a comment to one byte past `record.yaml_max_bytes`, under every recheck bound."""
    return text + "#" + "x" * (_YAML_LIMIT - len(text.encode()) - 1) + "\n"


def test_a_judged_product_past_the_record_yaml_limit_gives_read_limit_and_no_verdict(project: Path) -> None:
    """The product blob is bounded by `record.yaml_max_bytes`, as the record store's read is (bead bhn-kbhak)."""
    _stamped(project)
    product = _product(project)
    product.write_text(_past_the_yaml_limit(product.read_text()))
    git(project, "add", documents.PRODUCT.path)
    assert int(git(project, "cat-file", "-s", f":{documents.PRODUCT.path}")) == _YAML_LIMIT + 1

    assert "record.yaml_max_bytes" in _no_verdict(project, READ_LIMIT).message


def test_a_baseline_product_past_the_record_yaml_limit_gives_read_limit_and_no_verdict(
    tmp_path: Path, template_design: Path
) -> None:
    root = _project_over(tmp_path, template_design, _past_the_yaml_limit)
    assert int(git(root, "cat-file", "-s", f"HEAD:{documents.PRODUCT.path}")) == _YAML_LIMIT + 1

    assert "record.yaml_max_bytes" in _no_verdict(root, READ_LIMIT).message


def test_a_baseline_commit_with_no_product_record_has_no_baseline(
    tmp_path: Path, template_design: Path
) -> None:
    root = _project_over(tmp_path, template_design, None)
    _stamped(root)

    assert _codes(_verdict(root)) == []


def test_a_project_below_the_repository_root_finds_its_record_folder_and_refuses_a_raise(
    tmp_path: Path, template_design: Path
) -> None:
    """Ported from test_a_raised_threshold_of_a_project_below_the_repository_root_is_refused,
    test_a_project_below_the_repository_root_stamps_and_verifies_with_hw and its stale twin."""
    repository = tmp_path / "repository"
    assert init(repository)
    root = repository / "device"
    shutil.copytree(template_design, root / documents.DESIGN)
    write_v1_manifest(root)
    _write_staged(repository, "design/elsewhere.md", "another project\n")
    git(repository, "add", "-A")
    git(repository, "commit", "-q", "-m", "the record at ground")
    set_stage(root, "detail")
    save_decision(root, decision())
    git(root, "add", documents.DESIGN)
    _stamped(root)
    assert _codes(_verdict(root)) == []

    _edit(root, _INTERFACES)
    assert _verdict(root).changed_inputs == [_INTERFACES]
    _set_threshold(root, "release")

    assert _codes(_verdict(root)) == [THRESHOLD_RAISED, STAMP_STALE]


# --- the stamp's stage (FR-063) -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stamped", "message"),
    [
        pytest.param("detail", None, id="at flow.stage"),
        pytest.param("parts", None, id="one stage behind"),
        pytest.param(
            "layout",
            "the stamp's stage layout is neither flow.stage detail nor the stage before it",
            id="two behind",
        ),
        pytest.param(
            "bom",
            "the stamp's stage bom is neither flow.stage detail nor the stage before it",
            id="a stage ahead",
        ),
    ],
)
def test_a_stamp_one_stage_behind_flow_stage_passes_and_one_two_behind_gives_stamp_stage(
    project: Path, stamped: str, message: str | None
) -> None:
    """Ported from test_a_stamp_at_the_gate_just_passed_is_accepted_after_the_stage_advanced and
    test_a_stamp_two_stages_behind_flow_stage_is_refused."""
    _stamped(project)
    _rewrite_stamp(project, stage=stamped)

    verdict = _verdict(project)

    if message is None:
        assert (verdict.status.value, _codes(verdict)) == ("pass", [])
    else:
        assert (verdict.status.value, _codes(verdict)) == ("fail", [STAMP_STAGE])
        assert verdict.findings[0].message == message


# --- a stale stamp, and which files changed (FR-038, FR-048, FR-052) ------------------------------------------


def _edited(root: Path) -> str:
    _edit(root, _INTERFACES)
    return _INTERFACES


def _added(root: Path) -> str:
    _write_staged(root, f"{documents.DESIGN}/notes/new.md")
    return f"{documents.DESIGN}/notes/new.md"


def _deleted(root: Path) -> str:
    git(root, "rm", "-q", _INTERFACES)
    return _INTERFACES


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        pytest.param(_edited, "edited", id="an edited file"),
        pytest.param(_added, "added", id="an added file"),
        pytest.param(_deleted, "deleted", id="a deleted file"),
    ],
)
def test_an_added_an_edited_and_a_deleted_record_file_are_each_listed_by_path(
    project: Path, change: Callable[[Path], str], kind: str
) -> None:
    """Ported from test_editing_staged_file_makes_stamp_stale and test_a_staged_edit_of_a_record_input_makes_the_committed_stamp_stale."""
    _stamped(project)
    path = change(project)

    verdict = _verdict(project)

    assert verdict.model_dump(mode="json")["changed_inputs"] == [path]
    assert (verdict.required, verdict.status.value, verdict.changed_inputs_omitted) == (True, "fail", 0)
    [finding] = verdict.findings
    assert (finding.code, finding.path) == (STAMP_STALE, STAMP_PATH)
    assert finding.message == f"the recheck stamp predates 1 record file(s): {kind} {path}"


def test_changed_files_are_listed_in_path_order_with_how_each_changed(project: Path) -> None:
    _stamped(project)
    _edit(project, _ASSEMBLY)
    _write_staged(project, f"{documents.DESIGN}/a-new.md")
    git(project, "rm", "-q", _INTERFACES)

    verdict = _verdict(project)

    assert verdict.changed_inputs == [f"{documents.DESIGN}/a-new.md", _ASSEMBLY, _INTERFACES]
    assert verdict.findings[0].message == (
        f"the recheck stamp predates 3 record file(s): added {documents.DESIGN}/a-new.md, "
        f"edited {_ASSEMBLY}, deleted {_INTERFACES}"
    )


def test_a_list_over_the_bound_keeps_the_first_paths_in_sorted_order_and_counts_the_rest(
    project: Path,
) -> None:
    """FR-052, and the lead's ruling (4): the cut shortens the finding and the verdict still comes."""
    _stamped(project)
    for number in range(limits.RECHECK_MAX_CHANGED_INPUTS + 5):
        _write_staged(project, f"{documents.DESIGN}/notes/n{number:03}.md")

    verdict = _verdict(project)

    kept = [
        f"{documents.DESIGN}/notes/n{number:03}.md" for number in range(limits.RECHECK_MAX_CHANGED_INPUTS)
    ]
    assert limits.RECHECK_MAX_CHANGED_INPUTS == 100
    assert verdict.changed_inputs == kept
    assert verdict.changed_inputs_omitted == 5
    assert verdict.status.value == "fail"
    [finding] = verdict.findings
    assert finding.message.startswith(
        "the recheck stamp predates 105 record file(s): added design/notes/n000.md, "
    )
    assert finding.message.endswith("added design/notes/n099.md, and 5 more")


def test_the_list_is_cut_at_the_constant(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "RECHECK_MAX_CHANGED_INPUTS", 2)
    _stamped(project)
    for path in (_ASSEMBLY, _INTERFACES, f"{documents.DESIGN}/requirements.yaml"):
        _edit(project, path)

    verdict = _verdict(project)

    assert (verdict.changed_inputs, verdict.changed_inputs_omitted) == ([_ASSEMBLY, _INTERFACES], 1)


def test_an_unstaged_edit_never_changes_the_staged_verdict(project: Path) -> None:
    _stamped(project)
    (project / _INTERFACES).write_text("edited in the work tree only\n")
    (project / documents.DESIGN / "untracked-but-ignored.log").write_text("noise\n")
    (project / ".gitignore").write_text("*.log\n")

    assert _codes(_verdict(project)) == []


def test_verify_compares_blob_ids_and_never_the_sha256(project: Path) -> None:
    """FR-079: the sha256 is for evidence and display."""
    written = _stamped(project)
    manifest = {path: {"blob": entry.blob, "sha256": "0" * 64} for path, entry in written.manifest.items()}
    _rewrite_stamp(project, manifest=manifest)

    assert _codes(_verdict(project)) == []


def test_a_guideline_file_verify_could_not_parse_is_judged_by_its_blob(project: Path) -> None:
    """FR-062: verify has no incomplete status."""
    _stamped(project)
    _write_staged(project, f"{documents.GUIDELINES_DIR}/broken.yaml", "limits: [\n")

    verdict = _verdict(project)

    assert (verdict.status.value, _codes(verdict)) == ("fail", [STAMP_STALE])
    assert verdict.changed_inputs == [f"{documents.GUIDELINES_DIR}/broken.yaml"]


@pytest.mark.parametrize("object_format", [None, "sha256"])
def test_verify_works_in_a_sha1_and_a_sha256_repository(
    tmp_path: Path, template_design: Path, object_format: str | None
) -> None:
    """FR-079: the blob ids are the repository's own."""
    root = make_project(tmp_path, template_design, object_format)
    written = _stamped(root)
    width = 64 if object_format == "sha256" else 40
    assert {len(entry.blob) for entry in written.manifest.values()} == {width}
    assert _codes(_verdict(root)) == []

    _edit(root, _INTERFACES)

    verdict = _verdict(root)
    assert (verdict.changed_inputs, _codes(verdict)) == ([_INTERFACES], [STAMP_STALE])


# --- the tree each mode reads (FR-035, FR-060) ----------------------------------------------------------------


def test_the_staged_check_reads_the_index_and_the_committed_check_reads_head(project: Path) -> None:
    """Ported from test_verify_committed_checks_head_not_the_index and
    test_the_committed_check_takes_the_head_decision_not_the_index, and its staged twin."""
    _stamped(project)
    _commit(project)
    assert (_codes(_verdict(project)), _codes(_verdict(project, COMMITTED))) == ([], [])

    _edit(project, _DECISION)  # the decision, in the index only

    staged, committed = _verdict(project), _verdict(project, COMMITTED)
    assert (staged.changed_inputs, _codes(staged)) == ([_DECISION], [STAMP_STALE])
    assert _codes(committed) == []

    _commit(project, "the edited decision")
    (project / _DECISION).write_text((project / _DECISION).read_text().replace("# edited\n", ""))
    git(project, "add", _DECISION)  # the index is back to the stamped decision; HEAD keeps the edit

    staged, committed = _verdict(project), _verdict(project, COMMITTED)
    assert _codes(staged) == []
    assert (committed.changed_inputs, _codes(committed)) == ([_DECISION], [STAMP_STALE])


def test_a_stale_edit_that_was_committed_fails_the_committed_check(project: Path) -> None:
    """Ported from test_verify_committed_refuses_a_stale_edit_that_was_committed."""
    _stamped(project)
    _commit(project)
    _edit(project, _INTERFACES)
    _commit(project, "an edit after the stamp")

    assert _verdict(project, COMMITTED).changed_inputs == [_INTERFACES]


def test_a_decision_only_in_the_work_tree_never_counts(project: Path) -> None:
    """Ported from test_a_decision_only_in_the_work_tree_never_counts: the decision is a record file judged by its
    blob in the tree. A rewrite in the work tree changes neither mode's verdict, and a new decision file that
    isn't staged is a stray file in staged mode and nothing in committed mode."""
    _stamped(project)
    _commit(project)
    (project / _DECISION).write_text("a decision rewritten in the work tree\n")
    (project / f"{documents.DECISIONS_DIR}/DR-002-elsewhere.md").write_text("a decision not in the index\n")

    assert _codes(_verdict(project, COMMITTED)) == []
    assert _codes(_verdict(project)) == [STRAY_FILE]


def test_a_decision_out_of_the_judged_tree_is_a_deleted_input_though_the_work_tree_keeps_it(
    project: Path,
) -> None:
    """FR-035: a decision only in the work tree never counts. Taken out of the index, the decision the stamp binds
    is missing from the judged tree, so the blob comparison lists it as deleted; the work tree's copy is only a
    stray file in staged mode."""
    _stamped(project)
    git(project, "rm", "-q", "--cached", _DECISION)
    assert (project / _DECISION).is_file()

    staged = _verdict(project)
    _commit(project)
    committed = _verdict(project, COMMITTED)

    assert (staged.changed_inputs, _codes(staged)) == ([_DECISION], [STRAY_FILE, STAMP_STALE])
    assert (committed.changed_inputs, _codes(committed)) == ([_DECISION], [STAMP_STALE])
    assert (
        committed.findings[0].message == f"the recheck stamp predates 1 record file(s): deleted {_DECISION}"
    )


@pytest.mark.parametrize(
    "content",
    ["not a record\n", "---\nid: DR-001\n---\nno decision fields\n", "\xff"],
    ids=["no front matter", "an invalid front matter", "not utf-8"],
)
def test_a_malformed_decision_in_the_judged_tree_gives_one_malformed_finding_in_each_mode(
    project: Path, content: str
) -> None:
    """Ported from test_a_malformed_decision_record_is_a_refusal (FR-035, FR-037): verify reads the decision
    from the tree it judges and checks it against its contract."""
    _stamped(project)
    (project / _DECISION).write_bytes(content.encode("latin-1"))
    git(project, "add", _DECISION)

    staged = _no_verdict(project, MALFORMED)
    _commit(project)
    committed = _no_verdict(project, MALFORMED, COMMITTED)

    assert staged.path == committed.path == _DECISION


def test_a_staged_change_outside_the_record_leaves_the_verdict_alone(project: Path) -> None:
    """Ported from test_verify_passes_a_commit_that_stages_no_hw_change_and_checks_one_that_does."""
    _stamped(project)
    _write_staged(project, "notes.md")
    assert _codes(_verdict(project)) == []

    _edit(project, _INTERFACES)

    assert _codes(_verdict(project)) == [STAMP_STALE]


# --- a stray file (FR-034, FR-060; SEC-006) -------------------------------------------------------------------


def test_a_new_untracked_record_file_fails_staged_mode_and_leaves_committed_mode_alone(project: Path) -> None:
    """Ported from test_untracked_stray_is_refused_even_below_recheck_threshold's staged half."""
    _stamped(project)
    _commit(project)
    committed_before = _verdict(project, COMMITTED).model_dump(mode="json")
    stray = project / documents.DESIGN / "parts" / "scratch.step"
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text("generated\n")

    staged = _verdict(project)

    assert (staged.status.value, _codes(staged)) == ("fail", [STRAY_FILE])
    assert staged.findings[0].message == (
        "1 untracked file(s) under design/, first design/parts/scratch.step; add or ignore them"
    )
    assert _verdict(project, COMMITTED).model_dump(mode="json") == committed_before


def test_a_stray_file_fails_even_below_the_threshold(tmp_path: Path, template_design: Path) -> None:
    root = _project_over(tmp_path, template_design, _threshold_at("release"))
    _set_threshold(root, "release")
    (root / documents.DESIGN / "scratch.step").write_text("generated\n")

    verdict = _verdict(root)

    assert (verdict.required, verdict.status.value, _codes(verdict)) == (False, "fail", [STRAY_FILE])


# --- a stamp that can't be read (FR-037, FR-064; SC-006) ------------------------------------------------------


def _with(field: str, value: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    return lambda wire: {**wire, field: value}


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(_with("passed", True), id="a field the stamp doesn't have"),
        pytest.param(_with("gate", "Not A Gate!"), id="a malformed gate"),
        pytest.param(_with("stage", "nowhere"), id="an unknown stage"),
        pytest.param(_with("decision", 3), id="a decision that isn't an id"),
        pytest.param(_with("transition", {"from": "layout"}), id="a transition with no end"),
        pytest.param(
            lambda wire: {name: value for name, value in wire.items() if name != "transition"},
            id="no transition",
        ),
        pytest.param(
            _with("manifest", {"../x": {"blob": "a" * 40, "sha256": "b" * 64}}), id="a manifest path outside"
        ),
        pytest.param(
            _with("manifest", {"design/a.yaml": {"blob": "zz", "sha256": "b" * 64}}),
            id="a blob that isn't an id",
        ),
        pytest.param(
            lambda wire: {name: value for name, value in wire.items() if name != "manifest"}, id="no manifest"
        ),
    ],
)
def test_a_malformed_stamp_gives_exactly_one_named_finding_in_each_mode(
    project: Path, damage: Callable[[dict[str, Any]], dict[str, Any]]
) -> None:
    """Ported from test_a_malformed_gate_value_is_a_refusal_naming_the_record and
    test_a_stamp_whose_evidence_blocks_is_refused_at_commit_even_if_edited_to_passed (IR-087, SC-006)."""
    _stamped(project)
    (project / STAMP_PATH).write_text(json.dumps(damage(_stamp_json(project))))
    _commit(project)

    for mode in (STAGED, COMMITTED):
        finding = _no_verdict(project, MALFORMED, mode)
        assert (finding.path, finding.message) == (STAMP_PATH, "the recheck stamp is not a valid stamp")


@pytest.mark.parametrize("content", [b"", b"{", b"[]", b"null", b"\xff\xfe"])
def test_a_stamp_file_that_isnt_json_gives_one_malformed_finding(project: Path, content: bytes) -> None:
    (project / STAMP_PATH).parent.mkdir(parents=True, exist_ok=True)
    (project / STAMP_PATH).write_bytes(content)

    assert _no_verdict(project, MALFORMED).path == STAMP_PATH


def test_a_stamp_that_is_a_folder_gives_one_malformed_finding(project: Path) -> None:
    (project / STAMP_PATH).mkdir(parents=True)

    assert _no_verdict(project, MALFORMED).message == "the recheck stamp can't be read"


def test_a_stamp_past_the_file_bound_gives_read_limit_and_no_verdict(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    largest = max(
        (project / path).stat().st_size for path in git(project, "ls-files", documents.DESIGN).splitlines()
    )
    (project / STAMP_PATH).parent.mkdir(parents=True, exist_ok=True)
    (project / STAMP_PATH).write_bytes(b" " * (largest + 100))
    monkeypatch.setattr(limits, "RECHECK_MAX_FILE_BYTES", largest + 50)  # no record file is over it

    assert "RECHECK_MAX_FILE_BYTES" in _no_verdict(project, READ_LIMIT).message


def _stage_sealed_file_past_the_file_bound(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An old artifact under hw/ past ``RECHECK_MAX_FILE_BYTES``, staged, with no record file over it."""
    largest = max(
        (root / path).stat().st_size for path in git(root, "ls-files", documents.DESIGN).splitlines()
    )
    _write_staged(root, "hw/history/old-scan.bin", " " * (largest + 100))
    monkeypatch.setattr(limits, "RECHECK_MAX_FILE_BYTES", largest + 50)


def test_a_sealed_file_past_the_file_bound_leaves_a_not_required_verdict_in_each_mode(
    tmp_path: Path, template_design: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify lists hw/ only once it re-forms an assessment, so a sealed file it would never read stops nothing."""
    root = _project_over(tmp_path, template_design, _threshold_at("release"))
    _set_threshold(root, "release")
    _stage_sealed_file_past_the_file_bound(root, monkeypatch)

    staged = _verdict(root)
    _commit(root)
    committed = _verdict(root, COMMITTED)

    assert (staged.status.value, committed.status.value) == ("not_required", "not_required")


def test_a_sealed_file_past_the_file_bound_doesnt_hide_a_stale_stamp_in_each_mode(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stamped(project)
    _edit(project, _INTERFACES)
    _stage_sealed_file_past_the_file_bound(project, monkeypatch)

    staged = _verdict(project)
    _commit(project)
    committed = _verdict(project, COMMITTED)

    assert (_codes(staged), _codes(committed)) == (["recheck.stamp_stale"], ["recheck.stamp_stale"])


@pytest.mark.parametrize("content", [b"{", b'{"stage": "detail"}'], ids=["unparsable", "invalid"])
def test_a_malformed_stamp_gives_one_malformed_finding_below_the_threshold_in_each_mode(
    tmp_path: Path, template_design: Path, content: bytes
) -> None:
    """FR-037: a stamp that is present is validated on both sides of the threshold, so one that doesn't parse or
    isn't a stamp gives no verdict even when no recheck is required."""
    root = _project_over(tmp_path, template_design, _threshold_at("release"))
    _set_threshold(root, "release")
    assert _verdict(root).required is False
    (root / STAMP_PATH).parent.mkdir(parents=True, exist_ok=True)
    (root / STAMP_PATH).write_bytes(content)

    staged = _no_verdict(root, MALFORMED)
    _commit(root)
    committed = _no_verdict(root, MALFORMED, COMMITTED)

    assert staged.path == committed.path == STAMP_PATH


def test_below_the_threshold_no_stamp_code_is_emitted_for_a_missing_stale_or_out_of_stage_stamp(
    tmp_path: Path, template_design: Path
) -> None:
    """The lead's ruling (1)."""
    root = _project_over(tmp_path, template_design, _threshold_at("release"))
    _set_threshold(root, "release")
    assert _codes(_verdict(root)) == []  # no stamp
    _stamped(root)
    _rewrite_stamp(root, stage="ground")
    assert _codes(_verdict(root)) == []  # out of stage
    _edit(root, _INTERFACES)
    assert _codes(_verdict(root)) == []  # stale


# --- a result with no verdict (FR-061, FR-064, FR-073) --------------------------------------------------------


def test_a_tree_past_the_manifest_bound_gives_read_limit_and_no_verdict(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stamped(project)
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", 2)

    assert "RECHECK_MAX_MANIFEST_ENTRIES" in _no_verdict(project, READ_LIMIT).message
    _commit(project)
    assert "RECHECK_MAX_MANIFEST_ENTRIES" in _no_verdict(project, READ_LIMIT, COMMITTED).message


def test_a_record_file_past_the_file_bound_gives_read_limit_and_no_verdict(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stamped(project)
    largest = max(
        (project / path).stat().st_size for path in git(project, "ls-files", documents.DESIGN).splitlines()
    )
    monkeypatch.setattr(limits, "RECHECK_MAX_FILE_BYTES", largest - 1)

    assert "RECHECK_MAX_FILE_BYTES" in _no_verdict(project, READ_LIMIT).message


def test_a_branch_switch_during_capture_gives_snapshot_moved_and_no_verdict(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stamped(project)
    git(project, "stash", "-q")
    git(project, "checkout", "-q", "-b", "other")
    git(project, "commit", "-q", "--allow-empty", "-m", "other")
    git(project, "checkout", "-q", "main")
    git(project, "stash", "pop", "-q", "--index")

    def switching(
        command: Sequence[str], probe_limits: ProbeLimits, environment: dict[str, str]
    ) -> ProbeResult:
        result = real_run_probe(command, probe_limits, environment)
        if "write-tree" in command:
            git(project, "symbolic-ref", "HEAD", "refs/heads/other")
        return result

    monkeypatch.setattr(recheck_git, "run_probe", switching)

    _no_verdict(project, SNAPSHOT_MOVED)


def test_a_broken_ref_gives_snapshot_unavailable_and_no_verdict(project: Path) -> None:
    (project / ".git/refs/heads/main").write_text("1" * 40 + "\n")

    _no_verdict(project, SNAPSHOT_UNAVAILABLE)
    _no_verdict(project, SNAPSHOT_UNAVAILABLE, COMMITTED)


def test_git_that_isnt_installed_gives_git_unavailable_and_no_verdict(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(project / "no-git-here"))

    _no_verdict(project, GIT_UNAVAILABLE)


def test_a_folder_that_is_no_repository_gives_snapshot_unavailable(tmp_path: Path) -> None:
    (tmp_path / "plain").mkdir()

    _no_verdict(tmp_path / "plain", SNAPSHOT_UNAVAILABLE)


def test_verify_changes_nothing(project: Path) -> None:
    """The descriptor says access read: neither the index, HEAD, the stamp nor the work tree change."""
    _stamped(project)
    _edit(project, _INTERFACES)
    before = (
        git(project, "status", "--porcelain=v1"),
        git(project, "rev-parse", "HEAD"),
        (project / STAMP_PATH).read_bytes(),
    )

    _verdict(project)
    _verdict(project, COMMITTED)

    after = (
        git(project, "status", "--porcelain=v1"),
        git(project, "rev-parse", "HEAD"),
        (project / STAMP_PATH).read_bytes(),
    )
    assert after == before


# --- the tool (FR-064; the lead's ruling (3)) -----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _the_tool_re_forms_with_the_fixture_assessor(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tool's body re-forms the assessment with the default assessor; these projects are stamped by
    ``APPROVING``, so the tool's verify re-forms with it too."""
    monkeypatch.setattr(
        recheck_verify_tool, "verify", functools.partial(verify, assessor=APPROVING, today=DAY)
    )


@dataclass(frozen=True)
class _RunInputs:
    """A run's inputs as the shipped wiring sees them, with no configuration file."""

    project_root: Path | None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


def _call(
    root: Path | None, arguments: dict[str, Any] | None = None, *, yaml_max_bytes: int | None = None
) -> Envelope:
    """``recheck.verify`` through the shipped registry, wiring and chain, with the run's resolved
    ``record.yaml_max_bytes`` when given."""
    _registry, chain = build_chain(
        _RunInputs(root, yaml_max_bytes=yaml_max_bytes),
        defined_flags=defined_flags(FLAGS_FILE),
        enabled_flags=(),
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    return chain.call(TOOL, json.dumps(arguments or {}).encode(), context)


def test_a_passing_verdict_is_ok_with_the_pass_verdict_and_its_payload(project: Path) -> None:
    _stamped(project)

    shown = _call(project)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert shown.model_dump(mode="json")["payload"] == _verdict(project).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert shown.findings == [] and shown.next_actions == []


def test_a_not_required_verdict_is_ok_with_the_pass_verdict(tmp_path: Path, template_design: Path) -> None:
    root = _project_over(tmp_path, template_design, _threshold_at("release"))
    _set_threshold(root, "release")

    shown = _call(root)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert shown.model_dump(mode="json")["payload"]["status"] == "not_required"


def test_a_failing_verdict_is_ok_with_the_fail_verdict_and_its_finding(project: Path) -> None:
    """FR-064: a failing verdict is status ok, not an error."""
    _stamped(project)
    _edit(project, _INTERFACES)

    shown = _call(project)

    assert (shown.status, shown.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    payload = shown.model_dump(mode="json")["payload"]
    assert (payload["status"], payload["changed_inputs"]) == ("fail", [_INTERFACES])
    assert [finding.code for finding in shown.findings] == [STAMP_STALE]


def test_the_committed_argument_judges_head(project: Path) -> None:
    _stamped(project)
    _commit(project)
    _edit(project, _INTERFACES)

    staged, committed = _call(project), _call(project, {"committed": True})

    assert (staged.verdict, committed.verdict) == (Verdict.fail, Verdict.pass_)
    assert committed.model_dump(mode="json")["payload"]["mode"] == "committed"


def test_a_malformed_stamp_is_an_error_with_one_finding_and_no_payload(project: Path) -> None:
    (project / STAMP_PATH).parent.mkdir(parents=True, exist_ok=True)
    (project / STAMP_PATH).write_text("{")

    shown = _call(project)

    assert shown.status is EnvelopeStatus.error
    assert [finding.code for finding in shown.findings] == [MALFORMED]
    assert shown.payload is None and shown.verdict is None and shown.next_actions == []


def test_a_read_limit_is_an_error_with_no_verdict(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", 2)

    shown = _call(project)

    assert shown.status is EnvelopeStatus.error
    assert [finding.code for finding in shown.findings] == [READ_LIMIT]
    assert shown.payload is None and shown.verdict is None


def test_the_tool_reads_the_product_under_a_raised_record_yaml_limit(project: Path) -> None:
    """The run's resolved ``record.yaml_max_bytes`` is in force around the body, not the default (bhn-kbhak)."""
    _stamped(project)
    product = _product(project)
    product.write_text(_past_the_yaml_limit(product.read_text()))
    git(project, "add", documents.PRODUCT.path)

    by_default, raised = _call(project), _call(project, yaml_max_bytes=2 * _YAML_LIMIT)

    assert [finding.code for finding in by_default.findings] == [READ_LIMIT]
    assert (raised.status, raised.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert [finding.code for finding in raised.findings] == [STAMP_STALE]


def test_the_tool_refuses_the_product_under_a_lowered_record_yaml_limit(project: Path) -> None:
    _stamped(project)
    size = len(_product(project).read_bytes())

    by_default, lowered = _call(project), _call(project, yaml_max_bytes=size - 1)

    assert (by_default.status, by_default.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert lowered.status is EnvelopeStatus.error and lowered.verdict is None
    [finding] = lowered.findings
    assert finding.code == READ_LIMIT and "record.yaml_max_bytes" in finding.message


def test_a_committed_verify_of_an_unborn_head_is_refused_and_points_at_the_staged_check(
    tmp_path: Path, template_design: Path
) -> None:
    root = _first_commit_project(tmp_path, template_design)

    shown = _call(root, {"committed": True})

    assert shown.status is EnvelopeStatus.refused
    assert [finding.code for finding in shown.findings] == [NO_TARGET]
    [again] = shown.next_actions
    assert (again.tool, again.arguments, again.needs_user) == (TOOL, {}, False)
    assert shown.payload is None and shown.verdict is None


def test_a_moved_head_is_refused_and_the_next_action_repeats_the_call(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(project, "stash", "-q")
    git(project, "checkout", "-q", "-b", "other")
    git(project, "commit", "-q", "--allow-empty", "-m", "other")
    git(project, "checkout", "-q", "main")
    git(project, "stash", "pop", "-q", "--index")

    def switching(
        command: Sequence[str], probe_limits: ProbeLimits, environment: dict[str, str]
    ) -> ProbeResult:
        result = real_run_probe(command, probe_limits, environment)
        if "write-tree" in command:
            git(project, "symbolic-ref", "HEAD", "refs/heads/other")
        return result

    monkeypatch.setattr(recheck_git, "run_probe", switching)

    shown = _call(project)

    assert shown.status is EnvelopeStatus.refused
    assert [finding.code for finding in shown.findings] == [SNAPSHOT_MOVED]
    [again] = shown.next_actions
    assert (again.tool, again.arguments) == (TOOL, {"committed": False})
    assert shown.payload is None and shown.verdict is None


def test_a_call_with_no_project_is_an_error(project: Path) -> None:
    shown = _call(None)

    assert shown.status is EnvelopeStatus.error
    assert [finding.code for finding in shown.findings] == [NO_PROJECT]
