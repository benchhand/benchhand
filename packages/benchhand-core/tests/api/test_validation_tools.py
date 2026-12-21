# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.validate``, ``evidence.assess`` and ``evidence.digest`` through spec 011's ``Chain.call`` with no
server (spec 007, FR-028, FR-044, FR-045; bead bhn-f9nh).

The shipped registry and wiring bind the bodies, and the chain validates each call's arguments and result, audits
it and stamps it. The project is the converted lamp-arm record, with a version sealed as `record.evidence`'s
fixtures seal one. The files a body opened are watched at the system's opens (``os.open`` and ``io.open``, each
opened file named by what its descriptor leads to), so no body's own report is the oracle of its report."""

from __future__ import annotations

import builtins
import hashlib
import io
import json
import os
import re
import stat
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import benchhand_core
import pytest
import yaml
from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.label_claim_schema import LabelClaim
from benchhand_contracts.models.validation.tools_schema import EvidenceDigest
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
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
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.record.evidence import scope
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.view import view
from benchhand_core.record.model import as_json
from benchhand_core.record.rules import stage_documents
from benchhand_core.record.rules.stage_documents import shipped_stage_outputs
from benchhand_core.record.store import load_record
from benchhand_core.record.validate import validate
from benchhand_core.storage.labels import write_label_claim
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.tools import evidence_tools
from flow.conftest import lamp_arm as lamp_arm  # a converted lamp-arm project root
from middleware.test_audit_step import entries_in
from recheck_support import FLAGS_FILE
from record.evidence.conftest import build, seal_check

PACKAGE_ROOT = Path(benchhand_core.__file__).resolve().parent.parent
VALIDATE, ASSESS, DIGEST = "record.validate", "evidence.assess", "evidence.digest"
EVIDENCE_TOOLS = (ASSESS, DIGEST)
ALL_TOOLS = (VALIDATE, ASSESS, DIGEST)
TOO_LARGE = "chain.validation.arguments_too_large"
FLOW_FILE = ("package", "benchhand_core/flow/data/flow.yaml")
SCOPE_FILE = ("package", "benchhand_core/record/evidence/data/service-scope.yaml")
DAY = date(2026, 12, 20)
READBACK = "cad.readback@LMP-0001"
CAD_BUNDLE = ".benchhand/sealed/checks/v1/cad"

pytestmark = pytest.mark.skipif(
    not Path("/proc/self/fd").is_dir(), reason="the opens are named through /proc"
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


def call(
    root: Path,
    tool: str,
    arguments: Any = None,
    *,
    raw: bytes | None = None,
    package_root: Path | None = PACKAGE_ROOT,
) -> Envelope:
    """`tool` through the shipped registry, wiring and chain, as a call on the command line, whose result is never
    cut: the package root is the folder the packaged files lie in."""
    _registry, chain = build_chain(
        _RunInputs(root), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        package_roots=() if package_root is None else (package_root,),
    )
    body = json.dumps({} if arguments is None else arguments).encode() if raw is None else raw
    return chain.call(tool, body, context)


def wire(result: Envelope) -> dict[str, Any]:
    return result.model_dump(mode="json", by_alias=True, exclude_none=True)


def codes(result: Envelope) -> list[str]:
    return [found.code for found in result.findings]


def actions(result: Envelope) -> list[str]:
    return [action.reason for action in result.next_actions]


def has_digest(result: Envelope) -> bool:
    """Whether the envelope carries an acceptance digest anywhere."""
    return "evidence_sha256" in json.dumps(wire(result))


def reported(result: Envelope) -> dict[tuple[str | None, str], str]:
    """The stamp's inputs: (root, path) to sha256."""
    assert result.provenance is not None
    inputs = wire(result)["provenance"]["inputs"]
    return {(item.get("root"), item["path"]): item["sha256"] for item in inputs}


# --- watching the opens ------------------------------------------------------------------------------


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Path]]:
    """Every regular file the process opens through `os.open`, `io.open` or `open` while the test runs, named by
    what its descriptor leads to, so a read below a held folder shows as the file it reads."""
    seen: list[Path] = []

    def note(descriptor: int) -> None:
        try:
            target = Path(os.readlink(f"/proc/self/fd/{descriptor}"))
            if stat.S_ISREG(os.stat(f"/proc/self/fd/{descriptor}").st_mode):
                seen.append(target)
        except OSError:
            return

    real_os_open, real_io_open = os.open, io.open

    def spy_os_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        descriptor = real_os_open(path, flags, mode, dir_fd=dir_fd)
        note(descriptor)
        return descriptor

    def spy_open(*arguments: Any, **keywords: Any) -> Any:
        stream = real_io_open(*arguments, **keywords)
        try:
            note(stream.fileno())
        except (OSError, ValueError, AttributeError):
            pass
        return stream

    monkeypatch.setattr(os, "open", spy_os_open)
    monkeypatch.setattr(io, "open", spy_open)
    monkeypatch.setattr(builtins, "open", spy_open)
    yield seen


