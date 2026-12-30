# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""DoctorService: the fold, source isolation, timing and provider-name ids (spec 009, FR-020 to FR-030), and the
Phase 3 sources with the probe budget (B4; research R7; FR-010, FR-019, FR-021, FR-025, FR-031, FR-063, FR-066;
security S6). Ports reference/skills/cad-flow/tests/test_preflight.py:70 (a required failure fails the report)
and :78 (the report carries elapsed time)."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import pytest
import yaml
from api.wheel_support import FakeUv
from benchhand_contracts import Finding, validation
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorStatus
from benchhand_contracts.models.env.freecad_probe_schema import FreecadListedStatus, FreecadLookupSource
from benchhand_contracts.models.provider.warm_state_schema import WarmState, WarmUpValue
from benchhand_core.config import REGISTRY, ConfigPaths, ResolvedLimits, load_config, resolve_limits
from benchhand_core.env import (
    DEFAULT_PROBE_LIMITS,
    FREECAD_PROBE,
    GIT_PROBE,
    PROBE_MAX_OUTPUT_BYTES,
    PROBE_TIMEOUT_S,
    PROVIDER_NAMES_CHECK_ID,
    UV_PROBE,
    CheckSource,
    ConfigCheck,
    DoctorService,
    FeaSolverCheck,
    FreeCADCheck,
    GitCheck,
    Probe,
    ProbeLimits,
    ProbeOutcome,
    ProbeResult,
    ProviderNameError,
    UvCheck,
    ViewerCheck,
    check_from_finding,
    phase3_sources,
    provider_id_segment,
    provider_id_segments,
    run_probe,
)
from benchhand_core.env import freecad_check as freecad_check_module
from benchhand_core.env import probe as probe_module
from benchhand_core.env.checks import VIEWER_FIX
from benchhand_core.env.probe import probe_environment
from benchhand_core.env.providers import Places, ProviderEnvironmentCheck, provider_checks
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.lookup import Absent, Candidate, Refused, Selected
from benchhand_core.freecad.versions import VersionList, read_versions
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.middleware import CallContext, CallState, Surface
from benchhand_core.middleware.provenance import ProvenanceStep
from benchhand_core.providers.diagnostics import host_failure
from benchhand_core.providers.environments import builder as builder_module
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.warmer import EnvironmentState
from job_support import running, wait_until
from record_support import convert
from repo_support import CHECKOUT

from .provider_support import SYSTEM, Session, manifest_text, select, selected, session, switch_link
from .provider_support import UV as UV_ENVIRONMENT

P, W, F, S, U = (
    CheckStatus.pass_,
    CheckStatus.warn,
    CheckStatus.fail,
    CheckStatus.skip,
    CheckStatus.unknown,
)


def make(id: str, status: CheckStatus, *, required: bool = True) -> DoctorCheck:  # noqa: A002
    return DoctorCheck(
        id=id,
        title=id,
        owner="test",
        required=required,
        status=status,
        reason="why" if status in (S, U) else None,
        fix="do it" if status in (W, F, U) else None,
    )


@dataclass
class Source:
    id: str
    result: Any = None
    error: BaseException | None = None
    title: str = "A source"
    owner: str = "test"
    required: bool = True
    probe: Probe | None = None
    calls: list[int] = field(default_factory=list)

    def run(self) -> Sequence[DoctorCheck]:
        self.calls.append(1)
        if self.error:
            raise self.error
        return self.result if self.result is not None else [make(self.id, P)]


def report_of(*sources: CheckSource, **kwargs: Any):
    return DoctorService(sources, benchhand_version="1.2.3", **kwargs).run()


# Ports test_preflight.py:70 and :78.
def test_required_failure_fails_the_report() -> None:
    report = report_of(Source("uv"), Source("freecad", [make("freecad", F)]))
    assert report.status is DoctorStatus.fail
    assert [c.fix for c in report.checks] == [None, "do it"]


def test_report_has_elapsed_ms_and_version() -> None:
    ticks = iter([10.0, 11.25])
    report = report_of(Source("uv"), clock=lambda: next(ticks))
    assert report.elapsed_ms == 1250
    assert report.benchhand_version == "1.2.3"


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        ([(F, True), (P, True)], DoctorStatus.fail),
        ([(U, True), (P, True)], DoctorStatus.unknown),
        ([(W, True), (P, True)], DoctorStatus.pass_),
        ([(P, True), (U, False)], DoctorStatus.pass_),
        ([(P, True), (F, False)], DoctorStatus.pass_),
        ([(S, True), (P, True)], DoctorStatus.pass_),
        ([(W, True)], DoctorStatus.pass_),
        ([(S, True), (S, True)], DoctorStatus.unknown),
        ([(S, True), (P, False)], DoctorStatus.unknown),
        ([(F, True), (U, True)], DoctorStatus.fail),
        ([], DoctorStatus.unknown),
    ],
    ids=[
        "required-fail",
        "required-unknown",
        "required-warn",
        "optional-unknown",
        "optional-fail",
        "required-skip-rest-pass",
        "required-warn-only",
        "all-required-skipped",
        "required-skipped-optional-pass",
        "fail-beats-unknown",
        "no-checks",
    ],
)
def test_fold(checks: list[tuple[CheckStatus, bool]], expected: DoctorStatus) -> None:
    sources = [Source(f"c{i}", [make(f"c{i}", s, required=r)]) for i, (s, r) in enumerate(checks)]
    assert report_of(*sources).status is expected


def test_raising_source_is_unknown_with_reason_and_others_still_run() -> None:
    after = Source("after")
    report = report_of(Source("a", error=RuntimeError("secret /home/x")), after)
    first = report.checks[0]
    assert (first.id, first.status, first.required) == ("a", U, True)
    assert first.reason == "The check could not run (RuntimeError)."
    assert "secret" not in str(first) and first.fix
    assert after.calls and report.status is DoctorStatus.unknown


def test_os_error_reports_errno_name_only() -> None:
    error = OSError(errno.EACCES, "Permission denied", "/home/x/secret")
    reason = report_of(Source("a", error=error)).checks[0].reason
    assert reason == "The check could not run (EACCES)."


@pytest.mark.parametrize("bad_errno", [[1], {}, "EACCES", float(errno.EACCES), 99999])
def test_os_error_with_odd_errno_uses_fixed_reason_and_later_sources_run(bad_errno: Any) -> None:
    error = OSError(bad_errno, "boom")
    after = Source("after")
    report = report_of(Source("a", error=error), after)
    assert report.checks[0].reason == "The check could not run (OSError)."
    assert after.calls and [c.id for c in report.checks] == ["a", "after"]


def test_source_cannot_emit_a_later_sources_fallback_id() -> None:
    later = Source("later", error=RuntimeError("x"))
    report = report_of(Source("first", [make("later", P)]), later)
    assert [(c.id, c.status) for c in report.checks] == [("first", U), ("later", U)]
    assert report.status is DoctorStatus.unknown


def test_source_cannot_emit_a_later_sources_id_when_later_is_malformed() -> None:
    report = report_of(Source("first", [make("later", P)]), Source("later", [object()]))
    assert [c.id for c in report.checks] == ["first", "later"]
    assert all(c.status is U for c in report.checks)


class _FlakyId:
    """A source whose ``id`` read depends on whether ``run`` has happened: ``before`` first, ``after`` once it
    has (``None`` makes the read raise). ``run`` returns ``result`` or raises ``error``."""

    title, owner, required = "A source", "test", True
    probe: Probe | None = None

    def __init__(
        self, before: str | None, after: str | None, *, result: Any = None, error: Exception | None = None
    ):
        self._ids = (before, after)
        self._result, self._error, self._ran = result, error, False

    @property
    def id(self) -> str:
        value = self._ids[self._ran]
        if value is None:
            raise RuntimeError("no id")
        return value

    def run(self) -> Sequence[DoctorCheck]:
        self._ran = True
        if self._error:
            raise self._error
        return self._result


def test_id_that_breaks_after_run_does_not_abort_the_report() -> None:
    report = report_of(
        Source("first"), _FlakyId("fragile", None, result=[make("fragile", P)]), Source("last")
    )
    assert [(c.id, c.status) for c in report.checks] == [("first", P), ("fragile", P), ("last", P)]


def test_source_that_changes_its_id_then_raises_leaves_no_duplicate() -> None:
    report = report_of(_FlakyId("mover", "later", error=RuntimeError("x")), Source("later"))
    ids = [c.id for c in report.checks]
    assert ids == ["mover", "later"] and len(set(ids)) == len(ids)


def test_unreadable_id_is_refused_with_one_finding_and_others_run() -> None:
    before, after = Source("before"), Source("after")
    report = report_of(before, _FlakyId(None, None, result=[]), after)
    assert [c.status for c in report.checks] == [P, U, P]
    assert before.calls and after.calls
    assert report.checks[1].id == "doctor_source_1" and report.status is DoctorStatus.unknown


def test_optional_source_failure_does_not_change_status() -> None:
    report = report_of(Source("a"), Source("b", error=ValueError(), required=False))
    assert report.checks[1].status is U and report.status is DoctorStatus.pass_


def test_order_follows_sources() -> None:
    report = report_of(Source("b"), Source("a"), Source("c"))
    assert [c.id for c in report.checks] == ["b", "a", "c"]


@pytest.mark.parametrize(
    "result",
    [[], ["not a check"], [make("a", P), make("a", P)], [make("uv", P)]],
    ids=["empty", "wrong-type", "duplicate-in-source", "duplicate-across-sources"],
)
def test_invalid_source_output_is_unknown(result: list[Any]) -> None:
    report = report_of(Source("uv"), Source("a", result))
    check = report.checks[1]
    assert (check.id, check.status) == ("a", U)
    assert report.status is DoctorStatus.unknown


def test_check_that_breaks_conditional_rules_is_unknown() -> None:
    bad = DoctorCheck(id="a", title="t", owner="o", required=True, status=F)  # a fail with no fix
    check = report_of(Source("a", [bad])).checks[0]
    assert check.status is U


def test_returned_check_is_a_copy() -> None:
    original = make("a", P)
    report = report_of(Source("a", [original]))
    assert report.checks[0] is not original


def test_duplicate_source_ids_refused() -> None:
    with pytest.raises(ValueError, match="one id"):
        DoctorService([Source("a"), Source("a")], benchhand_version="1")


def test_results_unknown_is_passed_through() -> None:
    service = DoctorService([Source("a")], benchhand_version="1")
    assert service.run(results_unknown=True).results_unknown is True
    assert service.run().results_unknown is False


class RaisingFlag:
    """A source that runs fine and whose ``results_unknown`` raises when read, as a broken property would."""

    id = "flaky"
    title = "Flaky"
    owner = "test"
    required = False
    probe = None

    def run(self) -> Sequence[DoctorCheck]:
        return [make("flaky", P, required=False)]

    @property
    def results_unknown(self) -> bool:
        raise RuntimeError("the flag can't be read")


def test_a_source_whose_results_unknown_cannot_be_read_is_unknown_and_the_report_is_still_built() -> None:
    """FR-030: the flag is read inside the source's isolation. A raise there is that source's unknown check, and the
    report's results are UNKNOWN, never a crash of the run and never a clean ``False``."""
    report = report_of(Source("uv"), RaisingFlag())
    assert [(c.id, c.status) for c in report.checks] == [("uv", P), ("flaky", U)]
    assert report.checks[1].reason == "The check could not run (RuntimeError)."
    assert report.results_unknown is True


def test_provider_hyphen_maps_to_underscore() -> None:
    assert provider_id_segment("kernel-cadquery") == "kernel_cadquery"


