# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The profile findings' stage, and the gates that refuse out of it (FR-059; SC-001, SC-009), on the reference lamp-arm record."""

from __future__ import annotations

import errno
import os
import re
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow import (
    activation,
)
from benchhand_core.flow.activation import (
    SealedVersion,
    edge_activation,
    gate_activation,
    open_profile_findings,
    read_sealed_version,
)
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.transition import (
    TransitionState,
    transition,
)
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.errors import WorkLimit
from benchhand_core.record.profile import check as profile_check
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.store import PROFILE_PART_FILES
from record.evidence.conftest import build
from record.selection.test_confirm import confirm, publish
from record.selection.test_confirm import ready as ready  # a fixture

from flow.legacy_loader import load_flow

from .conftest import SyntaxOnlyCel, shipped_rule_lists
from .transition_support import (
    POLICY_FILE,
    PRODUCT,
    _answer_storage,
    _approval_request,
    _approve,
    _at,
    _bundle,
    _context,
    _gates,
    _holds,
    _packet,
    _passes,
    _passing_full_check,
    _project,
    _record,
    _refused_with,
    _request,
    _shipped,
    _stage_of,
    _state,
    _Synthetic,
    _valid,
    _walk_to,
)
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture
from .transition_support import shipped_flow as shipped_flow  # noqa: F401 - the fixture

# --- the profile findings' stage (FR-059) ---------------------------------------------------------------------

NOT_ASKED = ("profile.not_asked", "design/product.yaml", "/flow/profile/asked/storage~1sealed_binaries")


