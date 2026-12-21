# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provenance step (spec 011, FR-048 to FR-052, FR-065, FR-066; research R10; quickstart.md scenario 6): every
result carries a deterministic stamp, built from an allowlist, of what the call was made from.

Two prototype cases are ported as behaviour (research R10): a timing is never a key input
(``reference/skills/cad-record/tests/test_store.py:87``), so time and call id never enter the stamp; and code
digests name explicit files (``:90``), so the stamp names only the inputs the tool reported."""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Envelope as CheckedEnvelope
from benchhand_contracts import ProvenanceStamp
from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import Access, StageGateClass
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    InputDigestMismatch,
    InputOutsideRoots,
    JsonObject,
    NamedRoot,
    ProvenanceStep,
    RegisteredProvider,
    ReportedInput,
    Surface,
    ToolReport,
    findings,
)
from benchhand_core.middleware import step as step_module
from benchhand_core.middleware.chain import ChainSteps, _steps_for
from benchhand_core.middleware.descriptors import ToolDescriptor
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.record.finding import Severity

from .conftest import NO_ARGUMENTS_ID, NO_PAYLOAD_ID, encoded, no_argument_schemas, tool_descriptor

TOOL = "example.tool"
VERSION = "0.3.0"
KERNEL = RegisteredProvider(name="kernel", version="1.4.2", code_sha256="a" * 64)
DRC = RegisteredProvider(name="drc", version="2.0.0")
FREECAD_REPORT: JsonObject = {
    "name": "freecad",
    "version": "1.0.2",
    "addons": [
        {
            "url": "https://github.com/shaise/FreeCAD_SheetMetal",
            "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
        }
    ],
}
STAMP_FIELDS = {"tool", "unknown_tool", "benchhand_version", "contracts", "arguments_sha256", "inputs", "providers",
                "cached"}  # fmt: skip


@dataclass
class Project:
    root: Path
    config: Path

    def write(self, relative: str, data: bytes, *, under: Path | None = None) -> Path:
        path = (under or self.root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


@pytest.fixture
def project(tmp_path: Path) -> Project:
    root, config = tmp_path / "project", tmp_path / "config"
    root.mkdir()
    config.mkdir()
    return Project(root, config)


def context(project: Project, call_id: str = "call-1", benchhand_version: str = VERSION) -> CallContext:
    return CallContext(
        project_root=project.root,
        session_id=f"session-of-{call_id}",
        call_id=call_id,
        benchhand_version=benchhand_version,
        surface=Surface.mcp,
        user_config_root=project.config,
    )


def ok(call: CallState | None = None) -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


class Accepting:
    """A validation stand-in that takes any arguments object as validated, so a test can vary an argument."""

    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        call.arguments = raw
        return None

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        return None

    def commit(self, call: CallState) -> None:
        return None


@dataclass
class Reads:
    """A body that reads each of ``paths`` through ``open_input`` and reports each of ``providers``."""

    paths: list[str | Path] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    read: dict[str, bytes] = field(default_factory=dict)

    def __call__(self, call: CallState) -> Envelope:
        for path in self.paths:
            with call.report.open_input(path) as handle:
                self.read[str(path)] = handle.read()
        for name in self.providers:
            call.report.provider(name)
        return ok()


@dataclass
class Host:
    """A provider-host stand-in: what it keeps for each provider's current process, by name, asked per call."""

    kept: dict[str, RegisteredProvider] = field(default_factory=dict)
    asked: list[tuple[Any, ...]] = field(default_factory=list)

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None:
        self.asked.append((call_id, name))
        return self.kept.get(name)


def chain(
    body: Callable[[CallState], Envelope],
    *,
    providers: tuple[RegisteredProvider, ...] | Host = (),
    descriptor: ToolDescriptor | None = None,
    validation: Any = None,
) -> Chain:
    """The real chain over one tool, with a host that keeps ``providers`` and, unless ``validation`` is the real
    one, a validation stand-in that accepts any arguments."""
    schemas = {TOOL: no_argument_schemas(TOOL)}
    real = _steps_for(ChainSlots(), schemas)
    host = providers if isinstance(providers, Host) else Host({each.name: each for each in providers})
    steps: ChainSteps = real._replace(
        validation=real.validation if validation == "real" else Accepting(),
        provenance=ProvenanceStep(schemas, host),
    )
    return Chain._with_steps({TOOL: BoundTool(descriptor or tool_descriptor(TOOL), body)}, steps)


def stamp_of(result: Envelope) -> JsonObject:
    """The result's stamp as the contract has it, checked against the published schema."""
    assert result.provenance is not None
    return ProvenanceStamp.model_validate(result.provenance).to_wire()


def codes_of(result: Envelope) -> list[str]:
    return [finding.code for finding in result.findings]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- determinism (FR-050) -------------------------------------------------------------------------------------