def test_provider_name_collision_fails_closed_with_one_finding() -> None:
    source = Source("uv")
    report = report_of(source, provider_names=["a-b", "a_b"])
    assert [(c.id, c.status) for c in report.checks] == [(PROVIDER_NAMES_CHECK_ID, F)]
    assert report.status is DoctorStatus.fail and not source.calls


def test_provider_names_without_collision_run_sources() -> None:
    assert report_of(Source("uv"), provider_names=["a-b", "a-c"]).status is DoctorStatus.pass_


def test_invalid_provider_name_fails_closed() -> None:
    with pytest.raises(ProviderNameError):
        provider_id_segments(["Bad Name"])
    assert report_of(Source("uv"), provider_names=["Bad Name"]).status is DoctorStatus.fail


_DOCTOR_SCHEMA = "https://benchhand.dev/contracts/env/doctor.schema.json"
_ENV_ID = "provider.environment.kernel_cadquery"


def _wire_check(**extra: Any) -> dict[str, Any]:
    return {
        "id": _ENV_ID,
        "title": "env",
        "owner": "provider-runtime",
        "required": True,
        "status": "pass",
    } | extra


def test_doctor_check_warm_is_an_optional_ref_to_the_warm_state_contract() -> None:
    schema = json.loads(
        (Path(validation.__file__).parent / "schemas" / "env" / "doctor.schema.json").read_text("utf-8")
    )
    check = schema["$defs"]["DoctorCheck"]
    assert check["properties"]["warm"]["$ref"] == "../provider/warm-state.schema.json"
    assert "warm" not in check["required"]
    assert schema["x-version"] == "0.3.0"
    assert validation.violations(f"{_DOCTOR_SCHEMA}#/$defs/DoctorCheck", _wire_check()) == []
    ok = _wire_check(warm={"state": "running", "progress": "resolving"})
    assert validation.violations(f"{_DOCTOR_SCHEMA}#/$defs/DoctorCheck", ok) == []
    bad = _wire_check(warm={"state": "finished", "progress": "resolving"})
    assert validation.violations(f"{_DOCTOR_SCHEMA}#/$defs/DoctorCheck", bad) != []


def test_doctor_service_fills_warm_into_the_environment_check() -> None:
    state = WarmState.model_validate({"state": "running", "progress": "Downloading cadquery (1.2 MiB)"})
    report = report_of(
        Source("uv"),
        Source(_ENV_ID),
        warm_states={_ENV_ID: state},
    )
    wire = [c.model_dump(mode="json", exclude_none=True) for c in report.checks]
    assert wire[0].get("warm") is None
    assert wire[1]["warm"] == {"state": "running", "progress": "Downloading cadquery (1.2 MiB)"}
    assert report.status is DoctorStatus.pass_


def test_doctor_service_leaves_warm_off_without_a_state() -> None:
    report = report_of(Source(_ENV_ID))
    assert report.checks[0].warm is None


def test_doctor_service_makes_a_check_unknown_when_its_warm_state_breaks_the_contract() -> None:
    state = WarmState.model_validate({"state": "finished", "progress": "resolving"})
    report = report_of(Source(_ENV_ID), warm_states={_ENV_ID: state})
    check = report.checks[0]
    assert (check.status, check.reason, check.warm) == (
        CheckStatus.unknown,
        "The warm-up state breaks the doctor contract.",
        None,
    )
    assert report.status is DoctorStatus.unknown


def test_doctor_service_refuses_a_warm_state_for_a_check_that_is_not_an_environment() -> None:
    with pytest.raises(ValueError, match="environment check only"):
        DoctorService(
            [Source("uv")],
            benchhand_version="1",
            warm_states={"uv": WarmState.model_validate({"state": "missing"})},
        )


def test_finding_message_and_action_reach_the_check() -> None:
    finding = Finding.model_validate(
        {
            "code": "settings.outside_roots",
            "severity": "error",
            "path": "benchhand.toml",
            "message": "A configuration path leads outside its folder.",
            "action": "Point the path inside the folder.",
        }
    )
    check = check_from_finding(finding, id="config", title="Config", owner="config", required=True)
    report = report_of(Source("config", [check]))
    got = report.checks[0]
    assert (got.status, got.fix) == (F, "Point the path inside the folder.")
    assert {f.name: f.value for f in got.facts or []} == {
        "code": "settings.outside_roots",
        "message": "A configuration path leads outside its folder.",
    }
    assert report.status is DoctorStatus.fail


# --- Phase 3 sources (B4) -----------------------------------------------------------------------------------

TEMPLATE_HW = CHECKOUT / "reference/skills/cad-record/assets/project-template/hw"
SECRET = "sk-SEEDED-0123456789abcdef"  # gitleaks:allow (a seeded test value, never a credential)
PROFILE = {
    "stack_up": "auto",
    "critique": "light",
    "motion": "auto",
    "storage_results_in_git": False,
    "processes": {
        "fdm": {
            "orientation": "propose",
            "supports": "allowed",
            "overhang_deg": "calibrated",
            "bridge_mm": "calibrated",
            "min_wall_mm": "calibrated",
            "min_feature_mm": "calibrated",
            "warp": "calibrated",
            "cosmetic_faces": False,
            "print_in_place": False,
            "pip_clearance_mm": {"xy": "calibrated", "z": "calibrated"},
        }
    },
}
FEA_OFF = {"enabled": False}
FEA_ON = {"enabled": True, "mode": "accurate"}
SMALL = ProbeLimits(timeout_s=1.5, max_output_bytes=1024)


