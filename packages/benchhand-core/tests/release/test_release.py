# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``release.prepare`` and ``release.approve`` on a saved, built and attached lamp (design-v8.7 §5 Release, steps 1
and 2; §10; O3, O11, O19, C-09, C-10; bead bhn-hdcaj.5, M4.5).

Each case saves a copy of ``tests/fixtures/lamp-fdm`` (or ``lamp-fdm-steps``), builds it with the real
``build_version`` on the in-process kernel of ``kernel/test_attach.py`` and attaches it with the real ``attach``, then
runs the real :func:`~benchhand_core.release.view.prepare` and :func:`~benchhand_core.release.approve.approve` and
reads the refs and commits back from git. On main, ``benchhand_core.release`` doesn't exist."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.flow.guide_schema import Result
from benchhand_contracts.models.process.check_result_schema import CheckResultStatus
from benchhand_contracts.models.release.approve_schema import ReleaseApproveArguments
from benchhand_contracts.models.release.view_schema import ReleaseWaiver
from benchhand_contracts.models.store.approval_schema import ReleaseApproval
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from benchhand_core.flow.advisory import FlowFacts, conditions, read_facts
from benchhand_core.kernel.attach import build_ref
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.release.approve import Approval, Approved, approve
from benchhand_core.release.pending import pending_ref
from benchhand_core.release.view import Prepared, prepare
from git_support import CHECKOUT
from kernel.test_attach import _attached, _build
from kernel.test_build_lock import Launching
from kernel.test_build_pair_reuse import Launching as Digests
from project.save_support import World, saved, saving_failed_checks, world
from pydantic import ValidationError

_STEPS = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-steps"
_VOLUMES = {"LMP-0001": 246457.0, "LMP-0004": 48819.0}
"""The volume in mm³ the stand-in kernel's record gives each lamp part with a ``mass_target_g``: at PETG's 1.27 g/cm³
313 g and 62 g, their targets, so no ``mass_target`` fails and the gate view lists only what the lamp's own record leaves
unsettled."""


def _volume(pn: str, record: dict[str, Any]) -> None:
    if pn in _VOLUMES:
        record["metrics"]["volume_mm3"] = _VOLUMES[pn]