def test_identical_calls_on_unchanged_files_give_equal_stamps(project: Project) -> None:
    project.write("hw/part.yaml", b"name: bracket\n")
    body = Reads(["hw/part.yaml"], ["kernel"])
    tool = chain(body, providers=(KERNEL,))

    first = tool.call(TOOL, encoded({"depth": 2}), context(project, "call-1"))
    second = tool.call(TOOL, encoded({"depth": 2}), context(project, "call-2"))

    assert stamp_of(first) == stamp_of(second)
    assert stamp_of(first)["inputs"] == [{"path": "hw/part.yaml", "sha256": sha256(b"name: bracket\n")}]


def test_changing_one_input_file_changes_only_its_digest(project: Project) -> None:
    project.write("a.yaml", b"a: 1\n")
    project.write("b.yaml", b"b: 1\n")
    tool = chain(Reads(["a.yaml", "b.yaml"]))
    before = stamp_of(tool.call(TOOL, encoded({}), context(project)))

    project.write("b.yaml", b"b: 2\n")
    after = stamp_of(tool.call(TOOL, encoded({}), context(project)))

    assert before["inputs"][0] == after["inputs"][0]
    assert after["inputs"][1] == {"path": "b.yaml", "sha256": sha256(b"b: 2\n")}
    assert before["inputs"][1]["sha256"] != after["inputs"][1]["sha256"]
    assert {**before, "inputs": None} == {**after, "inputs": None}


def test_changing_one_argument_changes_only_arguments_sha256(project: Project) -> None:
    project.write("a.yaml", b"a: 1\n")
    tool = chain(Reads(["a.yaml"]))

    before = stamp_of(tool.call(TOOL, encoded({"depth": 2, "name": "x"}), context(project)))
    after = stamp_of(tool.call(TOOL, encoded({"depth": 3, "name": "x"}), context(project)))

    assert before["arguments_sha256"] != after["arguments_sha256"]
    assert {**before, "arguments_sha256": None} == {**after, "arguments_sha256": None}


def test_a_retry_under_another_idempotency_key_gives_an_equal_stamp(project: Project) -> None:
    keyed = tool_descriptor(TOOL).model_copy(update={"idempotency_key": "request_key"})
    tool = chain(ok, descriptor=keyed)

    first = stamp_of(tool.call(TOOL, encoded({"depth": 2, "request_key": "k-1"}), context(project)))
    retry = stamp_of(tool.call(TOOL, encoded({"depth": 2, "request_key": "k-2"}), context(project)))

    assert first == retry


def test_time_and_call_id_never_enter_the_stamp(project: Project) -> None:
    # Ported from reference test_store.py:87: a timing is never a key input.
    result = chain(Reads()).call(TOOL, encoded({}), context(project, "call-7f3a"))

    stamp = stamp_of(result)
    assert set(stamp) <= STAMP_FIELDS
    assert "call-7f3a" not in result.model_dump_json()


def test_the_stamp_names_only_the_inputs_the_tool_reported(project: Project) -> None:
    # Ported from reference test_store.py:90: code digests name explicit files.
    project.write("reported.yaml", b"r\n")
    unreported = project.write("unreported.yaml", b"u\n")

    def body(call: CallState) -> Envelope:
        with call.report.open_input("reported.yaml") as handle:
            handle.read()
        unreported.read_bytes()
        return ok()

    stamp = stamp_of(chain(body).call(TOOL, encoded({}), context(project)))

    assert [entry["path"] for entry in stamp["inputs"]] == ["reported.yaml"]


# --- the fields (FR-049, FR-051, FR-066) -----------------------------------------------------------------------


def test_a_known_tools_stamp_holds_its_name_version_contracts_and_digest(project: Project) -> None:
    stamp = stamp_of(chain(ok).call(TOOL, encoded({}), context(project)))

    assert stamp == {
        "tool": TOOL,
        "benchhand_version": VERSION,
        "contracts": {
            "input": {"id": NO_ARGUMENTS_ID, "version": "0.1.0"},
            "payload": {"id": NO_PAYLOAD_ID, "version": "0.1.0"},
        },
        "arguments_sha256": sha256(b"{}"),
        "inputs": [],
        "providers": [],
        "cached": False,
    }


def test_an_input_digest_is_the_sha256_of_the_bytes_the_body_read(project: Project) -> None:
    data = bytes(range(256)) * 9
    project.write("blob.bin", data)
    body = Reads(["blob.bin"])

    stamp = stamp_of(chain(body).call(TOOL, encoded({}), context(project)))

    assert body.read["blob.bin"] == data
    assert stamp["inputs"] == [{"path": "blob.bin", "sha256": sha256(body.read["blob.bin"])}]


def test_inputs_are_sorted_by_root_and_path_and_providers_by_name(project: Project) -> None:
    project.write("z.yaml", b"z\n")
    project.write("a.yaml", b"a\n")
    config = project.write("benchhand.toml", b"c\n", under=project.config)
    body = Reads([config, "z.yaml", "a.yaml", "z.yaml"], ["kernel", "drc", "kernel"])

    stamp = stamp_of(chain(body, providers=(KERNEL, DRC)).call(TOOL, encoded({}), context(project)))

    assert [(entry.get("root"), entry["path"]) for entry in stamp["inputs"]] == [
        (None, "a.yaml"),
        (None, "z.yaml"),
        ("user-config", "benchhand.toml"),
    ]
    assert [provider["name"] for provider in stamp["providers"]] == ["drc", "kernel"]