@pytest.fixture(scope="session")
def template_product(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The project template's product.yaml, migrated to this release's record version once per session."""
    work = tmp_path_factory.mktemp("template")
    design = convert(TEMPLATE_HW, work)
    return yaml.safe_load((design / "product.yaml").read_text(encoding="utf-8"))


def project_with(tmp_path: Path, template: dict[str, Any], profile: Any = None) -> Path:
    """A project root whose design/product.yaml is the template's, with ``profile`` as flow.profile (none if None)."""
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    product = json.loads(json.dumps(template))
    if profile is not None:
        product["flow"]["profile"] = profile
    (root / "design" / "product.yaml").write_text(yaml.safe_dump(product), encoding="utf-8")
    return root


def machine(tmp_path: Path, uv_script: str | None = None) -> dict[str, str]:
    """An environment whose PATH holds only a folder of the test's own, with ``uv`` as ``uv_script`` (a POSIX
    shell body) when given, and whose HOME and cache folders are inside the test's folder."""
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    bin_dir.mkdir(parents=True, exist_ok=True)
    home.mkdir(exist_ok=True)
    if uv_script is not None:
        uv = bin_dir / "uv"
        uv.write_text("#!/bin/sh\n" + textwrap.dedent(uv_script), encoding="utf-8")
        uv.chmod(0o755)
    return {"PATH": str(bin_dir), "HOME": str(home), "XDG_CACHE_HOME": str(home / ".cache")}


def freecad_for(environ: Mapping[str, str]) -> FreeCADCheck:
    """The FreeCAD check over the fixture machine of ``environ`` (its HOME and its PATH), with spec 28's real lookup."""
    return FreeCADCheck(fixture_host(environ))


def fixture_host(environ: Mapping[str, str], **more: Any) -> Host:
    home = Path(environ["HOME"])
    return Host(
        system="linux",
        machine="x86_64",
        home=home,
        environ=dict(environ),
        data_dir=home / ".local" / "share" / "benchhand",
        **more,
    )


def only(source: CheckSource) -> DoctorCheck:
    report = DoctorService([source], benchhand_version="1").run()
    assert len(report.checks) == 1
    return report.checks[0]


def facts_of(check: DoctorCheck) -> dict[str, str]:
    return {fact.name: fact.value for fact in check.facts or []}


UV_OK = 'echo "uv 0.9.7 (0adb44480 2025-10-30)"\n'


# uv


def test_uv_passes_with_the_version_it_reports(tmp_path: Path) -> None:
    check = only(UvCheck(machine(tmp_path, UV_OK)))
    assert (check.status, check.required, check.owner) == (P, True, "cli")
    assert check.facts is not None
    assert [(fact.name, fact.value) for fact in check.facts] == [("version", "0.9.7")]


def test_missing_uv_fails_with_a_fix_that_names_benchhand_setup(tmp_path: Path) -> None:
    check = only(UvCheck(machine(tmp_path)))
    assert check.status is F
    assert check.fix is not None and "benchhand setup" in check.fix


def test_a_relative_path_entry_is_not_searched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    environ = machine(tmp_path, UV_OK)
    monkeypatch.chdir(tmp_path)
    assert only(UvCheck({**environ, "PATH": "bin"})).status is F
    assert only(UvCheck({**environ, "PATH": f"bin{os.pathsep}{environ['PATH']}"})).status is P


@pytest.mark.parametrize(
    "script",
    ['echo "uv 0.9.7"; exit 2\n', "echo hello\n", "exit 0\n", 'echo "uv 0.9"\n', 'echo "xuv 0.9.7"\n'],
)
def test_uv_that_reports_no_version_fails(tmp_path: Path, script: str) -> None:
    check = only(UvCheck(machine(tmp_path, script)))
    assert check.status is F
    assert check.fix is not None and "uv" in check.fix


def test_uv_that_cannot_start_is_unknown_with_the_errno_name_only(tmp_path: Path) -> None:
    def refuse(command: Sequence[str], limits: ProbeLimits, environment: Mapping[str, str]) -> ProbeResult:
        raise PermissionError(errno.EACCES, "denied", command[0])

    check = only(UvCheck(machine(tmp_path, UV_OK), runner=refuse))
    assert (check.status, check.reason) == (U, "The check could not run (EACCES).")
    assert str(tmp_path) not in json.dumps(check.model_dump(mode="json"))


def test_probe_timeout(tmp_path: Path) -> None:
    """A hung probe ends at its injected limit with doctor.uv.probe_timeout, and its process group is killed."""
    pids = tmp_path / "pids"
    environ = machine(tmp_path, f"/bin/sleep 60 &\necho $$ $! > {pids}\nwait\n")
    check = only(UvCheck(environ, budget=SMALL))
    assert (check.status, facts_of(check)) == (U, {"code": "doctor.uv.probe_timeout"})
    assert check.reason and check.fix
    for pid in (int(pid) for pid in pids.read_text().split()):
        assert wait_until(lambda pid=pid: not running(pid), 30), f"process {pid} survived the probe"


def test_a_leader_that_outlasts_the_bounded_wait_is_reaped_later_not_left_a_zombie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The caller's wait stays bounded, and a leader still unreaped when it ends is handed to a reaper."""
    reaped = threading.Event()
    real_wait = subprocess.Popen.wait

    def never_in_time(self: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if timeout is not None:
            raise subprocess.TimeoutExpired(self.args, timeout)
        code = real_wait(self)
        reaped.set()
        return code

    monkeypatch.setattr(subprocess.Popen, "wait", never_in_time)

    result = probe_module.run_probe(
        ["/bin/sh", "-c", "exit 0"], ProbeLimits(30, 1024), {"PATH": "/usr/bin:/bin"}
    )

    assert result.outcome is ProbeOutcome.timeout
    assert reaped.wait(30), "the leader was never waited for again"


def test_probe_timeout_after_the_output_ends(tmp_path: Path) -> None:
    environ = machine(tmp_path, "echo 'uv 0.9.7'\nexec 1>&-\n/bin/sleep 60\n")
    check = only(UvCheck(environ, budget=SMALL))
    assert facts_of(check) == {"code": "doctor.uv.probe_timeout"}


def test_probe_output_cap(tmp_path: Path) -> None:
    """Output over 64 KiB, under the real default limits, gives doctor.uv.probe_output."""
    check = only(UvCheck(machine(tmp_path, f"/usr/bin/head -c {64 * 1024 + 1} /dev/zero\n")))
    assert (check.status, facts_of(check)) == (U, {"code": "doctor.uv.probe_output"})
    assert check.reason and check.fix


def test_endless_output_ends_at_the_cap_not_the_time_limit(tmp_path: Path) -> None:
    check = only(UvCheck(machine(tmp_path, "/usr/bin/yes\n"), budget=ProbeLimits(30, 1024)))
    assert facts_of(check) == {"code": "doctor.uv.probe_output"}


@pytest.mark.parametrize(("size", "outcome"), [(100, ProbeOutcome.done), (101, ProbeOutcome.output)])
def test_output_at_the_cap_is_read_and_one_byte_past_it_is_refused(size: int, outcome: ProbeOutcome) -> None:
    result = run_probe(
        ["head", "-c", str(size), "/dev/zero"], ProbeLimits(10, 100), {"PATH": "/usr/bin:/bin"}
    )
    assert result.outcome is outcome
    if outcome is ProbeOutcome.done:
        assert (result.returncode, len(result.output)) == (0, 100)


def test_a_probe_whose_stdin_can_t_be_written_closes_its_temporary_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2 (delta3): the write and the seek of the stdin file run under the same cleanup as the start, so a full disk
    there closes the file before the error propagates."""
    opened: list[Any] = []

    class _FullDisk:
        closed = False

        def write(self, _data: bytes) -> int:
            raise OSError(errno.ENOSPC, "No space left on device")

        def seek(self, _offset: int) -> int:
            return 0

        def close(self) -> None:
            self.closed = True

    def _temporary_file() -> _FullDisk:
        opened.append(_FullDisk())
        return opened[-1]

    monkeypatch.setattr(probe_module.tempfile, "TemporaryFile", _temporary_file)

    with pytest.raises(OSError, match="No space left"):
        run_probe(["cat"], ProbeLimits(10, 100), {"PATH": "/usr/bin:/bin"}, stdin=b"a")

    assert [feed.closed for feed in opened] == [True]


def test_a_probe_reads_the_stdin_it_is_given_and_nothing_by_default() -> None:
    """`cat` echoes the given bytes; without them its stdin is /dev/null, so it ends at once with no output."""
    environ, limits = {"PATH": "/usr/bin:/bin"}, ProbeLimits(10, 100)
    fed = run_probe(["cat"], limits, environ, stdin=b"a\0b\0")
    assert (fed.outcome, fed.returncode, fed.output) == (ProbeOutcome.done, 0, b"a\0b\0")
    default = run_probe(["cat"], limits, environ)
    assert (default.outcome, default.returncode, default.output) == (ProbeOutcome.done, 0, b"")


@pytest.mark.parametrize(
    ("script", "outcome"),
    [
        ("printf 'a\\0b\\0c\\0d\\0'", ProbeOutcome.done),
        ("printf 'a\\0b\\0c\\0d\\0e\\0'; sleep 30", ProbeOutcome.output),
        ("yes '' | tr '\\n' '\\0'", ProbeOutcome.output),
    ],
    ids=["below", "at-the-limit", "endless"],
)
def test_stdout_ends_the_probe_at_its_entry_limit_however_short_the_entries_are(
    script: str, outcome: ProbeOutcome
) -> None:
    limits = ProbeLimits(20, 10**9, max_stdout_entries=5)

    result = run_probe(["/bin/sh", "-c", script], limits, {"PATH": "/usr/bin:/bin"})

    assert result.outcome is outcome


@pytest.mark.parametrize(
    ("script", "outcome"),
    [
        ("printf 'abcdef\\0gh\\0ij\\0kl\\0'", ProbeOutcome.done),
        ("printf 'abcdef\\0gh\\0ij\\0kl\\0mnopqr\\0'; sleep 30", ProbeOutcome.output),
    ],
    ids=["below", "fifth-nul-in-a-later-read"],
)
def test_an_entry_split_across_reads_is_counted_once_and_the_child_is_cut_off_at_the_limit(
    script: str, outcome: ProbeOutcome, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With 4-byte reads, ``abcdef`` starts in one read and its NUL arrives in the next. The writer stays alive
    after the fifth NUL, so an ``output`` outcome shows the entry count ended it, not EOF, the byte cap or the
    time limit."""
    monkeypatch.setattr(probe_module, "_READ_CHUNK", 4)
    limits = ProbeLimits(20, 10**9, max_stdout_entries=5)

    result = run_probe(["/bin/sh", "-c", script], limits, {"PATH": "/usr/bin:/bin"})

    assert result.outcome is outcome


def test_an_entry_limit_of_the_check_and_of_the_budget_gives_the_stricter_one() -> None:
    def entries(count: int) -> ProbeLimits:
        return ProbeLimits(5, 100, max_stdout_entries=count)

    assert entries(3).within(entries(10)).max_stdout_entries == 3
    assert entries(10).within(entries(3)).max_stdout_entries == 3
    assert entries(3).within(ProbeLimits(5, 100)).max_stdout_entries == 3
    assert ProbeLimits(5, 100).within(entries(3)).max_stdout_entries == 3
    assert ProbeLimits(5, 100).within(ProbeLimits(5, 100)).max_stdout_entries is None


@pytest.mark.parametrize(
    ("script", "outcome", "stdout"),
    [
        ("head -c 101 /dev/zero >&2", ProbeOutcome.output, None),
        ("head -c 100 /dev/zero >&2", ProbeOutcome.done, b""),
        ("head -c 60 /dev/zero; head -c 41 /dev/zero >&2", ProbeOutcome.output, None),
        ("head -c 41 /dev/zero >&2; head -c 60 /dev/zero", ProbeOutcome.output, None),
        ("printf ab; head -c 98 /dev/zero >&2", ProbeOutcome.done, b"ab"),
    ],
    ids=["stderr-past", "stderr-at", "split-past", "split-past-stderr-first", "split-at"],
)
def test_stdout_and_stderr_share_one_cap_and_stderr_is_never_kept(
    script: str, outcome: ProbeOutcome, stdout: bytes | None
) -> None:
    result = run_probe(["/bin/sh", "-c", script], ProbeLimits(10, 100), {"PATH": "/usr/bin:/bin"})
    assert result.outcome is outcome
    if stdout is not None:
        assert (result.returncode, result.output) == (0, stdout)


def test_endless_stderr_gives_probe_output_at_the_cap(tmp_path: Path) -> None:
    environ = machine(tmp_path, "echo 'uv 0.9.7'\n/usr/bin/yes >&2\n")
    check = only(UvCheck(environ, budget=ProbeLimits(30, 1024)))
    assert (check.status, facts_of(check)) == (U, {"code": "doctor.uv.probe_output"})


def test_a_full_stderr_pipe_does_not_block_stdout(tmp_path: Path) -> None:
    """256 KiB on stderr, past a pipe's buffer, then the version on stdout: both are read as they fill."""
    script = f"/usr/bin/head -c {256 * 1024} /dev/zero >&2\n{UV_OK}"
    check = only(UvCheck(machine(tmp_path, script), budget=ProbeLimits(3, 1024 * 1024)))
    assert (check.status, facts_of(check)) == (P, {"version": "0.9.7"})


def test_probe_limit_defaults() -> None:
    assert (PROBE_TIMEOUT_S, PROBE_MAX_OUTPUT_BYTES) == (5.0, 65536)
    assert DEFAULT_PROBE_LIMITS == ProbeLimits(timeout_s=5.0, max_output_bytes=65536)
    assert UvCheck({}).probe == Probe("uv", ("--version",))


def test_a_check_keeps_a_smaller_declared_limit_and_is_held_to_the_budget() -> None:
    smaller, larger = ProbeLimits(1, 10), ProbeLimits(100, 10**7)
    assert Probe("x", limits=smaller).limits_within(DEFAULT_PROBE_LIMITS) == smaller
    assert Probe("x", limits=larger).limits_within(DEFAULT_PROBE_LIMITS) == DEFAULT_PROBE_LIMITS
    assert Probe("x", limits=ProbeLimits(1, 10**7)).limits_within(SMALL) == ProbeLimits(1, 1024)
    assert Probe("x").limits_within(SMALL) == SMALL


class _FakeChild:
    """A child that has already exited with code 0 and left one version line on stdout, as ``Popen`` gives it: the
    two pipes are real, so the production reader reads them."""

    def __init__(self) -> None:
        out_read, self._out_write = os.pipe()
        err_read, self._err_write = os.pipe()
        os.write(self._out_write, b"uv 0.9.7\n")
        os.close(self._out_write)  # stdout ends; stderr stays open until the test ends
        self.stdout = os.fdopen(out_read, "rb")
        self.stderr = os.fdopen(err_read, "rb")
        self.pid = 2**22 + 1

    def poll(self) -> int:
        return 0

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        os.close(self._err_write)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self._err_write)


class _FailingOs:
    """``os`` as the probe module sees it: the second pipe read raises, and the fake child's group is already gone."""

    def __init__(self, fail: BaseException) -> None:
        self._fail = fail
        self._reads = 0

    def read(self, fd: int, size: int) -> bytes:
        self._reads += 1
        if self._reads > 1:
            raise self._fail
        return os.read(fd, size)

    def killpg(self, pid: int, sig: int) -> None:
        raise ProcessLookupError(pid)

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")  # the SystemExit case
@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (OSError(errno.EIO, "input/output error"), "The check could not run (EIO)."),
        (SystemExit(), "The check could not run (RuntimeError)."),
    ],
    ids=["oserror", "systemexit"],
)
def test_a_reader_failure_after_a_valid_version_line_is_unknown_never_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: BaseException, reason: str
) -> None:
    """The child exited 0 and its first line parses, but the read of the rest of its output stopped: the output isn't
    known, so the check is ``unknown`` (with the errno name for an OS error), not ``pass`` on partial output. A
    ``SystemExit`` isn't an ``Exception``, so the reader records no error for it; only a reader that ran to its end
    counts (bhn-emw8q)."""
    child = _FakeChild()
    monkeypatch.setattr(probe_module.subprocess, "Popen", lambda *_args, **_kwargs: child)
    monkeypatch.setattr(probe_module, "os", _FailingOs(failure))
    try:
        check = only(UvCheck(machine(tmp_path, UV_OK)))
    finally:
        child.close()
    assert (check.status, check.reason) == (U, reason)