@pytest.mark.parametrize("open_finding", [True, False])
def test_profile_findings_block_from_specify(
    ready: Path, shipped_flow: LoadedFlow, open_finding: bool
) -> None:
    """The shipped flow on the lamp-arm record with a confirmed selection: each step from ground to layout, with
    the user's approval at each human gate. The record's profile findings come from spec 005's profile check."""
    assert publish(ready, confirm(ready)).decision_id == "DR-011"
    (ready / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    if not open_finding:
        _answer_storage(ready)
    found = [(f.code, f.path, f.pointer) for f in check_profile(ready) if f.severity.value == "error"]
    assert found == ([NOT_ASKED] if open_finding else [])
    _walk_to(ready, "ground")
    build(ready)
    state = replace(_state(ready, shipped_flow), facts=_Synthetic())

    ground = transition(state)
    intent = _approve(state, version="v1", request=_approval_request())
    specify = transition(state)
    # The refused edge leaves the stage at specify: move it on by hand to judge the variant gate.
    _walk_to(ready, "concept")
    variant = _approve(state, version="v1", request=_approval_request())

    assert (ground.status, ground.stage) == (EnvelopeStatus.ok, Stage.intent)
    assert (intent.status, intent.stage) == (EnvelopeStatus.ok, Stage.specify)
    if open_finding:
        _refused_with(specify, stage="specify")
        assert specify.reason == "the guard of the edge specify to concept doesn't hold"
        assert [(f.code, f.path, f.pointer) for f in specify.findings] == [NOT_ASKED]
        _refused_with(variant, stage="concept")
        assert variant.reason == "the human step of gate variant doesn't hold: /gates/1/requires/human/1"
        assert [(f.code, f.path, f.pointer) for f in variant.findings] == [NOT_ASKED]
    else:
        assert (specify.status, specify.stage) == (EnvelopeStatus.ok, Stage.concept)
        assert (variant.status, variant.stage) == (EnvelopeStatus.ok, Stage.layout)
    assert _stage_of(ready) == ("concept" if open_finding else "layout")


def test_a_profile_warning_is_no_open_finding(lamp_arm: Path) -> None:
    """The storage question asked, its legacy yes or no kept and no sealed_binaries recorded: the profile check
    warns `profile.storage_superseded` and reports no error, so no profile finding is open."""
    data = yaml.safe_load((lamp_arm / PRODUCT).read_text(encoding="utf-8"))
    data["flow"]["profile"]["asked"]["storage/sealed_binaries"] = "asked-accepted-default"
    (lamp_arm / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    assert [(f.code, f.severity.value) for f in check_profile(lamp_arm)] == [
        ("profile.storage_superseded", "warning")
    ]
    assert open_profile_findings(lamp_arm) == ()


SPECIFY_REFUSED = "the guard of the edge specify to concept doesn't hold"


def _at_specify(ready: Path, flow: LoadedFlow) -> TransitionState:
    """The lamp-arm record with a confirmed selection and no open profile finding, walked by the shipped flow from
    ground to specify, with the user's approval at the intent gate: the state of its next call, the edge to concept,
    which every step but the profile check allows."""
    assert publish(ready, confirm(ready)).decision_id == "DR-011"
    (ready / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _answer_storage(ready)
    _walk_to(ready, "ground")
    build(ready)
    state = replace(_state(ready, flow), facts=_Synthetic())
    assert transition(state).stage is Stage.intent
    assert _approve(state, version="v1", request=_approval_request()).stage is Stage.specify
    return state


def _fail_parts_listing(monkeypatch: pytest.MonkeyPatch, root: Path, *, profile_check_only: bool) -> None:
    """From now on the system refuses to list `root`'s design/parts (EACCES): on every read, or only on the profile
    check's."""
    parts = (root / "design" / "parts").resolve()
    listing = os.scandir
    failing = [not profile_check_only]

    def scandir(path: Any = ".") -> Any:
        if failing[0] and isinstance(path, (str, os.PathLike)) and Path(path) == parts:
            raise PermissionError(errno.EACCES, "Permission denied")
        return listing(path)

    monkeypatch.setattr(os, "scandir", scandir)
    if profile_check_only:
        checked = activation.check_profile

        def check(project: Path) -> Any:
            failing[0] = True
            try:
                return checked(project)
            finally:
                failing[0] = False

        monkeypatch.setattr(activation, "check_profile", check)


@pytest.mark.parametrize("profile_check_only", [False, True], ids=["every-read", "profile-check"])
def test_an_unreadable_parts_folder_gives_no_credit_out_of_specify(
    ready: Path, shipped_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch, profile_check_only: bool
) -> None:
    """A parts folder the system won't list is `record.unreadable` at design/parts, never an empty folder, which
    would judge no part. Unreadable on every read, the call can't judge the record; unreadable only when the
    profile check reads it, the open finding refuses the edge. Either way nothing is written."""
    state = _at_specify(ready, shipped_flow)
    _fail_parts_listing(monkeypatch, ready, profile_check_only=profile_check_only)
    before = _project(ready)

    result = transition(state)

    if profile_check_only:
        _refused_with(result, stage="specify")
        assert result.reason == SPECIFY_REFUSED
    else:
        assert (result.status, result.decision_id) == (EnvelopeStatus.error, None)
    assert [(f.code, f.path) for f in result.findings] == [("record.unreadable", "design/parts")]
    assert _project(ready) == before
    assert _stage_of(ready) == "specify"


def _parts_up_to(root: Path, count: int) -> None:
    """Add copies of LMP-0001 under new numbers until design/parts holds `count` part files."""
    parts = root / "design" / "parts"
    source = yaml.safe_load((parts / "LMP-0001" / "part.yaml").read_text(encoding="utf-8"))
    held = len(list(parts.glob("*/part.yaml")))
    for number in range(9999, 9999 - (count - held), -1):
        folder = parts / f"LMP-{number:04d}"
        folder.mkdir()
        (folder / "part.yaml").write_text(
            yaml.safe_dump({**source, "PN": folder.name}, sort_keys=False), encoding="utf-8"
        )
    assert len(list(parts.glob("*/part.yaml"))) == count


SMALL_PART_BOUND = (
    14  # the lamp-arm record holds 11 parts; the real bound of 2,000 is pinned in record/test_work_limits
)


@pytest.mark.parametrize("count", [SMALL_PART_BOUND, SMALL_PART_BOUND + 1])
def test_the_part_file_bound_refuses_the_edge_out_of_specify(
    ready: Path, shipped_flow: LoadedFlow, count: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past spec 005's part-file bound the profile check judges no part and gives one `record.work_limit`, which
    refuses the edge to concept and writes nothing (FR-083); at the bound it reads every part, and the edge isn't
    refused for it. The bound is a small one, set where the profile check reads it; record/test_work_limits holds
    the real 2,000."""
    bound = WorkLimit(PROFILE_PART_FILES.name, SMALL_PART_BOUND, PROFILE_PART_FILES.counted)
    monkeypatch.setattr(profile_check, "PROFILE_PART_FILES", bound)
    state = _at_specify(ready, shipped_flow)
    _parts_up_to(ready, count)
    before = _project(ready)

    result = transition(state)

    if count > SMALL_PART_BOUND:
        _refused_with(result, stage="specify")
        assert result.reason == SPECIFY_REFUSED
        assert [(f.code, f.path, f.subject) for f in result.findings] == [
            ("record.work_limit", "design/parts", "record.max_profile_part_files")
        ]
        assert _project(ready) == before
    else:
        assert (result.status, result.stage, result.findings) == (EnvelopeStatus.ok, Stage.concept, ())


def test_a_refused_guard_names_the_profile_findings_whatever_its_spacing(ready: Path) -> None:
    """The edge's guard reads the findings as `record .profile .findings`: the refusal names them as it does for
    the shipped spelling, since it matches the guard's member selections, not its text."""
    source = (files("benchhand_core.flow") / "data" / "flow.yaml").read_text(encoding="utf-8")
    shipped = "      && record.profile.findings.size() == 0\n"
    assert source.count(shipped) == 1
    spaced = source.replace(shipped, "      && record .profile .findings.size() == 0\n")
    load = load_flow(spaced.encode(), cel=SyntaxOnlyCel(), rule_lists=shipped_rule_lists())
    assert load.flow is not None, load.issues
    state = _at_specify(ready, load.flow)
    _at_storage_unasked(ready)

    result = transition(state)

    _refused_with(result, stage="specify")
    assert [(f.code, f.path, f.pointer) for f in result.findings] == [NOT_ASKED]


def _at_storage_unasked(root: Path) -> None:
    """Take back the storage question's `asked` entry, so the profile check's one open finding is `NOT_ASKED`."""
    data = yaml.safe_load((root / PRODUCT).read_text(encoding="utf-8"))
    del data["flow"]["profile"]["asked"]["storage/sealed_binaries"]
    (root / PRODUCT).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_a_refusal_whose_next_action_is_vetted_runs_the_profile_check_once(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A human gate with no approval: the refusal's next action, the approval call, is judged by the preflight,
    which reuses the open profile findings the call read rather than running the check again."""
    _at(lamp_arm, "intent")
    build(lamp_arm)
    calls = _count_profile_checks(monkeypatch)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    _refused_with(result, stage="intent")
    assert [(f.code, f.pointer) for f in result.findings] == [("decision.approval_missing", "/approval")]
    assert [a.tool for a in result.next_actions] == ["flow.transition"]
    assert len(calls) == 1


def _count_profile_checks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Each project the profile check runs on, from now on, once per run."""
    calls: list[Path] = []
    checked = activation.check_profile

    def counted(project: Path) -> Any:
        calls.append(project)
        return checked(project)

    monkeypatch.setattr(activation, "check_profile", counted)
    return calls


def test_a_sweep_not_assessed_refuses_the_human_step(lamp_arm: Path, shipped_flow: LoadedFlow) -> None:
    sealed = _passing_full_check(lamp_arm, "layout_freeze")
    data = _valid(
        "GateActivation",
        gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "layout_freeze", sealed),
    )

    assert _holds(shipped_flow, "layout_freeze", "human", data, "full_check.status")
    assert not _holds(shipped_flow, "layout_freeze", "human", data, "unproved_intervals")


CITES_PROVISIONAL = "provisional.id in answer.cites"


def test_an_approval_cites_the_provisional_the_activation_resolves(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    # The request names no provisional decision (spec 012, FR-010): the activation cites the one it resolves by
    # gate and version, and the shipped staged human step's answer requirement holds on it.
    sealed = _passing_full_check(lamp_arm, "layout_freeze")
    context = _context(lamp_arm, shipped_flow, NoLateFacts())
    built = gate_activation(context, "layout_freeze", sealed, _request(quote="Yes, freeze the layout."))
    data = _valid("GateActivation", built)

    assert built.answer is not None and built.answer.cites == ["DR-011"]
    assert _holds(shipped_flow, "layout_freeze", "human", data, CITES_PROVISIONAL)


def test_an_approval_with_no_resolved_provisional_cites_nothing_and_fails_closed(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    sha = build(lamp_arm, carried=("full",))
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    sealed = read_sealed_version(lamp_arm, _record(lamp_arm), "v1", legacy_record=True)
    assert sealed is not None
    context = _context(lamp_arm, shipped_flow, NoLateFacts())
    built = gate_activation(context, "layout_freeze", sealed, _request(quote="Yes, freeze the layout."))
    data = _valid("GateActivation", built)

    assert built.answer is not None and (built.answer.approved, built.answer.cites) == (True, [])
    assert built.provisional is None
    assert not _holds(shipped_flow, "layout_freeze", "human", data, CITES_PROVISIONAL)


def test_drawings_not_assessed_refuse_the_detail_full_step(lamp_arm: Path, shipped_flow: LoadedFlow) -> None:
    sealed = _passing_full_check(lamp_arm, "detail")
    data = _valid(
        "GateActivation", gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "detail", sealed)
    )

    assert _holds(shipped_flow, "detail", "full", data, "full_check.status")
    assert not _holds(shipped_flow, "detail", "full", data, "version.drawings")
    assert _gates(lamp_arm, shipped_flow, None, "v1")["detail"].state == "provisional"


# The one read of each placeholder fact that the not-assessed stub fails (activation.py, STUB(bhn-mol-g7o.20) for the
# sweep, STUB(bhn-mol-g7o.21) for the drawings).
_PLACEHOLDER_READS = {"version.drawings": ".all(", "full_check.sweep.unproved_intervals": ".size() == 0"}


@pytest.mark.parametrize("profile", ["flow.yaml", "hybrid.yaml", "hybrid-2.yaml"])
def test_no_shipped_step_relies_on_the_presence_of_a_sweep_interval_or_drawing(profile: str) -> None:
    shipped_flow = _shipped(profile)
    # flow/activation requires both facts, so a not-assessed one is a placeholder: a presence-style read such as
    # version.drawings.size() > 0 would hold on it.
    expressions = [
        requirement.expression
        for gate in shipped_flow.flow.gates
        for step in type(gate.requires).model_fields
        if getattr(gate.requires, step) is not None
        for requirement in shipped_flow.requirements(gate.id, step)
    ]

    for fact, read in _PLACEHOLDER_READS.items():
        uses = [text[found.end() :] for text in expressions for found in re.finditer(re.escape(fact), text)]
        assert uses, fact
        assert [use for use in uses if not use.startswith(read)] == [], fact


def test_a_sealed_bundle_whose_name_is_no_check_id_leaves_the_fast_checks_incomplete(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    sha = build(lamp_arm, carried=("LMP-0001", "build"))
    record = _record(lamp_arm)
    _bundle(lamp_arm, "v1", "build", _packet(record, "pass"), sha, check="build")
    _bundle(lamp_arm, "v1", "LMP-0001", _packet(record, "fail"), sha)
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert sealed is not None
    data = _valid(
        "GateActivation",
        gate_activation(_context(lamp_arm, shipped_flow, NoLateFacts()), "layout_freeze", sealed),
    )

    assert data["version"]["fast_checks"] == [  # type: ignore[index]
        {"id": "fast_checks.incomplete", "status": "fail", "current": False}
    ]
    assert not _holds(shipped_flow, "layout_freeze", "provisional", data, "version.fast_checks.size()")


def test_a_fact_reader_given_synthetic_parts_puts_them_into_the_activation(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    build(lamp_arm)
    record = _record(lamp_arm)
    context = _context(lamp_arm, flow, _Synthetic())
    sealed = read_sealed_version(lamp_arm, record, "v1", legacy_record=True)
    assert isinstance(sealed, SealedVersion)

    variant = _valid("GateActivation", gate_activation(context, "variant"))
    layout = _valid("GateActivation", gate_activation(context, "layout_freeze", sealed))
    edge = _valid(
        "EdgeActivation",
        edge_activation(context.record, context.facts, context.profile, frozen=context.frozen),
    )

    assert variant["record"]["concept"] == {"handoff": {"checked": True}}  # type: ignore[index]
    assert _passes(flow, "variant", "human", variant, "record.concept.handoff.checked")
    assert layout["light_review"] == {
        "mechanical": {"returned": True},
        "dfm": {"returned": True},
        "findings": {"items": []},
    }
    assert edge["critique"] == {"findings": {"items": []}}