def test_a_provider_is_stamped_with_its_registered_version_never_its_reply(project: Project) -> None:
    reply = {"name": "kernel", "version": "9.9.9", "code_sha256": "b" * 64}

    def body(call: CallState) -> Envelope:
        call.report.provider(reply["name"])  # the reply's version and digest have no way into the stamp
        return ok()

    stamp = stamp_of(chain(body, providers=(KERNEL,)).call(TOOL, encoded({}), context(project)))

    assert stamp["providers"] == [{"name": "kernel", "version": "1.4.2", "code_sha256": "a" * 64}]


def test_a_provider_with_no_code_digest_is_stamped_without_one(project: Project) -> None:
    stamp = stamp_of(
        chain(Reads(providers=["drc"]), providers=(DRC,)).call(TOOL, encoded({}), context(project))
    )

    assert stamp["providers"] == [{"name": "drc", "version": "2.0.0"}]


def test_a_policy_provider_is_stamped_under_providers_and_not_inputs(project: Project) -> None:
    # Ledger 001-M10: a policy contribution file the flow engine applied counts as a provider.
    policy = RegisteredProvider(name="project-policy", version="1")
    project.write(".benchhand/policy.yaml", b"gate: none\n")

    stamp = stamp_of(
        chain(Reads(providers=["project-policy"]), providers=(policy,)).call(
            TOOL, encoded({}), context(project)
        )
    )

    assert stamp["providers"] == [{"name": "project-policy", "version": "1"}]
    assert stamp["inputs"] == []


def field_invalid(result: Envelope) -> list[str]:
    found = [finding for finding in result.findings if finding.code == findings.PROVENANCE_FIELD_INVALID]
    assert all(finding.severity.value == Severity.warning.value for finding in found)
    assert all(finding.subject == "chain.provenance" for finding in found)
    return [finding.message for finding in found]


def test_a_provider_digest_that_fails_its_pattern_is_left_out_with_field_invalid(project: Project) -> None:
    broken = RegisteredProvider(name="kernel", version="1.4.2", code_sha256="digest-7c1e")

    result = chain(Reads(providers=["kernel"]), providers=(broken,)).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["providers"] == [{"name": "kernel", "version": "1.4.2"}]
    [message] = field_invalid(result)
    assert "code_sha256" in message
    assert "digest-7c1e" not in result.model_dump_json()


def reporting_rows(*rows: tuple[str, str]) -> Callable[[CallState], Envelope]:
    """A body that reports one `staged_results` row per (subject, sha256) of ``rows``, in that order."""

    def body(call: CallState) -> Envelope:
        for subject, digest in rows:
            key = {"subject": subject, "kind": "checks", "build_digest": "b" * 64}
            call.report.state_row("staged_results", key, digest)
        return ok()

    return body


def test_state_rows_are_stamped_once_each_sorted_by_table_then_key(project: Project) -> None:
    body = reporting_rows(("LMP-0002", "c" * 64), ("LMP-0001", "d" * 64), ("LMP-0002", "c" * 64))

    stamp = stamp_of(chain(body).call(TOOL, encoded({}), context(project)))

    assert stamp["state_rows"] == [
        {
            "table": "staged_results",
            "key": {"build_digest": "b" * 64, "kind": "checks", "subject": "LMP-0001"},
            "sha256": "d" * 64,
        },
        {
            "table": "staged_results",
            "key": {"build_digest": "b" * 64, "kind": "checks", "subject": "LMP-0002"},
            "sha256": "c" * 64,
        },
    ]


def test_a_state_row_whose_digest_fails_its_pattern_is_left_out_with_field_invalid(project: Project) -> None:
    result = chain(reporting_rows(("LMP-0001", "row-7c1e"))).call(TOOL, encoded({}), context(project))

    assert "state_rows" not in stamp_of(result)
    [message] = field_invalid(result)
    assert "sha256" in message
    assert "row-7c1e" not in result.model_dump_json()


def freecad(report: JsonObject = FREECAD_REPORT) -> RegisteredProvider:
    return RegisteredProvider(
        name="cad-app-freecad",
        version="1.0.0",
        code_sha256="b" * 64,
        runtime=RuntimeReport.model_validate(report),
    )


def test_the_runtime_report_the_host_kept_is_copied_into_the_providers_stamp_entry(project: Project) -> None:
    result = chain(Reads(providers=["cad-app-freecad"]), providers=(freecad(),)).call(
        TOOL, encoded({}), context(project)
    )

    assert stamp_of(result)["providers"] == [
        {"name": "cad-app-freecad", "version": "1.0.0", "code_sha256": "b" * 64, "runtime": FREECAD_REPORT}
    ]
    assert field_invalid(result) == []