@pytest.mark.parametrize(("timeout", "cap"), [(0, 1), (-1, 1), (1, 0), (float("nan"), 1)])
def test_a_limit_must_be_positive(timeout: float, cap: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        ProbeLimits(timeout, cap)


def test_uv_runs_its_probe_under_the_budget(tmp_path: Path) -> None:
    seen: list[tuple[list[str], ProbeLimits, dict[str, str]]] = []

    def record(command: Sequence[str], limits: ProbeLimits, environment: Mapping[str, str]) -> ProbeResult:
        seen.append((list(command), limits, dict(environment)))
        return ProbeResult(ProbeOutcome.done, 0, b"uv 0.9.7\n")

    environ = machine(tmp_path, UV_OK)
    assert only(UvCheck({**environ, "API_TOKEN": SECRET}, budget=SMALL, runner=record)).status is P
    assert seen == [
        (
            [str(tmp_path / "bin" / "uv"), "--version"],
            SMALL,
            {"PATH": environ["PATH"], "HOME": environ["HOME"]},
        )
    ]


def test_uv_runs_the_probe_it_declares(tmp_path: Path) -> None:
    """A source's smaller declared limit is the one its run uses: uv's version line is past a 10-byte cap."""

    class SmallUv(UvCheck):
        probe = Probe("uv", ("--version",), limits=ProbeLimits(timeout_s=30, max_output_bytes=10))

    seen: list[ProbeLimits] = []

    def record(command: Sequence[str], limits: ProbeLimits, environment: Mapping[str, str]) -> ProbeResult:
        seen.append(limits)
        return run_probe(command, limits, environment)

    check = only(SmallUv(machine(tmp_path, UV_OK), budget=ProbeLimits(60, 1024 * 1024), runner=record))
    assert seen == [ProbeLimits(timeout_s=30, max_output_bytes=10)]
    assert (check.status, facts_of(check)) == (U, {"code": "doctor.uv.probe_output"})
    assert only(UvCheck(machine(tmp_path, UV_OK), budget=ProbeLimits(60, 1024 * 1024))).status is P


def test_a_probe_gets_only_path_and_home() -> None:
    environ = {
        "PATH": f"/usr/bin{os.pathsep}rel{os.pathsep}{os.pathsep}/bin",
        "HOME": "/h",
        "API_TOKEN": SECRET,
    }
    environment = probe_environment(environ)
    assert environment == {"PATH": f"/usr/bin{os.pathsep}/bin", "HOME": "/h"}
    result = run_probe(["/usr/bin/env"], DEFAULT_PROBE_LIMITS, environment)
    names = {line.split("=", 1)[0] for line in result.output.decode().splitlines()}
    assert names == {"PATH", "HOME"}


def test_the_real_uv_passes_and_writes_nothing(tmp_path: Path) -> None:
    real = shutil.which("uv")
    if real is None:
        pytest.skip("uv isn't on PATH")
    environ = machine(tmp_path)
    (tmp_path / "bin" / "uv").symlink_to(os.path.realpath(real))
    before = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))
    check = only(UvCheck(environ))
    assert check.status is P, check
    assert sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*")) == before


# config


def test_config_without_findings_passes() -> None:
    check = only(ConfigCheck([]))
    assert (check.id, check.status, check.owner, check.required, check.facts) == (
        "config",
        P,
        "cli",
        True,
        None,
    )


def config_findings(tmp_path: Path, user_text: str) -> tuple[Finding, ...]:
    user = tmp_path / "user" / "benchhand.toml"
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text(user_text, encoding="utf-8")
    return load_config(ConfigPaths(user_file=user, project_file=None, home=tmp_path)).findings


def test_a_broken_config_file_is_a_failed_check_with_its_finding(tmp_path: Path) -> None:
    findings = config_findings(tmp_path, "[providers\n")
    check = only(ConfigCheck(findings))
    assert check.status is F
    assert facts_of(check)["code"] == "settings.parse_error"
    assert facts_of(check)["message"] == findings[0].message
    assert check.fix == "Correct the file the message names, then run benchhand doctor again."


def test_the_most_severe_finding_sets_the_status_and_every_finding_is_a_fact() -> None:
    def finding(code: str, severity: str) -> Finding:
        return Finding.model_validate(
            {"code": code, "severity": severity, "path": "benchhand.toml", "message": code}
        )

    check = only(ConfigCheck([finding("settings.a", "warning"), finding("settings.b", "error")]))
    assert check.status is F
    codes = [fact.value for fact in check.facts or [] if fact.name == "code"]
    assert codes == ["settings.b", "settings.a"]
    assert only(ConfigCheck([finding("settings.a", "warning")])).status is W


@pytest.mark.parametrize(
    "user_text",
    [
        f'[providers\napi_token = "{SECRET}"\n',
        f'[providers.timeouts]\n"solver/solve" = "{SECRET}"\n',
        f'api_token = "{SECRET}"\n',
        f'[providers]\nmanifests = "{SECRET}"\n',
        f'token = "{SECRET}\n',
    ],
)
def test_doctor_secret_absent(tmp_path: Path, template_product: dict[str, Any], user_text: str) -> None:
    """A secret seeded in a malformed config, and in the caller's environment, reaches no fact, reason or fix."""
    findings = config_findings(tmp_path, user_text)
    assert findings, "the seeded config must be malformed"
    environ = {**machine(tmp_path, UV_OK), "API_TOKEN": SECRET}
    sources = phase3_sources(
        environ=environ,
        config=ConfigCheck(findings),
        project_root=project_with(tmp_path, template_product, {**PROFILE, "fea": FEA_OFF}),
        freecad=freecad_for(environ),
    )
    report = DoctorService(sources, benchhand_version="1").run()
    config = next(check for check in report.checks if check.id == "config")
    assert config.status is F
    assert SECRET not in report.model_dump_json()


def resolved(
    tmp_path: Path, user: str | None = None, project: str | None = None, cli: dict[str, int] | None = None
) -> tuple[tuple[Finding, ...], ResolvedLimits]:
    """The loader's findings and the limits of the real registry, from the files given and ``cli`` (FR-072)."""
    home = tmp_path / "home"
    user_file = home / ".config" / "benchhand" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
    loaded = load_config(
        ConfigPaths(user_file=user_file, project_file=project_file, home=home),
        limit_paths=REGISTRY.key_paths(),
    )
    return loaded.findings, resolve_limits(loaded.layers, cli)


def test_config_lists_each_limit_off_its_default_with_its_source(tmp_path: Path) -> None:
    findings, limits = resolved(
        tmp_path,
        user="[audit]\nretention_days = 7\n",
        project="[jobs]\nmax_running_jobs = 2\n",
        cli={"chain.max_arguments_depth": 10},
    )
    check = only(ConfigCheck(findings, limits))
    assert check.status is P
    assert [(fact.name, fact.value) for fact in check.facts or []] == [
        ("audit.retention_days", "7 (user, ~/.config/benchhand/benchhand.toml)"),
        ("chain.max_arguments_depth", "10 (cli)"),
        ("jobs.max_running_jobs", "2 (project, benchhand.toml)"),
    ]


def test_config_with_no_files_passes_with_no_limit_facts(tmp_path: Path) -> None:
    findings, limits = resolved(tmp_path)
    check = only(ConfigCheck(findings, limits))
    assert (check.status, check.facts) == (P, None)


def test_config_fails_on_a_project_value_out_of_range_and_never_shows_it(tmp_path: Path) -> None:
    findings, limits = resolved(tmp_path, project="[jobs]\nmax_running_jobs = 987654321\n")
    check = only(ConfigCheck(findings, limits))
    assert check.status is F
    assert facts_of(check)["code"] == "settings.limit_out_of_range"
    assert facts_of(check)["path"] == "benchhand.toml"
    assert "987654321" not in check.model_dump_json()
    assert not any(fact.name == "jobs.max_running_jobs" for fact in check.facts or [])


def test_config_does_not_warn_when_a_project_value_raises_a_limit(tmp_path: Path) -> None:
    """FR-074 (ADR-0026): the project's file raises a limit over the user's value, with no
    ``settings.limit_project_raise`` warning; the bead's text for that warning is superseded."""
    findings, limits = resolved(
        tmp_path, user="[jobs]\nmax_running_jobs = 2\n", project="[jobs]\nmax_running_jobs = 64\n"
    )
    check = only(ConfigCheck(findings, limits))
    assert check.status is P
    assert facts_of(check) == {"jobs.max_running_jobs": "64 (project, benchhand.toml)"}


def test_config_lists_no_fact_when_a_higher_layer_restores_the_default(tmp_path: Path) -> None:
    """FR-076: the fact is for a value off its default, not for any value a file sets."""
    findings, limits = resolved(
        tmp_path, user="[jobs]\nmax_running_jobs = 2\n", project="[jobs]\nmax_running_jobs = 8\n"
    )
    check = only(ConfigCheck(findings, limits))
    assert (check.status, check.facts) == (P, None)


# fea.solver


def test_fea_without_a_project_is_skipped() -> None:
    check = only(FeaSolverCheck(None))
    assert (check.status, check.owner) == (S, "solver-provider")
    assert check.reason


def test_fea_off_is_skipped(tmp_path: Path, template_product: dict[str, Any]) -> None:
    check = only(FeaSolverCheck(project_with(tmp_path, template_product, {**PROFILE, "fea": FEA_OFF})))
    assert (check.status, check.reason) == (S, "The project's profile doesn't enable FEA.")


def test_fea_on_is_unknown_until_the_solver_provider_lands(
    tmp_path: Path, template_product: dict[str, Any]
) -> None:
    check = only(FeaSolverCheck(project_with(tmp_path, template_product, {**PROFILE, "fea": FEA_ON})))
    assert check.status is U
    assert check.reason and check.fix


def test_fea_on_names_the_tools_on_path_and_the_platforms_whose_bundled_tools_have_run(
    tmp_path: Path, template_product: dict[str, Any]
) -> None:
    """gmsh and CalculiX come from PATH or the FreeCAD install (bead bhn-u9dh5). The bundled tools have run on Linux
    aarch64 only, and ``benchhand setup`` isn't built, so the fix is the one a user can follow today: PATH."""
    check = only(FeaSolverCheck(project_with(tmp_path, template_product, {**PROFILE, "fea": FEA_ON})))
    assert check.reason == (
        "No check has asked gmsh and CalculiX to mesh or solve yet. FEA needs both: gmsh 4.15.0 or 5.0.0 and ccx "
        "2.23 or 2.24 on PATH, or the ones a managed FreeCAD 1.1.4 install (about 1 GB) carries. Those bundled tools "
        "have run on Linux aarch64 only, and not yet on Linux x86-64 or macOS arm64."
    )
    assert check.fix == "Put gmsh 4.15.0 or 5.0.0 and ccx 2.23 or 2.24 on PATH."


def test_a_product_without_a_profile_is_skipped(tmp_path: Path, template_product: dict[str, Any]) -> None:
    """FR-025: no profile enables FEA, so the check is skipped; the default FEA on is for a profile's fea."""
    root = project_with(tmp_path, template_product, None)
    product = yaml.safe_load((root / "design" / "product.yaml").read_text(encoding="utf-8"))
    assert product["flow"].get("profile") is None
    check = only(FeaSolverCheck(root))
    assert (check.status, check.reason) == (
        S,
        "The project's product.yaml has no profile, so no profile enables FEA.",
    )


def test_a_record_version_value_reaches_no_fact(tmp_path: Path, template_product: dict[str, Any]) -> None:
    """FR-065: the record service's message quotes the record_version it found; the check keeps the finding's
    code and location under the doctor's own message."""
    root = project_with(tmp_path, template_product, {**PROFILE, "fea": FEA_ON})
    product = tmp_path / "project" / "design" / "product.yaml"
    data = yaml.safe_load(product.read_text(encoding="utf-8"))
    product.write_text(yaml.safe_dump({**data, "record_version": SECRET}), encoding="utf-8")
    report = DoctorService([FeaSolverCheck(root)], benchhand_version="1").run()
    check = report.checks[0]
    assert SECRET not in report.model_dump_json()
    assert check.status is F
    assert [(fact.name, fact.value) for fact in check.facts or []] == [
        ("code", "record.version_unsupported"),
        ("message", "product.yaml's record_version isn't the one this release reads."),
        ("path", "design/product.yaml"),
        ("pointer", "/record_version"),
    ]
    assert SECRET not in json.dumps(report.model_dump(mode="json"))


def test_a_malformed_profile_fails_with_its_validation_finding(
    tmp_path: Path, template_product: dict[str, Any]
) -> None:
    check = only(
        FeaSolverCheck(project_with(tmp_path, template_product, {**PROFILE, "fea": {"enabled": SECRET}}))
    )
    assert check.status is F
    facts = [(fact.name, fact.value) for fact in check.facts or []]
    assert ("code", "record.schema") in facts
    assert ("path", "design/product.yaml") in facts
    assert ("pointer", "/flow/profile/fea/enabled") in facts
    assert SECRET not in check.model_dump_json()
    assert check.fix