def observed(seen: list[Path], root: Path) -> set[tuple[str | None, str]]:
    """The files the opens name that a tool's report is about: the project's own record and sealed files, and the
    packaged data files. The chain's own folder `.benchhand/logs` and the rest of `.benchhand/` are the chain's."""
    top = root.resolve()
    found: set[tuple[str | None, str]] = set()
    for path in seen:
        if path.is_relative_to(top):
            rel = path.relative_to(top).as_posix()
            if not rel.startswith(".benchhand/") or rel.startswith(".benchhand/sealed/"):
                found.add((None, rel))
        elif path.is_relative_to(PACKAGE_ROOT) and path.suffix == ".yaml" and "/data/" in path.as_posix():
            found.add(("package", path.relative_to(PACKAGE_ROOT).as_posix()))
    return found


@pytest.fixture(autouse=True)
def table_read_again() -> None:
    """The shipped service-class table is loaded once per process; read it again for each test, so its open shows."""
    scope._loaded.cache_clear()  # noqa: SLF001 (the test needs the table's open to show)


# --- the project ------------------------------------------------------------------------------------


def sealed(root: Path) -> str:
    """Seal v1 of the lamp-arm project as the fixtures do, no check carried."""
    build(root)
    return "v1"


def packet_no_seal_carried(root: Path) -> None:
    """A sealed check bundle of v1 that the version's manifest doesn't list as carried: the packet is refused, and
    no acceptance digest forms."""
    manifest = root / ".benchhand/sealed/versions/v1/manifest.json"
    bundle = root / ".benchhand/sealed/checks/v1/cad"
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text("{}", encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest())


def second_seal_of_v1(root: Path) -> Path:
    """A second claim of v1 beside its own: two different seals of one label, as two merged clones leave."""
    layout = ProjectLayout(root.resolve())
    first = write_label_claim(layout, "v1")
    claim = LabelClaim(version="v1", manifest_sha256="c" * 64, build_digest="d" * 64)
    second = layout.label_claim("v1", "c" * 12)
    second.write_text(claim.model_dump_json(), encoding="utf-8")
    assert first != second
    return second


def tree(root: Path) -> dict[str, bytes]:
    """Every file of the project but the chain's own audit folder, with its bytes."""
    audit = root / AUDIT_PATH
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and audit not in path.parents
    }


# --- the payload contract ------------------------------------------------------------------------------


def test_record_validate_answers_ok_with_the_empty_payload_of_its_contract(lamp_arm: Path) -> None:
    result = call(lamp_arm, VALIDATE)
    assert (result.status, result.verdict, wire(result)["payload"]) == (EnvelopeStatus.ok, Verdict.pass_, {})
    assert codes(result) == []


def test_evidence_assess_payload_validates_against_the_assessment_contract(lamp_arm: Path) -> None:
    sealed(lamp_arm)
    result = call(lamp_arm, ASSESS)
    assert result.status is EnvelopeStatus.ok
    assessment = EvidenceAssessment.model_validate(wire(result)["payload"])
    assert (assessment.version, assessment.acceptance.status) == ("v1", "formed")


def test_evidence_digest_payload_validates_against_the_digest_contract_and_is_assess_s_digest(
    lamp_arm: Path,
) -> None:
    sealed(lamp_arm)
    digest = EvidenceDigest.model_validate(wire(call(lamp_arm, DIGEST))["payload"])
    acceptance = EvidenceAssessment.model_validate(wire(call(lamp_arm, ASSESS))["payload"]).acceptance
    assert acceptance.status == "formed"
    assert (digest.evidence_sha256, digest.inventory) == (acceptance.evidence_sha256, acceptance.inventory)
    assert "design/verification.csv" in digest.inventory