def test_a_provider_with_no_runtime_report_is_stamped_without_the_field(project: Project) -> None:
    result = chain(Reads(providers=["kernel"]), providers=(KERNEL,)).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["providers"] == [{"name": "kernel", "version": "1.4.2", "code_sha256": "a" * 64}]


def test_the_stamp_follows_the_runtime_report(project: Project) -> None:
    other = {**FREECAD_REPORT, "version": "1.1.4"}
    first = chain(Reads(providers=["cad-app-freecad"]), providers=(freecad(),))
    second = chain(Reads(providers=["cad-app-freecad"]), providers=(freecad(other),))

    same = stamp_of(first.call(TOOL, encoded({}), context(project, "call-1")))
    again = stamp_of(first.call(TOOL, encoded({}), context(project, "call-2")))
    changed = stamp_of(second.call(TOOL, encoded({}), context(project, "call-3")))

    assert same == again
    assert changed != same
    assert changed["providers"][0]["runtime"]["version"] == "1.1.4"


def test_a_runtime_report_that_fails_its_contract_is_left_out_with_field_invalid(project: Project) -> None:
    broken = RegisteredProvider(
        name="cad-app-freecad",
        version="1.0.0",
        runtime=RuntimeReport.model_construct(name="freecad", version="", addons=[]),
    )

    result = chain(Reads(providers=["cad-app-freecad"]), providers=(broken,)).call(
        TOOL, encoded({}), context(project)
    )

    assert stamp_of(result)["providers"] == [{"name": "cad-app-freecad", "version": "1.0.0"}]
    [message] = field_invalid(result)
    assert "runtime" in message


def test_a_provider_whose_version_fails_its_length_is_left_out_with_field_invalid(project: Project) -> None:
    broken = RegisteredProvider(name="kernel", version="")

    result = chain(Reads(providers=["kernel"]), providers=(broken,)).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["providers"] == []
    [message] = field_invalid(result)
    assert "version" in message


def test_a_provider_the_host_did_not_register_is_left_out_with_field_invalid(project: Project) -> None:
    result = chain(Reads(providers=["unregistered-9b2f"])).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["providers"] == []
    assert len(field_invalid(result)) == 1
    assert "unregistered-9b2f" not in result.model_dump_json()


def test_an_input_path_that_fails_its_pattern_is_left_out_with_field_invalid(project: Project) -> None:
    # Containment refuses such a path before it reaches the report; the stamp's own check is the allowlist's
    # last guard, so this report entry is put in place directly.
    project.write("fine.yaml", b"y\n")

    def body(call: CallState) -> Envelope:
        call.report._opened.append(ReportedInput(root=None, path="odd\\name-4e1d.yaml", sha256="c" * 64))
        return Reads(["fine.yaml"])(call)

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert [entry["path"] for entry in stamp_of(result)["inputs"]] == ["fine.yaml"]
    [message] = field_invalid(result)
    assert "path" in message
    assert "4e1d" not in result.model_dump_json()