def test_a_missing_product_fails_with_the_record_finding(tmp_path: Path) -> None:
    (tmp_path / "project" / "design").mkdir(parents=True)
    check = only(FeaSolverCheck(tmp_path / "project"))
    assert (check.status, facts_of(check)["code"]) == (F, "record.missing")


def test_a_v8_project_skips_because_its_files_hold_no_fea_setting(tmp_path: Path) -> None:
    """A v8 project has no design/ folder and no product.yaml (design-v8.7 §1), so nothing enables FEA yet."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    check = only(FeaSolverCheck(project))
    assert (check.status, check.reason) == (
        S,
        "The project's files have no FEA setting yet, so no profile enables FEA.",
    )


# git


def git_machine(tmp_path: Path, script: str | None) -> dict[str, str]:
    """``machine`` with ``git`` as ``script`` (a POSIX shell body) on its PATH when given."""
    environ = machine(tmp_path, UV_OK)
    if script is not None:
        git = tmp_path / "bin" / "git"
        git.write_text("#!/bin/sh\n" + textwrap.dedent(script), encoding="utf-8")
        git.chmod(0o755)
    return environ


def test_no_git_is_a_warning_with_the_runner_s_code_and_reason_not_installed(tmp_path: Path) -> None:
    check = only(GitCheck(git_machine(tmp_path, None)))
    assert (check.status, check.required) == (W, False)
    assert facts_of(check) == {"code": "git.unavailable", "reason": "not_installed"}
    assert check.fix and check.fix.startswith("Install git")


def test_a_missing_git_leaves_the_report_passing_because_the_check_is_optional(tmp_path: Path) -> None:
    environ = git_machine(tmp_path, None)
    report = DoctorService(
        [UvCheck(environ), GitCheck(environ), ConfigCheck(()), freecad_for(environ), ViewerCheck()],
        benchhand_version="1",
    ).run()
    assert [(check.id, check.status) for check in report.checks][:2] == [("uv", P), ("git", W)]
    assert report.status is DoctorStatus.pass_


def test_a_git_that_answers_its_version_passes_with_the_version_as_a_fact(tmp_path: Path) -> None:
    check = only(GitCheck(git_machine(tmp_path, 'echo "git version 2.45.0"\n')))
    assert (check.status, facts_of(check), check.fix) == (P, {"version": "2.45.0"}, None)


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        pytest.param("echo 'fatal: secret detail' >&2\nexit 7\n", "status 7", id="fails"),
        pytest.param("echo 'not git'\n", "unrecognised_output", id="unrecognised-output"),
        pytest.param("echo 'git version '\n", "unrecognised_output", id="empty-version"),
        pytest.param("printf 'git version '\n", "unrecognised_output", id="empty-version-no-newline"),
        pytest.param("echo 'git version (Apple Git-145)'\n", "unrecognised_output", id="no-version"),
        pytest.param("exec /bin/true\n", "unrecognised_output", id="no-output"),
    ],
)
def test_a_git_that_does_not_answer_its_version_warns_with_a_fixed_reason(
    tmp_path: Path, script: str, reason: str
) -> None:
    check = only(GitCheck(git_machine(tmp_path, script)))
    assert (check.status, facts_of(check)["reason"]) == (W, reason)
    assert "version" not in facts_of(check)
    assert "secret" not in repr(check)
    assert check.fix and check.fix.startswith("Reinstall git")


def test_a_git_that_names_a_platform_note_after_its_version_passes_with_the_version_alone(
    tmp_path: Path,
) -> None:
    check = only(GitCheck(git_machine(tmp_path, 'echo "git version 2.39.3 (Apple Git-145)"\n')))
    assert (check.status, facts_of(check)) == (P, {"version": "2.39.3"})


@pytest.mark.parametrize(
    ("script", "code"),
    [
        pytest.param("/usr/bin/yes\n", "doctor.git.probe_output", id="too-much-output"),
        pytest.param("/bin/sleep 60\n", "doctor.git.probe_timeout", id="no-answer"),
    ],
)
def test_a_git_that_passes_a_limit_is_unknown_with_the_doctor_probe_code(
    tmp_path: Path, script: str, code: str
) -> None:
    check = only(GitCheck(git_machine(tmp_path, script), budget=ProbeLimits(0.5, 1024)))
    assert (check.status, check.required, facts_of(check)) == (U, False, {"code": code})
    assert check.reason and check.fix and check.fix.startswith("Check that git --version")


@pytest.mark.parametrize("script", ["/usr/bin/yes\n", "/bin/sleep 60\n", "echo 'git version '\n"])
def test_a_git_that_gives_no_answer_leaves_the_report_passing_because_the_check_is_optional(
    tmp_path: Path, script: str
) -> None:
    environ = git_machine(tmp_path, script)
    report = DoctorService(
        [
            UvCheck(environ),
            GitCheck(environ, budget=ProbeLimits(0.5, 1024)),
            ConfigCheck(()),
            freecad_for(environ),
            ViewerCheck(),
        ],
        benchhand_version="1",
    ).run()
    assert report.checks[1].id == "git"
    assert report.status is DoctorStatus.pass_


# the viewer bundle (bhn-ph5oq, F9)


def test_the_viewer_check_passes_on_the_bundle_the_package_ships() -> None:
    check = only(ViewerCheck())
    assert (check.id, check.status, check.required, check.fix) == ("viewer.threejs", P, False, None)


def test_a_package_without_the_viewer_bundle_warns_with_a_reinstall_as_its_fix(tmp_path: Path) -> None:
    check = only(ViewerCheck(tmp_path / "viewer.js"))
    assert (check.status, check.required) == (W, False)
    assert check.fix == VIEWER_FIX
    assert "uv tool install --reinstall benchhand" in check.fix


@pytest.mark.parametrize("content", [b"", b"  \n", b"\xff"], ids=["empty", "blank", "not-utf8"])
def test_a_viewer_bundle_that_is_empty_or_not_utf8_warns_with_a_reinstall_as_its_fix(
    tmp_path: Path, content: bytes
) -> None:
    """The page reads ``viewer.js`` as UTF-8 and inlines it, so an empty or undecodable bundle can't give a viewer."""
    bundle = tmp_path / "viewer.js"
    bundle.write_bytes(content)
    check = only(ViewerCheck(bundle))
    assert (check.status, check.required, check.fix) == (W, False, VIEWER_FIX)


def test_a_viewer_bundle_that_is_not_a_regular_file_warns_without_being_read(tmp_path: Path) -> None:
    check = only(ViewerCheck(tmp_path))
    assert (check.status, check.required, check.fix) == (W, False, VIEWER_FIX)


def test_phase3_report_passes_on_a_host_with_uv_and_freecad_never_changes_it(tmp_path: Path) -> None:
    """With the Chromium placeholder gone (design-v8.7 §13; bhn-ph5oq, F4), no required check of a host with uv and
    no project is unknown, and the optional FreeCAD check that finds none leaves the report passing."""
    environ = machine(tmp_path, UV_OK)
    report = DoctorService(
        phase3_sources(
            environ=environ, config=ConfigCheck([]), project_root=None, freecad=freecad_for(environ)
        ),
        benchhand_version="1",
    ).run()
    assert [check.id for check in report.checks] == [
        "uv",
        "git",
        "config",
        "viewer.threejs",
        "freecad",
        "fea.solver",
    ]
    assert report.status is DoctorStatus.pass_
    optional_only = DoctorService(
        [UvCheck(environ), ConfigCheck(()), freecad_for(environ), ViewerCheck()], benchhand_version="1"
    ).run()
    assert optional_only.status is DoctorStatus.pass_


# every fix (SC-001)


def every_fix(tmp_path: Path, template: dict[str, Any]) -> dict[str, str]:
    """Each fix the sources can give, by the case that gives it."""
    scripts = {
        "uv.missing": None,
        "uv.broken": "exit 1\n",
        "uv.timeout": "/bin/sleep 60\n",
        "uv.output": "/usr/bin/yes\n",
    }
    fixes: dict[str, str] = {}
    for case, script in scripts.items():
        budget = SMALL if case == "uv.timeout" else ProbeLimits(30, 1024)
        check = only(UvCheck(machine(tmp_path / case, script), budget=budget))
        fixes[case] = check.fix or ""
    fixes["config"] = only(ConfigCheck(config_findings(tmp_path, "[providers\n"))).fix or ""
    fixes["fea.on"] = (
        only(FeaSolverCheck(project_with(tmp_path / "on", template, {**PROFILE, "fea": FEA_ON}))).fix or ""
    )
    malformed = project_with(tmp_path / "bad", template, {**PROFILE, "fea": {"enabled": "yes"}})
    fixes["fea.malformed"] = only(FeaSolverCheck(malformed)).fix or ""
    for source in [ViewerCheck(tmp_path / "no-viewer.js"), freecad_for(machine(tmp_path / "freecad"))]:
        fixes[source.id] = only(source).fix or ""
    return fixes


def test_every_fix_is_present_names_no_mise_and_missing_uv_names_setup(
    tmp_path: Path, template_product: dict[str, Any]
) -> None:
    fixes = every_fix(tmp_path, template_product)
    assert all(fixes.values()), fixes
    assert [case for case, fix in fixes.items() if "mise" in fix.lower()] == []
    assert "benchhand setup" in fixes["uv.missing"]


# the probe budget (security S6)