def _built(
    tmp_path: Path, edit: Callable[[Path], None] | None = None, source: Path | None = None
) -> tuple[World, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    project = world(tmp_path, lamp=source is None, source=source)
    if edit is not None:
        edit(project.folder)
    version = saved(project.save("the lamp")).version
    _attached(project, _build(project, version, Launching(tamper=_volume)))
    return project, version


def _prepared(project: World, version: str) -> Prepared:
    found = prepare(project.open(), version)
    assert isinstance(found, Prepared), found
    return found


def _waivers(prepared: Prepared) -> list[ReleaseWaiver]:
    return [
        ReleaseWaiver(
            check=pair.check, subject=pair.subject, reason=f"accepted for the bench prototype: {pair.check}"
        )
        for pair in prepared.view.waivable
    ]


def _approval(prepared: Prepared, **changed: object) -> Approval:
    fields: dict[str, object] = {
        "version": prepared.view.version,
        "view_sha256": prepared.view_sha256,
        "by": "Sjors",
        "channel": "chat",
        "quote": "Release it with those waivers",
        "waivers": _waivers(prepared),
        **changed,
    }
    return Approval(**fields)  # type: ignore[arg-type]


def _refs(project: World) -> dict[str, str]:
    repo = pygit2.Repository(str(project.root))
    return {name: str(repo.references[name].target) for name in repo.references if "release-pending" in name}


def _data(tree: pygit2.Tree, path: str) -> bytes:
    blob = tree[path]
    assert isinstance(blob, pygit2.Blob)
    return blob.data


def _code(found: object) -> str:
    assert isinstance(found, Finding), found
    return found.code


@pytest.fixture
def lamp(tmp_path: Path) -> tuple[World, str]:
    return _built(tmp_path)


def test_the_lamp_s_gate_view_lists_each_pair_that_needs_a_waiver_and_its_digest_is_stable(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    first, again = _prepared(project, version), _prepared(project, version)

    assert first.view_sha256 == again.view_sha256
    view = first.view
    assert view.failed == []
    waivable = {(pair.check, pair.subject): pair for pair in view.waivable}
    sourcing = waivable[("references", "project")]
    assert sourcing.reasons == ["part.sourcing_unresolved"] and "LMP-0010" in sourcing.message
    assert waivable[("fdm.min_feature", "LMP-0001")].reasons == ["wall.sampled"]
    assert waivable[("requirements_met", "REQ-004")].reasons == ["requirement.not_measured"]
    # The FDM base and head print below 100 % infill, so their nominal solid mass only bounds the print from above.
    for pn in ("LMP-0001", "LMP-0004"):
        pair = waivable[("mass_target", pn)]
        assert (pair.status, pair.reasons) == (CheckResultStatus.unknown, ["mass.upper_bound"])
    assert ("drift_accepted", "project") in waivable
    paths = {entry.path for entry in view.payload}
    assert {
        "index.html",
        "report.pdf",
        "bom.csv",
        "viewer.html",
        "step/product.step",
        "env/lock.txt",
    } <= paths
    assert "manifest.json" not in paths and "report/report.json" not in paths
    assert "source/requirements.toml" in paths
    assert [(each.interface, each.existing, each.part) for each in view.mates_with] == [
        ("IF-006", "LMP-0003", "LMP-0004")
    ]


def test_an_approval_without_the_user_s_name_or_words_is_refused_and_writes_nothing(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    prepared = _prepared(project, version)

    assert _code(approve(project.open(), _approval(prepared, by="  "))) == "release.approval_missing"
    assert _code(approve(project.open(), _approval(prepared, quote=""))) == "release.approval_missing"
    assert _code(approve(project.open(), _approval(prepared, channel="auto"))) == "release.approval_missing"
    with pytest.raises(ValidationError):
        ReleaseApproveArguments.model_validate({"version": version, "view_sha256": prepared.view_sha256})
    assert _refs(project) == {}


def test_a_stale_digest_is_refused_and_writes_nothing(lamp: tuple[World, str]) -> None:
    project, version = lamp
    prepared = _prepared(project, version)

    found = approve(project.open(), _approval(prepared, view_sha256="0" * 64))

    assert _code(found) == "release.stale"
    assert isinstance(found, Finding) and prepared.view_sha256 in found.message
    assert _refs(project) == {}


def _no_features_present(folder: Path) -> None:
    flow = folder / "flow.toml"
    text = flow.read_text()
    assert '  "features_present",\n' in text
    flow.write_text(text.replace('  "features_present",\n', "", 1))


def test_a_build_list_that_leaves_features_present_out_needs_its_waiver_to_release(tmp_path: Path) -> None:
    """Review r1 of PR #1440: the lamp's interface ends name features, so leaving ``features_present`` out of
    ``[build].checks`` records it ``unknown`` with ``check.excluded``, and the release needs a waiver for it."""
    project, version = _built(tmp_path, _no_features_present)
    prepared = _prepared(project, version)
    waivable = {(pair.check, pair.subject): pair for pair in prepared.view.waivable}

    assert waivable[("features_present", "project")].reasons == ["check.excluded"]
    left_out = [each for each in _waivers(prepared) if each.check != "features_present"]
    found = approve(project.open(), _approval(prepared, waivers=left_out))
    assert _code(found) == "release.blocked"
    assert isinstance(found, Finding) and "(features_present, project)" in found.message


def test_a_waivable_pair_no_waiver_names_blocks_the_release(lamp: tuple[World, str]) -> None:
    project, version = lamp
    prepared = _prepared(project, version)
    left_out = [each for each in _waivers(prepared) if each.subject != "REQ-004"]

    found = approve(project.open(), _approval(prepared, waivers=left_out))

    assert _code(found) == "release.blocked"
    assert isinstance(found, Finding) and "(requirements_met, REQ-004)" in found.message
    assert _refs(project) == {}


def test_an_approval_stores_its_record_and_manifest_bytes_and_an_open_reports_the_release_interrupted(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    prepared = _prepared(project, version)

    approved = approve(project.open(), _approval(prepared))

    assert isinstance(approved, Approved), approved
    opened = project.open()
    assert _refs(project) == {pending_ref(opened.project_id, version): str(approved.commit)}
    repo = pygit2.Repository(str(project.root))
    commit = repo[approved.commit].peel(pygit2.Commit)
    assert commit.parent_ids == [repo.references[build_ref(opened.project_id, prepared.pinned.commit)].target]
    stored_bytes = _data(commit.tree, "manifest.json")
    stored = ReleaseApproval.model_validate_json(_data(commit.tree, "approval.json"))
    manifest = ReleaseManifest.model_validate_json(stored_bytes)
    assert stored.view_sha256 == prepared.view_sha256 and stored.payload == prepared.view.payload
    expected = {(pair.check, pair.subject) for pair in prepared.view.waivable}
    assert {(each.check, each.subject) for each in manifest.waivers} == expected
    assert all(each.reason.startswith("accepted for the bench prototype") for each in manifest.waivers)
    req_004 = next(each for each in manifest.release_checks if each.subject == "REQ-004")
    assert (
        req_004.status.value,
        req_004.reading.value,
        req_004.credit.value if req_004.credit else None,
    ) == (
        "unknown",
        "waived",
        "none",
    )
    interrupted = [each for each in opened.findings if each.code == "release.interrupted"]
    assert len(interrupted) == 1 and f"release.compose({version})" in interrupted[0].message
    reopened = pygit2.Repository(str(project.root))
    pending = reopened[reopened.references[pending_ref(opened.project_id, version)].target].peel(
        pygit2.Commit
    )
    assert _data(pending.tree, "manifest.json") == stored_bytes
    assert json.loads(stored_bytes)["format"] == "benchhand.release/1"


def test_a_newer_approval_moves_the_pending_release_by_matching_update(lamp: tuple[World, str]) -> None:
    project, version = lamp
    prepared = _prepared(project, version)
    first = approve(project.open(), _approval(prepared))
    second = approve(project.open(), _approval(prepared, quote="Yes, release it"))

    assert isinstance(first, Approved) and isinstance(second, Approved)
    assert first.commit != second.commit
    assert _refs(project) == {second.ref: str(second.commit)}


def _mismatched_requirement(folder: Path) -> None:
    with (folder / "requirements.toml").open("a") as file:
        file.write(
            '\n[REQ-101]\ntext = "The head weighs at most 50 g"\npriority = "must"\nquantity = "mass"\n'
            'limit = { max = 50, unit = "g" }\nverified_by = [{ check = "readback", subject = "LMP-0004" }]\n'
        )


def test_a_waiver_that_names_a_failing_pair_is_refused_with_waiver_on_fail(tmp_path: Path) -> None:
    """A version an older benchhand saved over its failed ``references`` check still blocks its release, and a
    waiver of the failed pair is refused."""
    with saving_failed_checks():
        project, version = _built(tmp_path, _mismatched_requirement)
    prepared = _prepared(project, version)

    assert ("references", "project") in {(pair.check, pair.subject) for pair in prepared.view.failed}
    waiver = ReleaseWaiver(check="references", subject="project", reason="the link is fine")
    found = approve(project.open(), _approval(prepared, waivers=[*_waivers(prepared), waiver]))

    assert _code(found) == "waiver.on_fail"
    assert _code(approve(project.open(), _approval(prepared))) == "release.blocked"
    assert _refs(project) == {}


def test_a_waiver_for_a_pair_the_view_doesn_t_list_is_refused_with_waiver_not_needed(
    lamp: tuple[World, str],
) -> None:
    """A physical test has no check, so a waiver naming the pair it would have covered names nothing the view lists
    as waivable and approves nothing."""
    project, version = lamp
    prepared = _prepared(project, version)
    invented = ReleaseWaiver(check="insert.pull_out", subject="LMP-0004", reason="pulled 200 N on the bench")

    found = approve(project.open(), _approval(prepared, waivers=[*_waivers(prepared), invented]))

    assert _code(found) == "waiver.not_needed"
    assert _refs(project) == {}


_OWN_FLOW = """
[[stages]]
id = "concept"
title = "Concept"
phase = "design"
guides = {}
outputs = []

[[stages]]
id = "layout"
title = "Layout"
phase = "design"
guides = {}
outputs = []

[[transitions]]
from = "concept"
to = "layout"

[[transitions.when]]
cel = 'version.save_checks.size() > 0 && version.save_checks.all(c, c.status == "pass")'
message = "a save check isn't pass"
next = "version.save"
"""


def _own_flow(folder: Path) -> None:
    flow = folder / "flow.toml"
    flow.write_text(flow.read_text() + _OWN_FLOW)


def _at_concept(folder: Path) -> None:
    _own_flow(folder)
    settings = folder / "benchhand.toml"
    settings.write_text(settings.read_text() + '\n[flow]\nstage = "concept"\n')


def test_at_the_concept_stage_with_unmet_conditions_prepare_and_approve_run_and_no_release_result_changes(
    tmp_path: Path,
) -> None:
    first, first_version = _built(tmp_path / "first", _own_flow)
    staged, staged_version = _built(tmp_path / "staged", _at_concept)
    opened = staged.open()
    facts = read_facts(staged.folder, opened.project_id, opened.project_path, opened.stage)
    assert isinstance(facts, FlowFacts), facts

    assert opened.stage == "concept"
    assert any(each.result is not Result.pass_ for each in conditions(facts))
    before, after = _prepared(first, first_version), _prepared(staged, staged_version)
    dumped = [(each.check, each.subject, each.status, each.reason) for each in before.view.checks]
    assert [(each.check, each.subject, each.status, each.reason) for each in after.view.checks] == dumped
    assert isinstance(approve(opened, _approval(after)), Approved)


def _rebind_a_part_key(project: World, version: str) -> None:
    """Replace the attached build with one whose receipt's first keyed part row names another key."""
    opened = project.open()
    repo = pygit2.Repository(str(project.root))
    prepared = _prepared(project, version)
    name = build_ref(opened.project_id, prepared.pinned.commit)
    build = repo[repo.references[name].target].peel(pygit2.Commit)
    receipt = json.loads(_data(build.tree, "receipt.json"))
    row = next(each for each in receipt["parts"] if "key" in each)
    row["key"] = "f" * 64
    builder = repo.TreeBuilder(build.tree)
    builder.insert("receipt.json", repo.create_blob(json.dumps(receipt).encode()), pygit2.enums.FileMode.BLOB)
    tree = builder.write()
    commit = repo.create_commit(None, build.author, build.committer, build.message, tree, build.parent_ids)
    repo.references[name].set_target(commit)


def test_a_receipt_part_key_the_version_s_source_doesn_t_recompute_fails_outputs_present(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    _rebind_a_part_key(project, version)

    prepared = _prepared(project, version)
    present = next(each for each in prepared.view.checks if each.check.value == "outputs_present")

    assert (present.status.value, present.reason) == ("fail", "output.reuse_unbound")
    assert ("outputs_present", "project") in {(pair.check, pair.subject) for pair in prepared.view.failed}


def _kept(project: World, version: str, *, fresh: bool = False) -> dict[str, Any]:
    """Build ``version`` with each provider's launch digest, so the build reuses and stores interference pairs, or
    reuses none when ``fresh``, attach it as the kept build and give its receipt."""
    kernel = Launching(tamper=_volume)
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    done = build_version(
        project.open(), kernel, BuildCall(version, new_ulid(), processes=processes, fresh=fresh), Digests()
    )
    assert isinstance(done, BuildDone), done
    _attached(project, done)
    return json.loads((done.job.folder / "receipt.json").read_bytes())


def _resaved(project: World) -> str:
    """Save the project again, with a line added to its spec, which no interference pair's key reads: the version."""
    spec = project.folder / "spec.md"
    spec.write_text(spec.read_text(encoding="utf-8") + "\nAnother note.\n", encoding="utf-8")
    return saved(project.save("the lamp")).version


def _outputs_present(prepared: Prepared) -> tuple[str, str | None, bool]:
    present = next(each for each in prepared.view.checks if each.check.value == "outputs_present")
    failed = ("outputs_present", "project") in {(pair.check, pair.subject) for pair in prepared.view.failed}
    return present.status.value, present.reason, failed


def test_a_kept_build_that_reused_a_result_blocks_the_release_and_a_fresh_kept_build_clears_it(
    tmp_path: Path,
) -> None:
    """PR #1909 review r1 (P2): a kept build whose receipt lists a reused result fails ``outputs_present`` with its own
    reason, ``release.reused_results``, which no waiver clears, and a fresh build of the version, kept, releases (at
    1d3cdb9 it gave ``output.reuse_unbound``, a part key's binding failure)."""
    project = world(tmp_path, lamp=True)
    assert "reused_results" not in _kept(
        project, _resaved(project)
    )  # a cold cache: the build stores its pairs
    reusing = _resaved(project)
    assert _kept(project, reusing)["reused_results"]  # the next version's build reuses them: it is kept
    fresh = _resaved(project)
    assert "reused_results" not in _kept(project, fresh, fresh=True)

    blocked, cleared = _prepared(project, reusing), _prepared(project, fresh)

    assert _outputs_present(blocked) == ("fail", "release.reused_results", True)
    assert _code(approve(project.open(), _approval(blocked))) == "release.blocked"
    assert _outputs_present(cleared)[1:] == (None, False)
    assert isinstance(approve(project.open(), _approval(cleared)), Approved)


def test_a_version_with_assembly_steps_carries_its_build_guide_in_the_payload(tmp_path: Path) -> None:
    """The build plans and publishes report/assembly.html for a project with operations (M4.10), so the payload
    holds it as assembly.html, by the digest the receipt lists."""
    project, version = _built(tmp_path, source=_STEPS)

    found = prepare(project.open(), version)

    assert isinstance(found, Prepared), found
    assert "assembly.html" in {entry.path for entry in found.view.payload}