def test_the_latest_sealed_version_is_the_one_assessed_when_none_is_named(lamp_arm: Path) -> None:
    sealed(lamp_arm)
    build(lamp_arm, "v2")
    assert wire(call(lamp_arm, ASSESS))["payload"]["version"] == "v2"
    assert wire(call(lamp_arm, ASSESS, {"version": "v1"}))["payload"]["version"] == "v1"


# --- the refusals (FR-044) -----------------------------------------------------------------------------


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_no_sealed_version_is_refused_with_no_version_and_the_next_action_to_seal_one(
    lamp_arm: Path, tool: str
) -> None:
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["evidence.no_version"]
    assert actions(result) == ["seal a version"]
    assert result.payload is None
    assert not has_digest(result)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_a_collided_label_is_refused_naming_both_seals_with_the_next_action_to_remove_the_losing_claim(
    lamp_arm: Path, tool: str
) -> None:
    sealed(lamp_arm)
    second = second_seal_of_v1(lamp_arm)
    first = next(path for path in second.parent.glob("v1.*.claim.json") if path != second)
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["version.label_collision"]
    for claim in (first, second):
        assert claim.relative_to(lamp_arm).as_posix() in result.findings[0].message
    assert actions(result) == ["remove the losing claim"]
    assert result.payload is None
    assert not has_digest(result)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_an_unknown_version_is_an_error_with_the_argument_finding_on_version_and_the_next_action_to_name_one(
    lamp_arm: Path, tool: str
) -> None:
    sealed(lamp_arm)
    result = call(lamp_arm, tool, {"version": "v9"})
    assert result.status is EnvelopeStatus.error
    (finding,) = result.findings
    assert finding.code == "evidence.version_unknown"
    assert finding.argument is not None and finding.argument.pointer == "/version"
    assert finding.path is None
    assert actions(result) == ["name a sealed version"]
    assert result.payload is None
    assert not has_digest(result)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_a_refused_packet_is_an_error_with_digest_unavailable_after_the_blocking_finding_and_no_digest(
    lamp_arm: Path, tool: str
) -> None:
    sealed(lamp_arm)
    packet_no_seal_carried(lamp_arm)
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.error
    assert codes(result) == ["packet.invalid", "evidence.digest_unavailable"]
    assert "doesn't list it as carried" in result.findings[0].message
    assert actions(result) == ["fix the named findings"]
    assert not has_digest(result)
    if tool == ASSESS:  # the assessment stays, with its acceptance refused
        assert wire(result)["payload"]["acceptance"]["status"] == "refused"
    else:
        assert result.payload is None


def prototype_snapshot(root: Path) -> None:
    """v1's sealed snapshot at the prototype's record_version 2, sealed again: a host-format seal under
    .benchhand/sealed/ that no honest build writes, with no refused packet beside it."""
    folder = root / ".benchhand/sealed/versions/v1"
    product = folder / "record/product.yaml"
    text = product.read_text(encoding="utf-8")
    assert text.count("record_version: 3") == 1
    product.write_text(text.replace("record_version: 3", "record_version: 2"), encoding="utf-8")
    manifest = folder / "manifest.json"
    fields = json.loads(manifest.read_text(encoding="utf-8"))
    fields["files"]["record/product.yaml"] = hashlib.sha256(product.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(fields, indent=1, sort_keys=True), encoding="utf-8")


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_a_v2_snapshot_under_the_sealed_root_is_an_error_naming_it_and_no_digest(
    lamp_arm: Path, tool: str
) -> None:
    """The snapshot is refused before any digest forms, though no packet is refused beside it and the staleness
    finding alone doesn't refuse the acceptance: the result carries `evidence.prototype_sealed` and the tool isn't ok."""
    sealed(lamp_arm)
    prototype_snapshot(lamp_arm)

    result = call(lamp_arm, tool)

    assert result.status is EnvelopeStatus.error
    assert codes(result) == [
        "evidence.staleness_not_computed",
        "evidence.prototype_sealed",
        "evidence.digest_unavailable",
    ]
    assert result.findings[1].path == ".benchhand/sealed/versions/v1/record/product.yaml"
    assert_no_acceptance(result, tool)