def test_probe_allowlist(
    tmp_path: Path, template_product: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each check is passive or runs its one named probe: only uv runs one, uv --version, and no check opens a
    network connection."""
    environ = machine(tmp_path, UV_OK)
    sources = phase3_sources(
        environ=environ,
        config=ConfigCheck([]),
        project_root=project_with(tmp_path, template_product, {**PROFILE, "fea": FEA_ON}),
        freecad=freecad_for(environ),
    )
    assert {source.id: source.probe for source in sources if source.probe is not None} == {
        "uv": UV_PROBE,
        "git": GIT_PROBE,
        "freecad": FREECAD_PROBE,
    }
    assert UV_PROBE == Probe("uv", ("--version",))
    assert GIT_PROBE == Probe("git", ("--version",), ProbeLimits(timeout_s=5, max_output_bytes=4096))

    started: list[list[str]] = []
    real_popen = subprocess.Popen

    def recording_popen(args: Sequence[str], *rest: Any, **kwargs: Any) -> Any:
        started.append(list(args))
        return real_popen(args, *rest, **kwargs)

    network: list[str] = []

    def refuse(name: str) -> Any:
        def refused(*args: Any, **kwargs: Any) -> Any:
            network.append(name)
            raise OSError(errno.ENETUNREACH, "no network in this test")

        return refused

    monkeypatch.setattr(probe_module.subprocess, "Popen", recording_popen)
    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, refuse(name))
    monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", refuse("getaddrinfo"))

    report = DoctorService(sources, benchhand_version="1").run()
    assert started == [[str(tmp_path / "bin" / "uv"), "--version"]]
    assert network == []
    assert next(check for check in report.checks if check.id == "uv").status is P


def test_running_the_sources_imports_no_new_package(tmp_path: Path, template_product: dict[str, Any]) -> None:
    """No provider code reaches core: running every source loads no package that importing them hadn't."""
    root = project_with(tmp_path, template_product, {**PROFILE, "fea": FEA_ON})
    script = textwrap.dedent(
        """
        import json, sys
        from pathlib import Path
        from benchhand_core.env import ConfigCheck, DoctorService, FreeCADCheck, phase3_sources
        from benchhand_core.freecad.host import Host
        environ, root = json.loads(sys.argv[1]), Path(sys.argv[2])
        home = Path(environ["HOME"])
        host = Host("linux", "x86_64", home, environ, home / "data")
        sources = phase3_sources(
            environ=environ, config=ConfigCheck([]), project_root=root, freecad=FreeCADCheck(host)
        )
        before = {name.split(".")[0] for name in sys.modules}
        DoctorService(sources, benchhand_version="1").run()
        after = {name.split(".")[0] for name in sys.modules}
        print(json.dumps(sorted(after - before - set(sys.stdlib_module_names))))
        """
    )
    environ = json.dumps(machine(tmp_path, UV_OK))
    done = subprocess.run(
        [sys.executable, "-c", script, environ, str(root)], capture_output=True, text=True, check=True
    )
    assert json.loads(done.stdout) == []


# the provider checks over spec 010's real host (bhn-grp9; FR-019, FR-036)

UV_MISSING_FIX = (
    "Install uv with its official installer or your system's package manager, then run benchhand setup."
)
MANIFEST_INVALID_FIX = "fix the manifest so it matches the provider/manifest schema"
COLLISION_FIX = "rename the provider in its manifest, or remove all but one source"
UNAUTHORIZED_FIX = "add the location to providers.manifests in the user's benchhand.toml"


@pytest.fixture
def nothing_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider spawn, an environment build and a pinned-file download fail the test that reaches them."""

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a provider was started, or an environment built or downloaded")

    monkeypatch.setattr(SupervisedProcess, "__init__", forbidden)
    for method in ("build", "resolve", "build_resolved"):
        monkeypatch.setattr(EnvironmentBuilder, method, forbidden)
    monkeypatch.setattr(builder_module, "download_pinned", forbidden)


def provider_report(tmp_path: Path, live: Session) -> Any:
    """The doctor report over the provider checks of ``live``'s host and a passing ``uv``."""
    sources = phase3_sources(
        environ=machine(tmp_path, UV_OK),
        config=ConfigCheck([]),
        project_root=None,
        freecad=freecad_for(machine(tmp_path, UV_OK)),
        providers=provider_checks(live.host, frozenset()),
    )
    return DoctorService(sources, benchhand_version="1").run()


def by_id(report: Any) -> dict[str, DoctorCheck]:
    return {check.id: check for check in report.checks}


def warm_up(live: Session) -> None:
    assert live.warmer.start(live.host.discover()).ended.wait(120)


@pytest.mark.usefixtures("nothing_runs")
def test_doctor_manifest_checks_validate_without_starting_a_provider(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(
        tmp_path,
        wheels,
        fake_uv,
        {"alpha": SYSTEM, "beta": UV_ENVIRONMENT},
        raw={"broken": "name = \n"},
    )
    report = provider_report(tmp_path, live)
    checks = by_id(report)
    assert [check.id for check in report.checks if check.id.startswith("provider.")] == [
        "provider.manifests",
        "provider.manifest.alpha",
        "provider.manifest.beta",
        "provider.environment.alpha",
        "provider.environment.beta",
    ]
    assert checks["provider.manifest.alpha"].status is P
    assert checks["provider.manifest.beta"].status is P
    assert facts_of(checks["provider.manifest.beta"]) == {
        "version": "1.0.0",
        "source": "settings",
        "kinds": "solver",
        "hooks": "solver/solve",
        "needs": "none",
    }
    broken = checks["provider.manifests"]
    assert (broken.status, broken.required, broken.fix) == (F, True, MANIFEST_INVALID_FIX)
    assert facts_of(broken)["code"] == "infra.provider.manifest_invalid"
    assert fake_uv.commands() == []
    live.host.close()


def test_doctor_environment_check_passes_after_a_build_and_fails_after_a_failed_one(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    before = by_id(provider_report(tmp_path, live))["provider.environment.beta"]
    warm_up(live)
    after = by_id(provider_report(tmp_path, live))["provider.environment.beta"]
    live.host.close()
    assert before.warm is not None and after.warm is not None
    assert (before.status, before.warm.state.value) == (U, "missing")
    assert (
        before.fix
        == "Run benchhand doctor --warm, which builds the environment of beta and reports its state, or benchhand "
        "setup, which plans that build for your review."
    )
    assert (after.status, after.fix, after.reason) == (P, None, None)
    assert (after.warm.state.value, facts_of(after)) == (
        "finished",
        {"warm_up": "finished", "availability": "ready"},
    )


def test_doctor_environment_check_fails_with_its_own_fix_after_a_failed_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_FAIL="pip sync")
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    warm_up(live)
    report = provider_report(tmp_path, live)
    live.host.close()
    check = by_id(report)["provider.environment.beta"]
    assert (check.status, check.required) == (F, True)
    assert check.reason == "The last build of the environment failed."
    assert facts_of(check)["code"] == "infra.provider.environment_failed"
    assert check.fix == (
        "Read the finding of the failed build of beta, correct what it names, then run benchhand doctor --warm to build "
        "the environment of beta again."
    )
    assert report.status is DoctorStatus.fail


def test_doctor_failures_name_different_fixes(tmp_path: Path, wheels: Path, fake_uv: FakeUv) -> None:
    """FR-036: uv, a manifest and an environment each fail with an action of their own."""
    fake_uv.set(FAKE_UV_FAIL="pip sync")
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT}, raw={"broken": "name = \n"})
    warm_up(live)
    sources = phase3_sources(
        environ=machine(tmp_path, None),
        config=ConfigCheck([]),
        project_root=None,
        freecad=freecad_for(machine(tmp_path, None)),
        providers=provider_checks(live.host, frozenset()),
    )
    checks = by_id(DoctorService(sources, benchhand_version="1").run())
    live.host.close()
    fixes = [checks[name].fix for name in ("uv", "provider.manifests", "provider.environment.beta")]
    assert fixes == [
        UV_MISSING_FIX,
        MANIFEST_INVALID_FIX,
        "Read the finding of the failed build of beta, correct what it names, then run benchhand doctor --warm to build "
        "the environment of beta again.",
    ]
    assert [checks[name].status for name in ("uv", "provider.manifests", "provider.environment.beta")] == [
        F,
        F,
        F,
    ]


CLI_ENTRY = '\n[[cli]]\nname = "probe"\nsummary = "Checks the provider"\naccess = "read"\n'


@dataclass
class Sorting:
    """A provider view over ``host`` whose runnable providers also carry ``extra`` findings, so a test can put a
    finding of another severity beside the ones discovery gave."""

    host: Any
    extra: tuple[Finding, ...]

    def inspect(self) -> Any:
        found = self.host.inspect()
        providers = tuple(
            dataclasses.replace(p, findings=(*p.findings, *self.extra)) for p in found.providers
        )
        return dataclasses.replace(found, providers=providers)

    def check_inputs(self) -> Any:
        return self.host.check_inputs()

    def check_locks(self, names: Any) -> Any:
        return self.host.check_locks(names)