def test_a_refused_input_gives_its_finding_and_no_digest(project: Project, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_bytes(b"outside\n")

    def body(call: CallState) -> Envelope:
        with pytest.raises(InputOutsideRoots):
            call.report.open_input(outside)
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert codes_of(result) == [findings.PROVENANCE_INPUT_OUTSIDE_ROOTS]
    assert stamp_of(result)["inputs"] == []
    # The finding's message is fixed: no host path reaches the envelope (CWE-209).
    serialized = result.model_dump_json()
    assert str(tmp_path) not in serialized
    assert "outside.yaml" not in serialized


# --- an input the edge read before the call (FR-065, FR-066) --------------------------------------------------


def reporting(root: NamedRoot | None, path: str, **given: Any) -> Callable[[CallState], Envelope]:
    """A body that reports an input it read before the call, with its bytes or its digest in ``given``."""

    def body(call: CallState) -> Envelope:
        call.report.pre_read_input(root, path, **given)
        return ok()

    return body


def test_an_input_read_before_the_call_is_stamped_with_the_digest_of_the_bytes_given(
    project: Project,
) -> None:
    loaded = b"[project]\nname = 'bracket'\n"
    path = project.write("benchhand.toml", loaded)
    path.write_bytes(b"[project]\nname = 'replaced'\n")  # the file changed after the loader read it

    result = chain(reporting(None, "benchhand.toml", data=loaded)).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["inputs"] == [{"path": "benchhand.toml", "sha256": sha256(loaded)}]
    assert codes_of(result) == []


def test_an_input_read_before_the_call_under_a_named_root_is_stamped_with_its_digest(
    project: Project,
) -> None:
    project.write("settings.toml", b"theme = 'dark'\n", under=project.config)
    digest = sha256(b"what the loader read\n")
    body = reporting(NamedRoot.user_config, "settings.toml", sha256=digest)

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["inputs"] == [{"root": "user-config", "path": "settings.toml", "sha256": digest}]


def test_an_input_read_before_the_call_under_a_relative_named_root_needs_no_project(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.write("settings.toml", b"theme = 'dark'\n", under=project.config)
    monkeypatch.chdir(tmp_path)
    projectless = CallContext(
        project_root=None,
        session_id="session",
        call_id="call-1",
        benchhand_version=VERSION,
        surface=Surface.mcp,
        user_config_root=Path(project.config.name),
    )
    report = ToolReport(projectless)

    report.pre_read_input(NamedRoot.user_config, "settings.toml", data=b"theme = 'dark'\n")

    assert report.refusals == []
    assert [(given.root, given.path) for given in report.inputs] == [(NamedRoot.user_config, "settings.toml")]


@pytest.mark.parametrize(
    ("root", "path"),
    [
        pytest.param(None, "../outside.yaml", id="parent"),
        pytest.param(None, "hw/../fine.yaml", id="not-normal"),
        pytest.param(None, "./fine.yaml", id="dot"),
        pytest.param(None, "outside-link.yaml", id="link-out"),
        pytest.param(None, "config-link/settings.toml", id="link-into-another-root"),
        pytest.param(NamedRoot.user_config, "../project/fine.yaml", id="other-root"),
        pytest.param(NamedRoot.package, "fine.yaml", id="root-not-set"),
        pytest.param(None, "hw", id="folder"),
    ],
)
def test_an_input_read_before_the_call_outside_its_root_is_refused(
    project: Project, tmp_path: Path, root: NamedRoot | None, path: str
) -> None:
    (tmp_path / "outside.yaml").write_bytes(b"outside\n")
    project.write("fine.yaml", b"fine\n")
    project.write("hw/part.yaml", b"part\n")
    project.write("settings.toml", b"theme\n", under=project.config)
    (project.root / "outside-link.yaml").symlink_to(tmp_path / "outside.yaml")
    (project.root / "config-link").symlink_to(project.config)
    refused: list[InputOutsideRoots] = []

    def body(call: CallState) -> Envelope:
        with pytest.raises(InputOutsideRoots) as raised:
            call.report.pre_read_input(root, path, data=b"outside\n")
        refused.append(raised.value)
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert [refusal.finding.code for refusal in refused] == [findings.PROVENANCE_INPUT_OUTSIDE_ROOTS]
    assert codes_of(result) == [findings.PROVENANCE_INPUT_OUTSIDE_ROOTS]
    assert stamp_of(result)["inputs"] == []
    assert str(tmp_path) not in result.model_dump_json()


@pytest.mark.parametrize(
    "digest",
    ["A" * 64, "a" * 63, "a" * 65, "g" * 64, "a" * 64 + "\n", ""],
    ids=["upper", "short", "long", "not-hex", "newline", "empty"],
)
def test_an_input_read_before_the_call_with_a_bad_digest_is_refused(project: Project, digest: str) -> None:
    project.write("benchhand.toml", b"x\n")
    messages: list[str] = []

    def body(call: CallState) -> Envelope:
        with pytest.raises(ValueError, match="sha256") as raised:
            call.report.pre_read_input(None, "benchhand.toml", sha256=digest)
        messages.append(str(raised.value))
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["inputs"] == []
    assert codes_of(result) == []
    assert all(digest not in message for message in messages if digest)


@pytest.mark.parametrize("given", [{}, {"data": b"x\n", "sha256": "a" * 64}], ids=["neither", "both"])
def test_an_input_read_before_the_call_takes_its_bytes_or_its_digest(
    project: Project, given: JsonObject
) -> None:
    project.write("benchhand.toml", b"x\n")
    report = ToolReport(context(project))

    with pytest.raises(TypeError):
        report.pre_read_input(None, "benchhand.toml", **given)

    assert report.inputs == []


def test_an_input_read_before_the_call_that_is_missing_raises_file_not_found(project: Project) -> None:
    report = ToolReport(context(project))

    with pytest.raises(FileNotFoundError):
        report.pre_read_input(None, "gone.toml", data=b"x\n")

    assert report.inputs == []


# --- an input registered only when its digest matches (FR-049, FR-065, FR-066) --------------------------------


def test_an_input_whose_bytes_match_the_expected_digest_is_stamped_with_it(project: Project) -> None:
    loaded = b"[project]\nname = 'bracket'\n"
    project.write("benchhand.toml", loaded)
    read: list[bytes] = []

    def body(call: CallState) -> Envelope:
        read.append(call.report.read_input_matching("benchhand.toml", sha256(loaded)))
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert read == [loaded]
    assert stamp_of(result)["inputs"] == [{"path": "benchhand.toml", "sha256": sha256(loaded)}]
    assert codes_of(result) == []


def test_an_input_whose_bytes_do_not_match_the_expected_digest_registers_nothing(project: Project) -> None:
    project.write("fine.yaml", b"fine\n")
    # The file changed since it was checked.
    project.write("benchhand.toml", b"[project]\nname = 'replaced'\n")
    expected = sha256(b"[project]\nname = 'bracket'\n")
    raised: list[BaseException] = []

    def body(call: CallState) -> Envelope:
        with call.report.open_input("fine.yaml") as handle:
            handle.read()
        before = call.report.inputs
        with pytest.raises(InputDigestMismatch) as mismatch:
            call.report.read_input_matching("benchhand.toml", expected)
        assert call.report.inputs == before
        raised.append(mismatch.value)
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["inputs"] == [{"path": "fine.yaml", "sha256": sha256(b"fine\n")}]
    assert codes_of(result) == []
    [mismatch] = raised
    assert not isinstance(mismatch, (InputOutsideRoots, ValueError, OSError))
    assert "benchhand.toml" not in str(mismatch)
    assert expected not in str(mismatch)


@pytest.mark.parametrize(
    "digest",
    ["A" * 64, "a" * 63, "a" * 65, "g" * 64, "a" * 64 + "\n", ""],
    ids=["upper", "short", "long", "not-hex", "newline", "empty"],
)
def test_an_input_expected_with_a_bad_digest_is_refused(project: Project, digest: str) -> None:
    project.write("benchhand.toml", b"x\n")
    report = ToolReport(context(project))

    with pytest.raises(ValueError, match="sha256") as raised:
        report.read_input_matching("benchhand.toml", digest)

    assert report.inputs == []
    assert report.refusals == []
    assert not digest or digest not in str(raised.value)


@pytest.mark.parametrize("method", ["pre_read_input", "read_input_matching"])
def test_a_bad_digest_beside_a_surrogate_escaped_path_is_refused_before_any_open(
    project: Project, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    # A name that isn't UTF-8, as os.fsdecode gives it: the path's own violation must not hide the digest's.
    path = "name\udce9.toml"
    opened: list[str] = []

    def spy(*given: Any) -> Any:
        opened.append(method)
        raise AssertionError("opened before the digest was checked")

    monkeypatch.setattr(step_module, "open_contained", spy)
    monkeypatch.setattr(step_module, "check_contained", spy)
    report = ToolReport(context(project))
    calls: dict[str, Callable[[], object]] = {
        "pre_read_input": lambda: report.pre_read_input(None, path, sha256="A" * 64),
        "read_input_matching": lambda: report.read_input_matching(path, "A" * 64),
    }

    with pytest.raises(ValueError, match="sha256"):
        calls[method]()

    assert opened == []
    assert report.inputs == []
    assert report.refusals == []


def test_an_expected_input_outside_the_roots_is_refused(project: Project, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_bytes(b"outside\n")

    def body(call: CallState) -> Envelope:
        with pytest.raises(InputOutsideRoots):
            call.report.read_input_matching(outside, sha256(b"outside\n"))
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert codes_of(result) == [findings.PROVENANCE_INPUT_OUTSIDE_ROOTS]
    assert stamp_of(result)["inputs"] == []
    assert str(tmp_path) not in result.model_dump_json()


# --- the digest is of the bytes the body read (FR-065, research R10) -------------------------------------------


def test_a_partial_read_digests_only_the_bytes_read(project: Project) -> None:
    project.write("long.bin", b"head" + b"tail-never-read" * 100)

    def body(call: CallState) -> Envelope:
        with call.report.open_input("long.bin") as handle:
            assert handle.read(4) == b"head"
        return ok()

    stamp = stamp_of(chain(body).call(TOOL, encoded({}), context(project)))

    assert stamp["inputs"] == [{"path": "long.bin", "sha256": sha256(b"head")}]


def test_an_edit_in_place_between_reads_digests_what_the_body_read(project: Project) -> None:
    # Far past the handle's read-ahead buffer, so the body's second read sees the edit.
    edit_at = 1 << 17
    path = project.write("part.bin", b"a" * (2 * edit_at))
    read: list[bytes] = []

    def body(call: CallState) -> Envelope:
        with call.report.open_input("part.bin") as handle:
            read.append(handle.read(4))
            with path.open("r+b") as writer:  # the same file, rewritten in place, not replaced
                writer.seek(edit_at)
                writer.write(b"XXXX")
            read.append(handle.read())
        return ok()

    stamp = stamp_of(chain(body).call(TOOL, encoded({}), context(project)))

    assert b"XXXX" in read[1]
    assert stamp["inputs"][0]["sha256"] == sha256(b"".join(read))
    assert stamp["inputs"][0]["sha256"] != sha256(b"a" * (2 * edit_at))


def test_every_read_method_of_the_handle_is_digested(project: Project) -> None:
    data = b"line one\nline two\nrest of it"
    project.write("lines.txt", data)

    def body(call: CallState) -> Envelope:
        with call.report.open_input("lines.txt") as handle:
            first = handle.readline()
            buffer = bytearray(5)
            count = handle.readinto(buffer)
            rest = handle.read1(4) + handle.read()
        assert first + bytes(buffer[:count]) + rest == data
        return ok()

    stamp = stamp_of(chain(body).call(TOOL, encoded({}), context(project)))

    assert stamp["inputs"][0]["sha256"] == sha256(data)


def test_the_handle_cannot_seek_and_gives_no_descriptor(project: Project) -> None:
    project.write("part.yaml", b"abc")

    def body(call: CallState) -> Envelope:
        with call.report.open_input("part.yaml") as handle:
            assert not handle.seekable()
            with pytest.raises(OSError):
                handle.seek(0)
            with pytest.raises(OSError):
                handle.fileno()
        return ok()

    assert chain(body).call(TOOL, encoded({}), context(project)).status is EnvelopeStatus.ok


def test_a_body_that_reads_an_input_and_then_raises_stamps_that_input(project: Project) -> None:
    project.write("part.yaml", b"name: bracket\n")

    def body(call: CallState) -> Envelope:
        with call.report.open_input("part.yaml") as handle:
            handle.read()
        raise RuntimeError("the body broke after reading")

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert result.status is EnvelopeStatus.error
    assert codes_of(result) == [findings.TOOL_FAILED]
    assert stamp_of(result)["inputs"] == [{"path": "part.yaml", "sha256": sha256(b"name: bracket\n")}]


def test_an_uncaught_containment_refusal_keeps_its_finding(project: Project, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_bytes(b"outside\n")

    def body(call: CallState) -> Envelope:
        call.report.open_input(outside)
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project))

    assert result.status is EnvelopeStatus.error
    assert codes_of(result) == [findings.TOOL_FAILED, findings.PROVENANCE_INPUT_OUTSIDE_ROOTS]
    assert stamp_of(result)["inputs"] == []
    assert str(tmp_path) not in result.model_dump_json()


# --- providers are resolved per call from the host (spec 010, FR-029, FR-066) -----------------------------------


def test_a_restarted_provider_is_stamped_with_its_new_process_digest(project: Project) -> None:
    host = Host({"kernel": KERNEL})
    tool = chain(Reads(providers=["kernel"]), providers=host)

    before = stamp_of(tool.call(TOOL, encoded({}), context(project)))
    host.kept["kernel"] = RegisteredProvider(name="kernel", version="1.4.2", code_sha256="d" * 64)
    after = stamp_of(tool.call(TOOL, encoded({}), context(project)))

    assert before["providers"][0]["code_sha256"] == "a" * 64
    assert after["providers"][0]["code_sha256"] == "d" * 64
    assert [name for _, name in host.asked] == ["kernel", "kernel"]


def test_the_default_host_registers_no_provider(project: Project) -> None:
    schemas = {TOOL: no_argument_schemas(TOOL)}
    steps = _steps_for(ChainSlots(), schemas)._replace(validation=Accepting())
    tool = Chain._with_steps({TOOL: BoundTool(tool_descriptor(TOOL), Reads(providers=["kernel"]))}, steps)

    result = tool.call(TOOL, encoded({}), context(project))

    assert stamp_of(result)["providers"] == []
    assert len(field_invalid(result)) == 1


def test_the_host_gets_only_the_call_id_and_the_provider_name(project: Project) -> None:
    host = Host({"kernel": KERNEL})

    chain(Reads(providers=["kernel"]), providers=host).call(TOOL, encoded({}), context(project, "call-3c"))

    assert host.asked == [("call-3c", "kernel")]
    assert all(type(item) is str for asked in host.asked for item in asked)


# --- review round 2: refusals survive a failed stamp; digests freeze at the body boundary ---------------------


def test_a_refused_input_keeps_its_finding_when_the_stamp_fails(project: Project, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_bytes(b"outside\n")

    def body(call: CallState) -> Envelope:
        with pytest.raises(InputOutsideRoots):
            call.report.open_input(outside)
        return ok()

    result = chain(body).call(TOOL, encoded({}), context(project, benchhand_version=""))

    assert codes_of(result) == [findings.PROVENANCE_INPUT_OUTSIDE_ROOTS, findings.PROVENANCE_NOT_STAMPED]
    assert result.provenance is None


def test_a_read_after_a_report_copy_does_not_change_the_copy(project: Project) -> None:
    project.write("part.yaml", b"headtail")
    report = ToolReport(context(project))
    handle = report.open_input("part.yaml")
    handle.read(4)

    snapshot = copy.deepcopy(report)
    handle.read()
    handle.close()

    assert snapshot.inputs[0].sha256 == sha256(b"head")


class ReadsTheLeakedHandle:
    """A cache-position step that reads on, on the way out, from a handle the body left open."""

    def __init__(self, leaked: list[Any]) -> None:
        self.leaked = leaked

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        self.leaked[0].read()

    def commit(self, call: CallState) -> None:
        return None


def test_the_stamp_digests_only_what_the_body_read_before_it_returned(project: Project) -> None:
    project.write("part.yaml", b"headtail")
    leaked: list[Any] = []

    def body(call: CallState) -> Envelope:
        leaked.append(call.report.open_input("part.yaml"))
        leaked[0].read(4)
        return ok()

    schemas = {TOOL: no_argument_schemas(TOOL)}
    steps = _steps_for(ChainSlots(), schemas)._replace(
        validation=Accepting(), cache=ReadsTheLeakedHandle(leaked)
    )
    tool = Chain._with_steps({TOOL: BoundTool(tool_descriptor(TOOL), body)}, steps)

    stamp = stamp_of(tool.call(TOOL, encoded({}), context(project)))
    leaked[0].close()

    assert stamp["inputs"][0]["sha256"] == sha256(b"head")


def test_an_unknown_tool_is_marked_unknown_with_no_name_hash_or_contracts(project: Project) -> None:
    name = "unknown.tool_5a7c"

    result = chain(ok).call(name, encoded({}), context(project))

    stamp = stamp_of(result)
    assert stamp["unknown_tool"] is True
    assert "tool" not in stamp and "tool_sha256" not in stamp
    assert sha256(name.encode()) not in result.model_dump_json()
    assert "contracts" not in stamp
    assert "arguments_sha256" not in stamp
    assert name not in result.model_dump_json()


# --- every result is stamped (FR-048, SC-005) ------------------------------------------------------------------


def raises(call: CallState) -> Envelope:
    raise RuntimeError("the body broke")


def checked_class(descriptor: ToolDescriptor) -> ToolDescriptor:
    return descriptor.model_copy(update={"stage_gate_class": StageGateClass.seal, "access": Access.write})


OUTCOMES: dict[str, tuple[str, bytes, ToolDescriptor, Callable[[CallState], Envelope]]] = {
    "ok": (TOOL, encoded({}), tool_descriptor(TOOL), ok),
    "body error": (TOOL, encoded({}), tool_descriptor(TOOL), raises),
    "unknown tool": ("other.tool", encoded({}), tool_descriptor(TOOL), ok),
    "admin off cli": (TOOL, encoded({}), tool_descriptor(TOOL, Access.admin), ok),
    "arguments not parsed": (TOOL, b"{", tool_descriptor(TOOL), ok),
    "validation refused": (TOOL, encoded({"extra": 1}), tool_descriptor(TOOL), ok),
    "policy refused": (TOOL, encoded({}), checked_class(tool_descriptor(TOOL)), ok),
}


@pytest.mark.parametrize("outcome", list(OUTCOMES))
def test_every_outcome_carries_a_stamp_that_validates(project: Project, outcome: str) -> None:
    name, raw, descriptor, body = OUTCOMES[outcome]

    result = chain(body, descriptor=descriptor, validation="real").call(name, raw, context(project))

    stamp = stamp_of(result)
    assert CheckedEnvelope.model_validate(result.to_wire()).provenance is not None
    assert findings.PROVENANCE_NOT_STAMPED not in codes_of(result)
    assert stamp["cached"] is False
    assert ("arguments_sha256" in stamp) == (outcome in {"ok", "body error", "policy refused"})


def test_a_refused_call_carries_a_stamp_that_names_no_provider(project: Project) -> None:
    ran: list[CallState] = []

    def body(call: CallState) -> Envelope:
        ran.append(call)
        call.report.provider("kernel")
        return ok()

    result = chain(body, providers=(KERNEL,), descriptor=checked_class(tool_descriptor(TOOL))).call(
        TOOL, encoded({}), context(project)
    )

    assert result.status is not EnvelopeStatus.ok
    assert ran == []
    assert stamp_of(result)["providers"] == []


def test_a_validation_refusal_has_no_arguments_digest(project: Project) -> None:
    result = chain(ok, validation="real").call(TOOL, encoded({"extra": 1}), context(project))

    assert result.status is EnvelopeStatus.error
    assert "arguments_sha256" not in stamp_of(result)


# --- the stamp is the step's own (FR-034, FR-048, FR-066) ------------------------------------------------------


FORGED = {"tool": "forged.tool", "benchhand_version": "9", "inputs": [], "providers": [], "cached": True,
          "contracts": {"input": {"id": NO_ARGUMENTS_ID, "version": "9.9.9"},
                        "payload": {"id": NO_PAYLOAD_ID, "version": "9.9.9"}}}  # fmt: skip


def forging(call: CallState) -> Envelope:
    return CheckedEnvelope.model_validate({**ok().to_wire(), "provenance": FORGED})


def test_a_stamp_the_body_set_is_replaced_by_the_steps_own(project: Project) -> None:
    stamp = stamp_of(chain(forging).call(TOOL, encoded({}), context(project)))

    assert stamp["tool"] == TOOL
    assert stamp["cached"] is False


def test_a_stamp_that_cannot_be_built_gives_not_stamped_in_its_place(project: Project) -> None:
    result = chain(forging).call(TOOL, encoded({}), context(project, benchhand_version=""))

    assert result.status is EnvelopeStatus.ok
    assert codes_of(result) == [findings.PROVENANCE_NOT_STAMPED]
    assert result.provenance is None
    assert "provenance" not in result.to_wire()