def carried_refused_packet(root: Path, refusal: str) -> None:
    """test_evidence's carried packet the assessment refuses, sealed for v1 and listed as carried: one whose pass
    result its fail outcome contradicts (test_a_packet_contradicting_itself_is_refused), or one that expects the
    readback of another part than the record's (test_a_packet_for_another_subject_is_not_credited)."""
    version_sha = build(root, carried=("cad",))
    known = {o.id: as_json(o) for o in required_checks(view(load_record(root))).obligations}
    outcome = "fail" if refusal == "contradicts itself" else "pass"
    expected = (
        known[READBACK]
        if refusal == "contradicts itself"
        else {**known[READBACK], "subject": {"PN": "LMP-0002"}}
    )
    row = {"obligation": READBACK, "outcome": outcome, "method": "TST", "coverage": "the sealed STEP only"}
    data = {**carried_packet(), "expected": [expected], "outcomes": [row]}
    bundle = root / CAD_BUNDLE
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=version_sha)


def assert_no_acceptance(result: Envelope, tool: str) -> None:
    """No digest and no formed acceptance anywhere: the assessment's acceptance refused, the digest no payload."""
    assert not has_digest(result)
    assert '"formed"' not in json.dumps(wire(result))
    if tool == ASSESS:
        assert wire(result)["payload"]["acceptance"]["status"] == "refused"
    else:
        assert result.payload is None


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
@pytest.mark.parametrize("refusal", ["contradicts itself", "another subject"])
def test_a_carried_packet_the_assessment_refuses_is_an_error_after_the_packet_finding_and_no_digest(
    lamp_arm: Path, tool: str, refusal: str
) -> None:
    """bhn-f9nh r1, P1: a carried, sealed packet the assessment refuses (`packet.invalid`) refuses the acceptance,
    so neither tool credits a digest over it."""
    carried_refused_packet(lamp_arm, refusal)
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.error
    assert codes(result) == ["packet.invalid", "evidence.digest_unavailable"]
    assert result.findings[0].path == f"{CAD_BUNDLE}/result.json"
    assert f"{CAD_BUNDLE}/result.json" in result.findings[1].message
    assert actions(result) == ["fix the named findings"]
    assert_no_acceptance(result, tool)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_neither_tool_trusts_a_formed_acceptance_beside_a_blocking_packet_finding(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """Defence in depth: should an assessment ever form a digest beside a refused packet, the bodies still refuse
    it, the packet finding first."""
    real = evidence_tools.assess

    def forming(*arguments: Any) -> EvidenceAssessment:
        found = real(*arguments)
        assert found.acceptance.status == "formed"
        data = found.model_dump(mode="json", by_alias=True, exclude_none=True)
        refused = {
            "code": "packet.invalid",
            "severity": "error",
            "path": f"{CAD_BUNDLE}/result.json",
            "message": "x",
        }
        return EvidenceAssessment.model_validate({**data, "findings": [*data["findings"], refused]})

    monkeypatch.setattr(evidence_tools, "assess", forming)
    sealed(lamp_arm)
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.error
    assert codes(result) == ["packet.invalid", "evidence.digest_unavailable"]
    assert_no_acceptance(result, tool)


# --- the version choice: a published seal, never a reservation (bhn-f9nh r1, P2) -------------------------------


def reserved(root: Path, label: str) -> None:
    """An empty version folder `label`: it reserves its label (`taken_labels`) but publishes no version."""
    (root / ".benchhand/sealed/versions" / label).mkdir(parents=True)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_an_empty_version_folder_beside_a_sealed_one_is_passed_over_for_the_sealed_one(
    lamp_arm: Path, tool: str
) -> None:
    sealed(lamp_arm)
    reserved(lamp_arm, "v2")
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.ok, [found.message for found in result.findings]
    if tool == ASSESS:
        assert wire(result)["payload"]["version"] == "v1"
    else:
        assert has_digest(result)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_an_empty_version_folder_alone_is_no_sealed_version(lamp_arm: Path, tool: str) -> None:
    reserved(lamp_arm, "v1")
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.refused
    assert codes(result) == ["evidence.no_version"]
    assert not has_digest(result)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_naming_an_empty_version_folder_is_the_argument_finding_on_version(lamp_arm: Path, tool: str) -> None:
    sealed(lamp_arm)
    reserved(lamp_arm, "v2")
    result = call(lamp_arm, tool, {"version": "v2"})
    assert result.status is EnvelopeStatus.error
    (finding,) = result.findings
    assert finding.code == "evidence.version_unknown"
    assert finding.argument is not None and finding.argument.pointer == "/version"
    assert not has_digest(result)


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_an_unprobeable_latest_manifest_is_not_skipped_for_an_older_sealed_version(
    lamp_arm: Path, tool: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A seal may publish `v2/` and stop before its claim. When `v2/manifest.json` can't be probed (`EACCES`), that
    is not an absence: a default call refuses the latest seal, never answers `ok` for `v1` (bhn-f9nh r2, P1)."""
    sealed(lamp_arm)
    reserved(lamp_arm, "v2")
    unreadable = lamp_arm / ".benchhand/sealed/versions/v2/manifest.json"
    real_lstat = os.lstat

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(os.fsdecode(path)) == unreadable:
            raise PermissionError(13, "Permission denied", str(path))
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)
    result = call(lamp_arm, tool)
    assert result.status in (EnvelopeStatus.refused, EnvelopeStatus.error)
    assert not has_digest(result)
    assert [found.message for found in result.findings if "v2" in found.message], [
        (found.code, found.message) for found in result.findings
    ]


# --- the argument bounds (011 FR-069) -------------------------------------------------------------------


def nested(depth: int) -> Any:
    value: Any = "v1"
    for _ in range(depth):
        value = [value]
    return {"version": value}


@pytest.mark.parametrize("tool", ALL_TOOLS)
@pytest.mark.parametrize(
    "raw",
    [
        json.dumps({"version": "v" + "1" * (1 << 20)}).encode(),
        json.dumps(nested(65)).encode(),
    ],
    ids=["over 1 MiB", "nested over 64 levels"],
)
def test_arguments_over_the_bound_are_refused_by_the_chain_before_the_body_runs_with_audit_and_stamp(
    lamp_arm: Path, opened: list[Path], tool: str, raw: bytes
) -> None:
    sealed(lamp_arm)
    before = len(opened)
    result = call(lamp_arm, tool, raw=raw)
    assert result.status is EnvelopeStatus.error
    assert TOO_LARGE in codes(result)
    assert observed(opened[before:], lamp_arm) == set()  # the body opened no file of the project
    assert result.provenance is not None
    assert reported(result) == {}
    (entry,) = entries_in(lamp_arm / AUDIT_PATH)
    assert (entry["tool"], entry["call_id"]) == (tool, "call")
    assert entry["provenance"] == wire(result)["provenance"]


# --- the input report (FR-045) ----------------------------------------------------------------------------


def files_digest(root: Path, reports: dict[tuple[str | None, str], str]) -> dict[tuple[str | None, str], str]:
    """Each reported file's sha256 as the file stands now."""
    base = {None: root.resolve(), "package": PACKAGE_ROOT}
    return {key: hashlib.sha256((base[key[0]] / key[1]).read_bytes()).hexdigest() for key in reports}


@pytest.mark.parametrize("tool", ALL_TOOLS)
def test_each_tool_reports_exactly_the_files_it_opens_with_the_digest_of_each(
    lamp_arm: Path, opened: list[Path], tool: str
) -> None:
    sealed(lamp_arm)
    before = len(opened)
    result = call(lamp_arm, tool)
    assert result.status is EnvelopeStatus.ok
    stamped = reported(result)
    assert set(stamped) == observed(opened[before:], lamp_arm)
    assert stamped == files_digest(lamp_arm, stamped)


def test_record_validate_reports_the_loaded_flow_under_the_package_root(lamp_arm: Path) -> None:
    stamped = reported(call(lamp_arm, VALIDATE))
    assert FLOW_FILE in stamped
    assert (None, "design/product.yaml") in stamped


@pytest.mark.parametrize("tool", ALL_TOOLS)
def test_a_packaged_file_outside_the_call_s_package_root_is_refused_by_the_report_and_never_stamped(
    lamp_arm: Path, tmp_path: Path, tool: str
) -> None:
    """The edge names the folder of the `benchhand` package as its package root, and the packaged flow and the
    service-class table lie in `benchhand_core`: the report refuses each, the stamp doesn't name them."""
    sealed(lamp_arm)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = call(lamp_arm, tool, package_root=elsewhere)
    assert codes(result) == ["chain.provenance.input_outside_roots"]
    assert not any(root == "package" for root, _path in reported(result))
    assert (None, "design/product.yaml") in reported(result)


def packaged_copy(tmp_path: Path, package: str, file: str) -> Path:
    """A copy of the packaged file `file` of `package` in a package folder of `tmp_path`, laid out as installed:
    `<tmp>/installed/<package as a path>/<file>`. Returns the file."""
    real = Path(benchhand_core.__file__).resolve().parent.parent / package.replace(".", "/") / file
    copy = tmp_path / "installed" / package.replace(".", "/") / file
    copy.parent.mkdir(parents=True)
    copy.write_bytes(real.read_bytes())
    return copy


def test_a_packaged_flow_that_does_not_parse_is_reported_with_the_digest_of_the_bytes_read(
    lamp_arm: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-f9nh r1, P3: the loader tells the flow's bytes before it parses them, so a flow that opens but isn't
    YAML is in the stamp of the error it gives."""
    flow = packaged_copy(tmp_path, "benchhand_core.flow", "data/flow.yaml")
    flow.write_bytes(b"stages: [unclosed\n  - : :\n")
    monkeypatch.setattr(stage_documents, "files", lambda _package: flow.parent.parent)
    result = call(lamp_arm, VALIDATE, package_root=tmp_path / "installed")
    assert reported(result)[FLOW_FILE] == hashlib.sha256(flow.read_bytes()).hexdigest()
    assert result.status is EnvelopeStatus.error
    assert codes(result) == ["flow.load.not_yaml"]


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_the_scope_table_is_stamped_with_the_digest_of_the_bytes_its_cached_load_parsed(
    lamp_arm: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """bhn-f9nh r1, P3: one read and one digest. The table loads once a process; a later call that judges by it
    stamps the bytes that load parsed, without reading the file again, though it changed since."""
    table = packaged_copy(tmp_path, "benchhand_core.record.evidence", f"data/{scope.TABLE_FILE}")
    parsed = hashlib.sha256(table.read_bytes()).hexdigest()
    monkeypatch.setattr(scope, "files", lambda _package: table.parent.parent)
    scope._loaded.cache_clear()  # noqa: SLF001 (load the copy)
    try:
        sealed(lamp_arm)
        first = call(lamp_arm, tool, package_root=tmp_path / "installed")
        table.write_bytes(table.read_bytes() + b"# changed after the load\n")
        second = call(lamp_arm, tool, package_root=tmp_path / "installed")
    finally:
        scope._loaded.cache_clear()  # noqa: SLF001
    assert first.status is second.status is EnvelopeStatus.ok
    assert reported(first)[SCOPE_FILE] == reported(second)[SCOPE_FILE] == parsed


def test_the_evidence_tools_report_the_ledger_packets_payloads_and_the_scope_table(lamp_arm: Path) -> None:
    sealed(lamp_arm)
    packet_with_a_ledger_entry(lamp_arm)
    for tool in EVIDENCE_TOOLS:
        result = call(lamp_arm, tool)
        assert result.status is EnvelopeStatus.ok, [f.message for f in result.findings]
        stamped = reported(result)
        assert SCOPE_FILE in stamped
        for path in (
            "design/manufacturing/evidence.yaml",
            ".benchhand/sealed/checks/v1/cad/manifest.json",
            ".benchhand/sealed/checks/v1/cad/result.json",
            ".benchhand/sealed/versions/v1/manifest.json",
            "design/docs/readback.txt",
            "design/manufacturing/sources/datasheet.txt",
            "design/parts/LMP-0001/sources/coupon.txt",
        ):
            assert (None, path) in stamped, (tool, path)


def packet_with_a_ledger_entry(root: Path) -> None:
    """A carried, sealed packet for v1 and a ledger entry citing an artifact: the files an assessment reads."""
    manifest = root / ".benchhand/sealed/versions/v1/manifest.json"
    carried = json.loads(manifest.read_text(encoding="utf-8"))
    carried["carried"] = [{"kind": "checks", "subject": "cad"}]
    manifest.write_text(json.dumps(carried, indent=1, sort_keys=True), encoding="utf-8")
    version_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    bundle = root / ".benchhand/sealed/checks/v1/cad"
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(carried_packet()), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=version_sha)
    cited = {
        name: write_text(root / "design" / name, text)
        for name, text in (
            ("docs/readback.txt", "readback ok\n"),
            ("manufacturing/sources/datasheet.txt", "PETG datasheet\n"),
            ("parts/LMP-0001/sources/coupon.txt", "coupon report\n"),
        )
    }
    entry = {
        "id": "EV-001",
        "requirement": "REQ-001",
        "subject": {"product": True},
        "level": "cad_valid",
        "result": "pass",
        "method": "TST readback",
        "source": {
            "kind": "datasheet",
            "reference": "PETG",
            "artifact": "manufacturing/sources/datasheet.txt",
            "sha256": cited["manufacturing/sources/datasheet.txt"],
        },
        "criterion": {
            "property": "readback",
            "operator": "equals",
            "value": True,
            "source": {
                "kind": "test",
                "reference": "coupon",
                "artifact": "parts/LMP-0001/sources/coupon.txt",
                "sha256": cited["parts/LMP-0001/sources/coupon.txt"],
            },
        },
        "configuration": {"version": "v1", "manifest_sha256": version_sha},
        "artifacts": [{"path": "design/docs/readback.txt", "sha256": cited["docs/readback.txt"]}],
    }
    write_text(
        root / "design/manufacturing/evidence.yaml", yaml.safe_dump({"entries": [entry]}, sort_keys=False)
    )


def write_text(path: Path, text: str) -> str:
    """Write `text` at `path`, parents made; its sha256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def carried_packet() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "record_version": 3,
        "producer": "TST producer 1.0",
        "scope": [{"PN": "LMP-0001"}],
        "expected": [],
        "outcomes": [],
        "findings": [],
        "dependencies": {"geometry": "a" * 64},
        "complete": True,
        "result": "pass",
    }


# --- the stage-output map and the read-only rule ------------------------------------------------------------


def set_stage(root: Path, stage: str) -> None:
    """The record's stage, `flow.stage` of product.yaml, set to `stage`."""
    product = root / "design/product.yaml"
    text, count = re.subn(
        r"(?m)^  stage: \w+$", f"  stage: {stage}", product.read_text(encoding="utf-8"), count=1
    )
    assert count == 1
    product.write_text(text, encoding="utf-8")


def missing_bom(result: Envelope) -> list[str]:
    return [
        found.code
        for found in result.findings
        if found.path == "design/bom.csv" and found.code == "record.missing"
    ]


def test_record_validate_builds_its_stage_output_map_from_the_shipped_flow(lamp_arm: Path) -> None:
    """The shipped flow has the layout stage produce bom.csv: a record before it isn't missing it, and from it on
    is. With no map, validate reports the missing document at every stage."""
    (lamp_arm / "design/bom.csv").unlink()
    set_stage(lamp_arm, "concept")
    assert missing_bom(call(lamp_arm, VALIDATE)) == []
    assert "record.missing" in [found.code for found in validate(lamp_arm) if found.path == "design/bom.csv"]
    set_stage(lamp_arm, "layout")
    assert missing_bom(call(lamp_arm, VALIDATE)) == ["record.missing"]


def test_record_validate_gives_the_findings_of_validate_on_the_shipped_flow_s_map(lamp_arm: Path) -> None:
    (lamp_arm / "design/bom.csv").unlink()
    set_stage(lamp_arm, "layout")
    expected = validate(lamp_arm, stage_outputs=shipped_stage_outputs())
    assert "record.missing" in [found.code for found in expected]
    result = call(lamp_arm, VALIDATE)
    assert sorted(codes(result)) == sorted(found.code for found in expected)
    assert result.verdict is Verdict.fail


def test_record_validate_leaves_the_record_folder_byte_identical(lamp_arm: Path) -> None:
    sealed(lamp_arm)
    before = tree(lamp_arm)
    call(lamp_arm, VALIDATE)
    assert tree(lamp_arm) == before


@pytest.mark.parametrize("tool", EVIDENCE_TOOLS)
def test_the_evidence_tools_leave_the_project_byte_identical(lamp_arm: Path, tool: str) -> None:
    sealed(lamp_arm)
    before = tree(lamp_arm)
    call(lamp_arm, tool)
    assert tree(lamp_arm) == before


def test_without_a_project_each_tool_is_an_error_and_reads_nothing(tmp_path: Path) -> None:
    for tool in ALL_TOOLS:
        _registry, chain = build_chain(
            _RunInputs(None), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=()
        )
        context = CallContext(
            project_root=None,
            session_id="session",
            call_id="call",
            benchhand_version="0.0.0",
            surface=Surface.cli,
            state_dir=tmp_path,
        )
        result = chain.call(tool, b"{}", context)
        assert result.status is EnvelopeStatus.error
        assert codes(result) == ["flow.migration.no_project"]
        assert result.payload is None