def test_doctor_manifest_check_keeps_the_reserved_name_facts_and_action_beside_a_more_severe_finding(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """FR-053 and FR-065: the reserved-name finding's explanation, the manifest's safe label and the rename action
    are facts of the check, and the most severe finding still decides its status and its one fix."""
    live = session(tmp_path, wheels, fake_uv, {}, raw={"doctor": manifest_text("doctor") + CLI_ENTRY})
    error = Finding.model_validate(
        {
            "code": "infra.provider.manifest_invalid",
            "severity": "error",
            "message": "bad",
            "subject": "doctor",
            "action": "fix it",
        }
    )
    [source] = [
        each
        for each in provider_checks(Sorting(live.host, (error,)), frozenset({"doctor"}))
        if each.id == "provider.manifest.doctor"
    ]
    [check] = source.run()
    live.host.close()

    assert (check.status, check.fix) == (F, "fix it")  # the error sorts first and decides
    facts = [(fact.name, fact.value) for fact in check.facts or []]
    assert ("code", "cli.provider_name_reserved") in facts
    assert (
        "action",
        "rename the provider doctor in its manifest; `benchhand doctor` stays the core command",
    ) in facts
    message = next(value for name, value in facts if name == "message" and "core command" in value)
    assert "doctor" in message
    labels = {value for name, value in facts if name == "location"}
    assert len(labels) == 1 and str(tmp_path) not in labels.pop()


def test_doctor_a_name_collision_fails_the_refused_manifest_with_the_collision_fix(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(tmp_path, wheels, fake_uv, {"alpha": SYSTEM}, raw={"twin": manifest_text("alpha")})
    checks = by_id(provider_report(tmp_path, live))
    live.host.close()
    manifest = checks["provider.manifest.alpha"]
    assert (manifest.status, manifest.fix) == (F, COLLISION_FIX)
    assert manifest.reason == "A name collision refused the manifest, so the provider isn't used."
    assert facts_of(manifest) == {"code": "provider.name_collision"}
    environment = checks["provider.environment.alpha"]
    assert (environment.status, environment.reason) == (
        S,
        "The provider isn't used (a name collision refused it), so nothing builds its environment.",
    )


def test_doctor_an_unselected_provider_is_skipped_with_the_selection_fix(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(tmp_path, wheels, fake_uv, {"alpha": SYSTEM, "beta": UV_ENVIRONMENT}, select=("alpha",))
    checks = by_id(provider_report(tmp_path, live))
    live.host.close()
    manifest = checks["provider.manifest.beta"]
    assert (manifest.status, manifest.reason, manifest.fix) == (
        S,
        "providers.select doesn't name the provider, so it stays inert.",
        "add beta to providers.select in the project's benchhand.toml",
    )
    assert checks["provider.environment.beta"].status is S
    assert checks["provider.manifest.alpha"].status is P


@pytest.mark.usefixtures("nothing_runs")
def test_doctor_an_unselected_provider_keeps_its_manifest_facts_and_its_status(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    declared = (
        manifest_text("beta")
        .replace('kinds = ["solver"]', 'kinds = ["solver", "kernel"]')
        .replace('id = "solve"', 'id = "solve"\n\n[[hooks]]\nkind = "kernel"\nid = "build"')
        .replace("freecad = false", "freecad = true")
        .replace("network = false", "network = true")
    )
    live = session(tmp_path, wheels, fake_uv, {"alpha": SYSTEM}, raw={"beta": declared}, select=("alpha",))
    manifest = by_id(provider_report(tmp_path, live))["provider.manifest.beta"]
    live.host.close()
    assert manifest.status is S
    assert manifest.reason == "providers.select doesn't name the provider, so it stays inert."
    assert [(fact.name, fact.value) for fact in manifest.facts or []] == [
        ("kinds", "solver, kernel"),
        ("hooks", "solver/solve, kernel/build"),
        ("needs", "freecad, network"),
    ]  # in this order, each once (spec 010 FR-045)
    assert fake_uv.commands() == []


def test_doctor_a_location_only_the_project_names_warns_with_the_inspections_fix(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": SYSTEM}, project_listing=("evil/benchhand-provider.toml",)
    )
    check = by_id(provider_report(tmp_path, live))["provider.manifests"]
    live.host.close()
    assert (check.status, check.fix) == (W, UNAUTHORIZED_FIX)
    assert facts_of(check) == {"location": "evil/benchhand-provider.toml", "reason": "project-only"}


def test_doctor_a_system_provider_has_no_environment_to_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(tmp_path, wheels, fake_uv, {"alpha": SYSTEM})
    report = provider_report(tmp_path, live)
    live.host.close()
    check = by_id(report)["provider.environment.alpha"]
    assert (check.status, check.reason) == (S, "A system provider has no environment to build.")


def inspected_as(live: Session, environment: EnvironmentState) -> Any:
    """``live``'s host, its only provider's environment state replaced in what it inspects."""
    inspection = live.host.inspect()
    (entry,) = inspection.providers
    replaced = dataclasses.replace(
        inspection, providers=(dataclasses.replace(entry, environment=environment),)
    )
    return SimpleNamespace(
        inspect=lambda: replaced, check_inputs=live.host.check_inputs, check_locks=live.host.check_locks
    )


def test_doctor_environment_check_does_not_pass_a_built_environment_whose_lock_the_host_refuses(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """PR #1549 review, P0: ``check_inputs`` leaves locks to the build, so a cached ``ready`` state passed after the
    lock was removed or edited, though a build of the environment is refused."""
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    inspect = inspected_as(live, EnvironmentState("beta", "finished", "ready"))
    live.host.close()
    refusal = host_failure("environment_failed", "a lock changed")
    inspect.check_locks = lambda names: refusal if tuple(names) == ("beta",) else None
    check = only(ProviderEnvironmentCheck("beta", "beta", inspect))
    assert (check.status, check.required) == (F, True)
    assert "lock" in (check.reason or "")
    assert check.fix == (
        "Restore the original lock the provider's manifest names. If the change is intended, update the lock's "
        "sha256 in the provider's manifest to the new lock's digest, restart benchhand to pick up the manifest, "
        "then run benchhand doctor again."
    )
    assert facts_of(check)["code"] == refusal.code
    inspect.check_locks = lambda names: None
    assert only(ProviderEnvironmentCheck("beta", "beta", inspect)).status == P


@pytest.mark.parametrize("warm_up", ["missing", "stopped"])
def test_doctor_environment_fix_of_a_provider_built_at_its_start_is_not_the_warm_up(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warm_up: Literal["missing", "stopped"]
) -> None:
    """PR #1549 review, P1: ``doctor --warm`` builds nothing for a FreeCAD provider with a ``warm_gap``, which the host
    builds when the provider starts, so its fix names no command that can't build it."""
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    inspection = live.host.inspect()
    (entry,) = inspection.providers
    gapped = dataclasses.replace(
        entry,
        warm_gap="the warm-up builds no freecad environment",
        environment=EnvironmentState("beta", warm_up, "unavailable"),
    )
    inspect: Any = SimpleNamespace(
        inspect=lambda: dataclasses.replace(inspection, providers=(gapped,)),
        check_inputs=live.host.check_inputs,
        check_locks=live.host.check_locks,
    )
    live.host.close()
    check = only(ProviderEnvironmentCheck("beta", "beta", inspect))
    assert check.status in {U, F}
    assert check.fix is not None
    assert "builds nothing for it" in check.fix
    assert not check.fix.startswith("Run benchhand doctor --warm")
    assert check.reason == (
        "The environment of this provider is built when it starts, under the FreeCAD found then, and the warm-up "
        "builds nothing for it, so the host can't tell whether it is built yet."
    )


@pytest.mark.parametrize(
    ("environment", "status", "reason"),
    [
        (
            EnvironmentState("beta", "running", "unavailable", "Downloading synthpkg"),
            U,
            "The environment is being built.",
        ),
        (
            EnvironmentState("beta", "stopped", "unavailable"),
            F,
            "The warm-up ended and left no finished environment.",
        ),
        (
            EnvironmentState("beta", "finished", "prebuilt"),
            P,
            None,
        ),
    ],
    ids=["running", "stopped", "prebuilt"],
)
def test_doctor_environment_states_the_warmer_can_report(  # noqa: PLR0913 - the session's fixtures and one case
    tmp_path: Path,
    wheels: Path,
    fake_uv: FakeUv,
    environment: EnvironmentState,
    status: CheckStatus,
    reason: str | None,
) -> None:
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    inspect = inspected_as(live, environment)
    live.host.close()
    check = only(ProviderEnvironmentCheck("beta", "beta", inspect))
    assert (check.status, check.reason) == (status, reason)
    assert check.warm == WarmState(state=WarmUpValue(environment.warm_up), progress=environment.progress)


# --- r1 P1: a settings or manifest edit after discovery fails every provider check, never a pass -----------------

PROVIDER_CHECKS = (
    "provider.manifests",
    "provider.manifest.alpha",
    "provider.manifest.beta",
    "provider.environment.alpha",
    "provider.environment.beta",
)
CHANGED = "infra.provider.manifest_changed"
CHANGED_FIX = (
    "Restart benchhand to pick up the changed settings or manifests, then run benchhand doctor again."
)


def edit_manifest(live: Session) -> None:
    (live.user / "beta" / "benchhand-provider.toml").write_text(
        manifest_text("beta", UV_ENVIRONMENT).replace('version = "1.0.0"', 'version = "1.0.1"')
    )


@pytest.mark.parametrize(
    "edit", [edit_manifest, lambda live: select(live, "alpha")], ids=["manifest edited", "selection edited"]
)
def test_doctor_an_edit_after_discovery_fails_each_provider_check_with_manifest_changed(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, edit: Any
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": SYSTEM, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    warm_up(live)
    before = by_id(provider_report(tmp_path, live))
    assert [before[name].status for name in PROVIDER_CHECKS] == [P, P, P, S, P]
    built = fake_uv.commands()

    edit(live)
    report = provider_report(tmp_path, live)
    live.host.close()

    checks = by_id(report)
    for name in PROVIDER_CHECKS:
        check = checks[name]
        assert (check.status, check.fix, facts_of(check)) == (F, CHANGED_FIX, {"code": CHANGED}), name
        assert check.reason and "changed since the host discovered" in check.reason
    assert report.status is DoctorStatus.fail
    assert fake_uv.commands() == built


# --- r2 P1: a settings or manifest link switched to another file fails every provider check, never a pass --------


def switch_manifest(live: Session) -> None:
    switch_link(
        live.user / "beta" / "benchhand-provider.toml",
        manifest_text("beta", UV_ENVIRONMENT).replace('version = "1.0.0"', 'version = "1.0.1"'),
    )


def switch_settings(live: Session) -> None:
    listing = live.user / "benchhand.toml"
    switch_link(listing, selected(listing.read_text(), "alpha"))


@pytest.mark.parametrize(
    "switch", [switch_manifest, switch_settings], ids=["manifest link switched", "settings link switched"]
)
def test_doctor_a_link_switched_after_discovery_fails_each_provider_check_with_manifest_changed(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, switch: Any
) -> None:
    # The old targets stay as discovery read them, so only the link shows the change.
    live = session(
        tmp_path,
        wheels,
        fake_uv,
        {"alpha": SYSTEM, "beta": UV_ENVIRONMENT},
        select=("alpha", "beta"),
        linked=True,
    )
    warm_up(live)
    before = by_id(provider_report(tmp_path, live))
    assert [before[name].status for name in PROVIDER_CHECKS] == [P, P, P, S, P]

    switch(live)
    failure = live.host.check_inputs()
    report = provider_report(tmp_path, live)
    live.host.close()

    assert failure is not None
    assert failure.code == CHANGED
    assert "leads to another file than the one discovery read" in failure.message
    checks = by_id(report)
    for name in PROVIDER_CHECKS:
        assert (checks[name].status, facts_of(checks[name])) == (F, {"code": CHANGED}), name
    assert report.status is DoctorStatus.fail


def test_places_makes_every_absolute_path_in_a_message_safe(tmp_path: Path) -> None:
    """FR-065: the last line of defence of a message fact. Each absolute path in a message is shown as a location
    is: project-relative under the project, ``~/…`` under the home folder, else the file's name alone; a relative
    path and a ``~/…`` one are kept."""
    home = tmp_path / "home"
    project = home / "work" / "project"
    places = Places(project, home)
    message = (
        f"used by built-in dup, providers.manifests {home}/pins/dup/benchhand-provider.toml, "
        f"{project}/design/a.toml and /opt/x/b.toml: keep pin/c.toml and ~/d.toml"
    )
    assert places.text(message) == (
        "used by built-in dup, providers.manifests ~/pins/dup/benchhand-provider.toml, "
        "design/a.toml and b.toml: keep pin/c.toml and ~/d.toml"
    )
    assert str(tmp_path) not in places.text(message)


# freecad (FR-028, FR-029, FR-035; ledger 009-Q4)

_TOML_ENTRY = """
[[versions]]
version = "{version}"
status = "{status}"
release_url = "https://example.com/{version}"
checksums_url = "https://example.com/{version}/"

[[versions.platforms]]
name = "linux-x86_64"
kind = "appimage"
url = "https://example.com/{version}/a.AppImage"
sha256 = "{sha}"
"""


def versions_of(**statuses: str) -> VersionList:
    """A supported-versions list with one entry per ``<major>_<minor>_<patch>=<status>`` argument."""
    text = "".join(
        _TOML_ENTRY.format(version=name.replace("_", "."), status=status, sha="ab" * 32)
        for name, status in statuses.items()
    )
    listed = read_versions(text.encode("utf-8"))
    assert listed.findings == ()
    return listed


LISTED = versions_of(
    **{"1_2_0": "supported", "1_1_4": "supported", "1_0_0": "deprecated", "0_21_2": "removed"}
)
SUPPORTED_FACT = "1.2.0, 1.1.4"
SETUP = "benchhand setup"


@dataclass
class FakeLookup:
    """Spec 28's lookup, answering ``result`` (or raising ``error``) and recording what the check asked."""

    result: Any = None
    error: BaseException | None = None
    asked: list[tuple[Host, VersionList, bool]] = field(default_factory=list)
    probes: list[ProbeLimits | None] = field(default_factory=list)

    def __call__(
        self, host: Host, *, versions: VersionList, allow_unsupported: bool, probe: ProbeLimits | None = None
    ) -> Any:
        self.asked.append((host, versions, allow_unsupported))
        self.probes.append(probe)
        if self.error is not None:
            raise self.error
        return self.result


def freecad_report(tmp_path: Path, lookup: FakeLookup, *, allow_unsupported: bool = False) -> Any:
    """The report of a passing required check and the FreeCAD check over ``lookup``: whatever the FreeCAD check
    says, the report must be free to pass."""
    environ = machine(tmp_path)
    check = FreeCADCheck(
        fixture_host(environ), versions=LISTED, find=lookup, allow_unsupported=allow_unsupported
    )
    return DoctorService([Source("uv"), check], benchhand_version="1").run(), check


def candidate(tmp_path: Path, version: str | None) -> Candidate:
    return Candidate(
        tmp_path / "home" / ".local" / "bin" / "freecadcmd", FreecadLookupSource.appimage, version
    )


@pytest.mark.parametrize(
    ("case", "status", "results_unknown"),
    [
        ("unbuilt", U, False),
        ("absent", W, False),
        ("removed", F, False),
        ("unlisted", F, False),
        ("unlisted-allowed", U, True),
        ("deprecated", W, False),
        ("supported", P, False),
    ],
)
def test_freecad_cases(tmp_path: Path, case: str, status: CheckStatus, results_unknown: bool) -> None:
    """One case per FR-028 case, in its order. The check isn't required, so the report passes in every one."""
    path = tmp_path / "home" / ".local" / "bin" / "freecadcmd"
    source = FreecadLookupSource.appimage
    answers: dict[str, Any] = {
        "unbuilt": FakeLookup(error=NotImplementedError("the lookup isn't built")),
        "absent": FakeLookup(Absent((), "run `benchhand setup`")),
        "removed": FakeLookup(Refused(candidate(tmp_path, "0.21.2"), "removed", (), "x")),
        "unlisted": FakeLookup(Refused(candidate(tmp_path, "9.9.9"), "unlisted", (), "x")),
        "unlisted-allowed": FakeLookup(Selected(path, source, "9.9.9", FreecadListedStatus.unlisted)),
        "deprecated": FakeLookup(Selected(path, source, "1.0.0", FreecadListedStatus.deprecated)),
        "supported": FakeLookup(Selected(path, source, "1.2.0", FreecadListedStatus.supported)),
    }
    lookup = answers[case]
    report, _ = freecad_report(tmp_path, lookup, allow_unsupported=case == "unlisted-allowed")
    check = next(item for item in report.checks if item.id == "freecad")
    assert (check.status, check.required) == (status, False)
    assert report.status is DoctorStatus.pass_
    assert report.results_unknown is results_unknown
    if case == "unbuilt":
        assert check.reason == "The check could not run (NotImplementedError)."
        assert (check.fix or "").startswith("Run benchhand doctor again")
        return
    assert [asked[2] for asked in lookup.asked] == [case == "unlisted-allowed"]
    facts = facts_of(check)
    if case == "absent":
        assert SETUP in (check.fix or "")
        assert (
            check.reason == "No supported FreeCAD was found, so drawings, assemblies and FEA are unavailable."
        )
        assert facts == {"supported": SUPPORTED_FACT}
        return
    assert facts["location"] == "~/.local/bin/freecadcmd"
    assert facts["supported"] == SUPPORTED_FACT
    if case in ("removed", "unlisted"):
        assert "supported: 1.2.0, 1.1.4" in (check.fix or "")
        assert "download the managed FreeCAD" in (check.fix or "")
        assert facts["version"] == ("0.21.2" if case == "removed" else "9.9.9")
    elif case == "unlisted-allowed":
        assert "UNKNOWN" in (check.reason or "")
        assert facts["version"] == "9.9.9"
    elif case == "deprecated":
        assert SETUP in (check.fix or "") and SUPPORTED_FACT in (check.fix or "")
        assert facts["version"] == "1.0.0"
    else:
        assert (check.reason, check.fix, facts["version"]) == (None, None, "1.2.0")


def test_freecad_check_is_unknown_when_its_supported_list_is_refused(tmp_path: Path) -> None:
    """An unreadable list judges nothing: the lookup would say absent, which the check must not turn into a warn."""
    broken = read_versions(b"not = [toml")
    assert broken.versions is None
    lookup = FakeLookup(Absent((), "reinstall benchhand"))
    check = only(FreeCADCheck(fixture_host(machine(tmp_path)), versions=broken, find=lookup))
    assert (check.status, check.reason) == (U, "The supported FreeCAD list can't be read.")
    assert lookup.asked == []


def test_freecad_check_names_a_freecadcmd_that_cannot_be_used_as_a_failure(tmp_path: Path) -> None:
    """A FREECADCMD that names nothing is refused with no fallback: setup can't fix it, so it isn't the warn of no
    FreeCAD. The lookup is spec 28's real one."""
    environ = {**machine(tmp_path), "FREECADCMD": str(tmp_path / "missing" / "freecadcmd")}
    check = only(FreeCADCheck(fixture_host(environ), versions=LISTED))
    assert check.status is F
    assert "supported: 1.2.0, 1.1.4" in (check.fix or "")
    assert facts_of(check)["location"] == str(tmp_path / "missing" / "freecadcmd")


def test_freecad_check_uses_spec28_lookup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec 28's real lookup on a fixture machine with no FreeCAD gives the warn that names ``benchhand setup``
    (the port of test_preflight.py:554 under ledger 009-Q4). It starts no process and opens no connection."""
    environ = machine(tmp_path)
    started: list[list[str]] = []
    network: list[str] = []
    real_popen = subprocess.Popen

    def recording_popen(args: Sequence[str], *rest: Any, **kwargs: Any) -> Any:
        started.append(list(args))
        return real_popen(args, *rest, **kwargs)

    def refuse(name: str) -> Any:
        def refused(*args: Any, **kwargs: Any) -> Any:
            network.append(name)
            raise OSError(errno.ENETUNREACH, "no network in this test")

        return refused

    monkeypatch.setattr(probe_module.subprocess, "Popen", recording_popen)
    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, refuse(name))
    monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", refuse("getaddrinfo"))

    report = DoctorService([Source("uv"), FreeCADCheck(fixture_host(environ))], benchhand_version="1").run()

    check = next(item for item in report.checks if item.id == "freecad")
    assert check.status is W
    assert SETUP in (check.fix or "")
    assert "drawings, assemblies and FEA" in (check.reason or "")
    assert report.status is DoctorStatus.pass_
    assert (started, network) == ([], [])


def test_freecad_check_over_a_real_install_reports_its_version_and_location(tmp_path: Path) -> None:
    environ = machine(tmp_path)
    command = tmp_path / "home" / ".local" / "bin" / "freecadcmd"
    command.parent.mkdir(parents=True)
    # Like the real one, the stand-in answers only exactly ``--version``: any other argument list is exit 2.
    command.write_text(
        '#!/bin/sh\n[ "$#" = 1 ] && [ "$1" = "--version" ] || exit 2\necho \'FreeCAD 1.2.0, Libs: 1.2.0R39000\'\n',
        encoding="utf-8",
    )
    command.chmod(0o755)
    check = only(FreeCADCheck(fixture_host(environ), versions=LISTED))
    assert check.status is P
    assert facts_of(check) == {
        "version": "1.2.0",
        "location": "~/.local/bin/freecadcmd",
        "supported": SUPPORTED_FACT,
    }


def test_freecad_check_stamp(tmp_path: Path) -> None:
    """FR-058, M2: the call's stamp lists spec 28's supported-versions list under the ``package`` root, by the
    digest of the bytes the check judged."""
    import benchhand_core

    package = Path(benchhand_core.__file__).parent
    context = CallContext(
        project_root=None,
        session_id="session",
        call_id="call-1",
        benchhand_version="1",
        surface=Surface.cli,
        package_roots=(package,),
    )
    call = CallState(descriptor=None, context=context)
    only(FreeCADCheck(fixture_host(machine(tmp_path)), report=call.report))

    stamp = ProvenanceStep({}).stamp(call)

    expected = hashlib.sha256((package / "freecad" / "freecad-versions.toml").read_bytes()).hexdigest()
    assert [(item.root and item.root.value, item.path, item.sha256) for item in stamp.root.inputs] == [
        ("package", "freecad/freecad-versions.toml", expected)
    ]


def freecad_script(tmp_path: Path, body: str) -> dict[str, str]:
    """A machine whose only FreeCAD is ``~/.local/bin/freecadcmd``, a Python script of ``body``."""
    environ = machine(tmp_path)
    command = tmp_path / "home" / ".local" / "bin" / "freecadcmd"
    command.parent.mkdir(parents=True)
    command.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    command.chmod(0o755)
    return environ


def test_freecad_check_gives_the_lookup_the_fixed_probe_budget(tmp_path: Path) -> None:
    """FR-066: the version read gets 5 seconds and 64 KiB, not the lookup's 15 s default."""
    lookup = FakeLookup(Absent((), "run `benchhand setup`"))
    only(FreeCADCheck(fixture_host(machine(tmp_path)), versions=LISTED, find=lookup))
    assert lookup.probes == [ProbeLimits(timeout_s=5.0, max_output_bytes=65_536)]


def test_freecad_check_keeps_a_smaller_probe_a_check_declares(tmp_path: Path) -> None:
    lookup = FakeLookup(Absent((), "run `benchhand setup`"))
    check = FreeCADCheck(fixture_host(machine(tmp_path)), versions=LISTED, find=lookup)
    check.probe = Probe("freecadcmd", ("--version",), ProbeLimits(timeout_s=2.0, max_output_bytes=1024))
    only(check)
    assert lookup.probes == [ProbeLimits(timeout_s=2.0, max_output_bytes=1024)]


def test_freecad_version_read_past_its_time_limit_is_unknown_with_its_code(tmp_path: Path) -> None:
    """FR-066: a timeout is ``unknown`` with ``doctor.freecad.probe_timeout``, not the fail of a FreeCAD with no
    version. The check declares 0.5 s so the test doesn't wait the fixed 5 s."""
    environ = freecad_script(tmp_path, "import time\ntime.sleep(60)\n")
    check = FreeCADCheck(fixture_host(environ), versions=LISTED)
    check.probe = Probe("freecadcmd", ("--version",), ProbeLimits(timeout_s=0.5, max_output_bytes=65_536))
    report = DoctorService([Source("uv"), check], benchhand_version="1").run()
    found = next(item for item in report.checks if item.id == "freecad")
    assert (found.status, found.reason) == (
        U,
        "FreeCAD's --version didn't end within the probe's time limit.",
    )
    assert facts_of(found)["code"] == "doctor.freecad.probe_timeout"
    assert facts_of(found)["location"] == "~/.local/bin/freecadcmd"
    assert report.status is DoctorStatus.pass_
    assert report.results_unknown is False


def test_freecad_version_read_past_its_output_cap_is_unknown_with_its_code(tmp_path: Path) -> None:
    environ = freecad_script(tmp_path, "import sys\nsys.stdout.write('x' * 70000)\n")
    found = only(FreeCADCheck(fixture_host(environ), versions=LISTED))
    assert (found.status, found.reason) == (U, "FreeCAD's --version wrote more than the probe's output cap.")
    assert facts_of(found)["code"] == "doctor.freecad.probe_output"


def test_freecad_version_read_past_a_limit_under_allow_unsupported_is_unknown_and_its_results_unknown(
    tmp_path: Path,
) -> None:
    environ = freecad_script(tmp_path, "import sys\nsys.stdout.write('x' * 70000)\n")
    check = FreeCADCheck(fixture_host(environ), versions=LISTED, allow_unsupported=True)
    report = DoctorService([Source("uv"), check], benchhand_version="1").run()
    found = next(item for item in report.checks if item.id == "freecad")
    assert (found.status, facts_of(found)["code"]) == (U, "doctor.freecad.probe_output")
    assert report.results_unknown is True


def test_freecad_version_that_prints_none_is_still_a_fail_with_no_code(tmp_path: Path) -> None:
    environ = freecad_script(tmp_path, "print('no number here')\n")
    found = only(FreeCADCheck(fixture_host(environ), versions=LISTED))
    assert found.status is F
    assert "code" not in facts_of(found)


def test_freecad_check_stamp_and_verdict_use_the_bytes_it_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-058: the list is read once. A list edited after that read, by the lookup's time, changes neither the
    verdict nor the stamp's digest."""
    package = tmp_path / "package"
    (package / "freecad").mkdir(parents=True)
    versions_file = package / "freecad" / "freecad-versions.toml"
    original = _TOML_ENTRY.format(version="1.2.0", status="supported", sha="ab" * 32).encode()
    versions_file.write_bytes(original)
    monkeypatch.setattr(freecad_check_module, "files", lambda _name: package / "freecad")

    path = tmp_path / "home" / ".local" / "bin" / "freecadcmd"
    seen: list[list[str]] = []

    def edit_then_find(
        host: Host, *, versions: VersionList, allow_unsupported: bool, probe: Any = None
    ) -> Any:
        seen.append(versions.supported())
        edited = _TOML_ENTRY.format(version="1.3.0", status="supported", sha="cd" * 32).encode()
        versions_file.write_bytes(edited)
        return Selected(path, FreecadLookupSource.appimage, "1.2.0", FreecadListedStatus.supported)

    context = CallContext(
        project_root=None,
        session_id="session",
        call_id="call-1",
        benchhand_version="1",
        surface=Surface.cli,
        package_roots=(package,),
    )
    call = CallState(descriptor=None, context=context)
    found = only(FreeCADCheck(fixture_host(machine(tmp_path)), find=edit_then_find, report=call.report))

    stamp = ProvenanceStep({}).stamp(call)

    assert seen == [["1.2.0"]]
    assert found.status is P
    assert facts_of(found)["supported"] == "1.2.0"
    assert [(item.path, item.sha256) for item in stamp.root.inputs] == [
        ("freecad/freecad-versions.toml", hashlib.sha256(original).hexdigest())
    ]
