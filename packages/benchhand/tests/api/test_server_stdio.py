# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s server through a scripted stdio client (spec 014, FR-001, FR-004 to FR-028; design-v8.7 §14,
M1.7; bead bhn-yxm1r.7).

Each test builds the edge as ``main()`` does for ``benchhand mcp`` (``build_edge(server=True)``) and runs
``serve()`` on two pipes, on a thread of its own, as a client sees it: JSON-RPC lines in, lines out. The project is a
copy of ``tests/fixtures/lamp-fdm``, the v8 layout. The installed-wheel run of the same journey is
``tests/test_acceptance_rc5.py``."""

from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import re
import shutil
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio
import benchhand_contracts
import benchhand_core
import pytest
from benchhand import metrics
from benchhand.cli import main
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand.flags import FLAGS_FILE, decide, file_provider
from benchhand.server import serve as serve_module
from benchhand.server.serve import bound_root, serve
from benchhand_contracts import Envelope
from benchhand_core.guide.bootstrap import INSTRUCTIONS_BUDGET_BYTES, server_instructions
from benchhand_core.jobs.paths import STATE_FOLDER
from benchhand_core.middleware.registry import BODY_WITHOUT_DESCRIPTOR, REGISTRY_FILE
from benchhand_core.tools import project_open as project_open_tool
from confirm_support import confirming
from mcp.server.lowlevel.server import Server
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, MetricExportResult, MetricsData
from repo_support import CHECKOUT

REPOSITORY = CHECKOUT
LAMP_FDM = REPOSITORY / "tests" / "fixtures" / "lamp-fdm"
BUNDLED = Path(benchhand_contracts.__file__).parent / "tools"
WAIT_S = 30
BOOTSTRAP = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
INSTRUCTIONS = server_instructions(decide(file_provider()).enabled)
"""The instructions the server must send byte for byte: the bootstrap message and the agent map in brief, which
packages/benchhand-core/tests/api/test_walkthrough_guides.py holds to the flow and the registry (bead bhn-4nv94)."""
HANDSHAKE_VERSIONS = ("2025-06-18", "2025-11-25")
MODERN_VERSION = "2026-07-28"
M1_TOOLS = {"project.open", "flow.guide", "record.read", "env.doctor"}
"""The read tools of design-v8.7 §14's M1.7 row, which the server must list."""
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


def host(cwd: Path, tmp_path: Path) -> Host:
    """The host of a server started in ``cwd``, with a user configuration folder and state of the test's own."""
    (tmp_path / "user-config").mkdir(exist_ok=True)
    return Host(
        cwd=cwd,
        user_config_dir=tmp_path / "user-config",
        home=tmp_path,
        package_dir=Path(benchhand_core.__file__).parent,
        flag_provider=file_provider,
        environ={"BENCHHAND_STATE_DIR": str(tmp_path / "state"), "PATH": os.environ.get("PATH", "")},
    )


def v8_view() -> list[str]:
    """The ``mcp`` view of ``benchhand mcp``, generated from the bundled registry: each tool that isn't admin, sets
    ``v8_layout`` and has no flag or one that the shipped flags.json turns on (FR-011, FR-062; design-v8.7 §14,
    M1.7)."""
    registry = json.loads((BUNDLED / "registry.json").read_text(encoding="utf-8"))
    shipped = file_provider(FLAGS_FILE)
    return sorted(
        descriptor["name"]
        for entry in registry["tools"]
        if (descriptor := entry["descriptor"])["access"] != "admin"
        and descriptor.get("v8_layout") is True
        and ((flag := descriptor.get("flag")) is None or shipped.resolve_boolean_details(flag, False).value)
    )


AUDIT_LOGS = ".benchhand/logs/"
"""Where each call's audit entry and chain log go, a refused call's included (spec 011, FR-043)."""


def tree(folder: Path) -> dict[str, bytes]:
    """Every file below ``folder`` with its bytes, by path relative to it, but the call logs."""
    files = {
        path.relative_to(folder).as_posix(): path for path in sorted(folder.rglob("*")) if path.is_file()
    }
    return {name: path.read_bytes() for name, path in files.items() if not name.startswith(AUDIT_LOGS)}


class Client:
    """``serve()`` on two pipes on a thread of its own, and the client's end of both, initialized."""

    def __init__(self, edge: Edge, *, protocol: str = "2025-06-18") -> None:
        self.exit: int | None = None
        self.failure: BaseException | None = None
        self.notifications: list[dict[str, Any]] = []
        self._replies: queue.Queue[bytes] = queue.Queue()
        self._next = 0
        in_read, in_write = os.pipe()
        out_read, out_write = os.pipe()
        self._to_server = os.fdopen(in_write, "wb")
        self._from_server = os.fdopen(out_read, "rb")
        self._server = threading.Thread(
            target=self._serve, args=(edge, os.fdopen(in_read, "rb"), os.fdopen(out_write, "wb")), daemon=True
        )
        self._server.start()
        threading.Thread(target=self._read_replies, daemon=True).start()
        if protocol == MODERN_VERSION:
            # No handshake on the stateless era: the client asks what the server is, and every request carries its
            # own protocol version.
            meta = {
                "io.modelcontextprotocol/protocolVersion": protocol,
                "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": {},
            }
            self.initialized = self.request("server/discover", {"_meta": meta})
            return
        self.initialized = self.request("initialize", {**INITIALIZE["params"], "protocolVersion": protocol})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _serve(self, edge: Edge, stdin: Any, stdout: Any) -> None:
        sink = io.TextIOWrapper(stdout, encoding="utf-8")
        try:
            self.exit = serve(edge, stdin=stdin, stdout=anyio.wrap_file(sink))
        except BaseException as error:  # noqa: BLE001 - reported by the test
            self.failure = error
        finally:
            sink.close()

    def _read_replies(self) -> None:
        while line := self._from_server.readline():
            self._replies.put(line)

    def send(self, message: dict[str, Any]) -> None:
        self._to_server.write(json.dumps(message).encode() + b"\n")
        self._to_server.flush()

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """The reply to one request; each notification the server sent before it is kept in ``notifications``."""
        self._next += 1
        self.send({"jsonrpc": "2.0", "id": self._next, "method": method, "params": params})
        while "id" not in (reply := json.loads(self._replies.get(timeout=WAIT_S))):
            self.notifications.append(reply)
        assert reply["id"] == self._next, reply
        return reply

    def call(
        self, tool: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """``ask``, and for an ``init`` the server refuses as unconfirmed, the call its refusal names (the user's yes,
        ``confirm_support``)."""
        return confirming(self.ask, tool, arguments, meta)

    def ask(self, tool: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None) -> dict[str, Any]:
        """The result of ``tools/call`` of ``tool``, with ``meta`` as its ``_meta`` when given, checked: its text
        block is the structured envelope as compact JSON, the envelope passes its contract, and it is a tool error
        exactly when its status is ``error``."""
        params: dict[str, Any] = {"name": tool, "arguments": arguments}
        if meta is not None:
            params["_meta"] = meta
        result = self.request("tools/call", params)["result"]
        envelope = result["structuredContent"]
        assert [block["type"] for block in result["content"]] == ["text"]
        assert json.loads(result["content"][0]["text"]) == envelope
        Envelope.model_validate(envelope)
        assert result.get("isError", False) == (envelope["status"] == "error")
        return envelope

    def end_input(self) -> int | None:
        """Close the server's input and give its exit status, once it stopped within the wait."""
        self._to_server.close()
        self._server.join(WAIT_S)
        assert not self._server.is_alive(), "the server kept serving after end of input"
        assert self.failure is None, self.failure
        return self.exit


@pytest.fixture
def lamp(tmp_path: Path) -> Path:
    """A copy of the lamp-fdm fixture, which holds a benchhand.toml with no project id yet."""
    copy = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, copy)
    return copy.resolve()


@pytest.fixture
def unbound(tmp_path: Path) -> Iterator[Client]:
    """A server started in a folder that holds no project, so its session is unbound."""
    work = tmp_path / "work"
    work.mkdir()
    client = Client(build_edge(None, host(work, tmp_path), server=True))
    yield client
    client.end_input()


def test_initialize_gives_the_bootstrap_instructions_and_tools_alone(unbound: Client) -> None:
    result = unbound.initialized["result"]

    assert result["instructions"] == INSTRUCTIONS
    assert result["instructions"].startswith(BOOTSTRAP)
    assert len(result["instructions"].encode()) <= INSTRUCTIONS_BUDGET_BYTES
    assert set(result["capabilities"]) == {"tools"}
    assert result["serverInfo"]["name"] == "benchhand"


@pytest.mark.parametrize("protocol", [*HANDSHAKE_VERSIONS, MODERN_VERSION])
def test_each_negotiated_protocol_version_gets_the_bootstrap_instructions_byte_for_byte(
    protocol: str, tmp_path: Path
) -> None:
    """FR-007, FR-010: 2025-06-18 and 2025-11-25 negotiate by ``initialize``, and 2026-07-28, which has no
    handshake, by ``server/discover``; each answers spec 008's text, and the handshake ones the version asked for."""
    work = tmp_path / "work"
    work.mkdir()
    client = Client(build_edge(None, host(work, tmp_path), server=True), protocol=protocol)

    result = client.initialized["result"]

    assert result["instructions"] == INSTRUCTIONS
    assert result["instructions"].startswith(BOOTSTRAP)
    if protocol != MODERN_VERSION:
        assert result["protocolVersion"] == protocol
    assert client.end_input() == 0


def test_the_server_with_the_shipped_flags_lists_the_eight_model_tools(unbound: Client) -> None:
    """bhn-ir1q2: the shipped flags.json turns kernel-tools on, so an installed ``benchhand mcp`` lets an agent build a
    saved version."""
    tools = unbound.request("tools/list", {})["result"]["tools"]

    assert sorted(tool["name"] for tool in tools if tool["name"].startswith("model.")) == [
        "model.build",
        "model.diff",
        "model.export",
        "model.inspect",
        "model.interference",
        "model.mass_props",
        "model.measure",
        "model.section",
    ]


def test_the_tool_list_is_the_mcp_view_with_the_bundled_schemas_and_descriptor_hints(unbound: Client) -> None:
    tools = unbound.request("tools/list", {})["result"]["tools"]

    assert [tool["name"] for tool in tools] == v8_view()
    assert M1_TOOLS <= set(v8_view())
    registry = json.loads((BUNDLED / "registry.json").read_text(encoding="utf-8"))
    descriptors = {entry["descriptor"]["name"]: entry["descriptor"] for entry in registry["tools"]}
    for tool in tools:
        name = tool["name"]
        assert tool["inputSchema"] == json.loads(
            (BUNDLED / f"{name}.input.schema.json").read_text("utf-8")
        ), name
        assert tool["outputSchema"] == json.loads(
            (BUNDLED / f"{name}.output.schema.json").read_text("utf-8")
        ), name
        descriptor = descriptors[name]
        assert (tool["title"], tool["description"]) == (descriptor["title"], descriptor["description"])
        hints = descriptor["annotations"]
        assert tool["annotations"] == {
            "readOnlyHint": hints["read_only"],
            "destructiveHint": hints["destructive"],
            "idempotentHint": hints["idempotent"],
            "openWorldHint": hints["open_world"],
        }


def test_an_unbound_server_opens_lamp_fdm_and_names_the_next_action(unbound: Client, lamp: Path) -> None:
    guide = unbound.call("flow.guide", {})
    assert [(action["tool"], action["arguments"]) for action in guide["next_actions"]] == [
        ("project.open", {})
    ]

    refused = unbound.call("project.open", {"folder": str(lamp)})
    assert refused["status"] == "refused"
    assert [finding["code"] for finding in refused["findings"]] == ["project.not_found"]
    [create] = refused["next_actions"]
    assert (create["tool"], create["needs_user"]) == ("project.open", True)
    assert {key: value for key, value in create["arguments"].items() if key != "init_confirmation"} == {
        "folder": str(lamp),
        "init": True,
    }
    assert re.fullmatch("[0-9a-f]{32}", create["arguments"]["init_confirmation"])

    opened = unbound.call("project.open", {"folder": str(lamp), "init": True})
    assert opened["status"] == "ok"
    payload = opened["payload"]
    assert (payload["root"], payload["source"], payload["read_only"]) == (str(lamp), "project_open", False)
    assert f'id = "{payload["project_id"]}"' in (lamp / "benchhand.toml").read_text(encoding="utf-8")

    staged = unbound.call("flow.guide", {})
    assert staged["payload"]["stage"] == "ground"
    assert [action["tool"] for action in staged["next_actions"]] == ["env.doctor"]

    part = unbound.call("record.read", {"path": "parts/LMP-0001/part.toml"})
    assert part["payload"] == {
        "path": "parts/LMP-0001/part.toml",
        "text": (lamp / "parts/LMP-0001/part.toml").read_text(encoding="utf-8"),
        "sha256": hashlib.sha256((lamp / "parts/LMP-0001/part.toml").read_bytes()).hexdigest(),
        "total_size": (lamp / "parts/LMP-0001/part.toml").stat().st_size,
        "offset": 0,
        "length": (lamp / "parts/LMP-0001/part.toml").stat().st_size,
    }

    doctor = unbound.call("env.doctor", {})
    fea = next(check for check in doctor["payload"]["checks"] if check["id"] == "fea.solver")
    assert (doctor["status"], fea["status"]) == ("ok", "skip")


def test_a_server_started_in_lamp_fdm_is_bound_to_it_and_keeps_it(tmp_path: Path, lamp: Path) -> None:
    other = tmp_path / "other"
    shutil.copytree(LAMP_FDM, other)
    client = Client(build_edge(None, host(lamp, tmp_path), server=True))

    opened = client.call("project.open", {"init": True})
    elsewhere = client.call("project.open", {"folder": str(other), "init": True})
    read = client.call("record.read", {"path": "benchhand.toml"})

    assert (opened["status"], opened["payload"]["source"], opened["payload"]["root"]) == (
        "ok",
        "working_directory",
        str(lamp),
    )
    assert (elsewhere["status"], [f["code"] for f in elsewhere["findings"]]) == (
        "refused",
        ["project.session_bound"],
    )
    assert "id =" not in (other / "benchhand.toml").read_text(encoding="utf-8")
    assert read["payload"]["text"] == (lamp / "benchhand.toml").read_text(encoding="utf-8")
    assert client.end_input() == 0


BUILTIN_MANIFEST_CHECKS = {
    "provider.manifest.dynamics_mujoco": "pass",
    "provider.manifest.freecad": "pass",
    "provider.manifest.sheet_flatmat": "pass",
    "provider.manifest.solver_calculix": "pass",
    "provider.manifest.topopt_scikit": "pass",
}
"""The doctor's manifest check of each built-in provider, on a server whose settings discovery read still hold."""


def test_a_server_bound_to_lamp_fdm_keeps_its_providers_after_its_own_init_rewrites_benchhand_toml(
    tmp_path: Path, lamp: Path
) -> None:
    """Bead bhn-9v7xw: ``--project`` binds the uninitialised copy at start, so the provider host reads its
    ``benchhand.toml`` before ``project.open`` with ``init`` writes ``[project] id`` into it. The provider call on the
    same server after that isn't refused as changed settings (``infra.provider.manifest_changed``)."""
    client = Client(build_edge(lamp, host(tmp_path, tmp_path), server=True))

    opened = client.call("project.open", {"init": True})
    doctor = client.call("env.doctor", {})
    assert client.end_input() == 0

    assert (opened["status"], opened["payload"]["source"]) == ("ok", "option")
    assert f'id = "{opened["payload"]["project_id"]}"' in (lamp / "benchhand.toml").read_text(
        encoding="utf-8"
    )
    checks = [check for check in doctor["payload"]["checks"] if check["id"].startswith("provider.")]
    manifests = {
        check["id"]: check["status"] for check in checks if check["id"].startswith("provider.manifest.")
    }
    assert manifests == BUILTIN_MANIFEST_CHECKS
    codes = {fact["value"] for check in checks for fact in check.get("facts", []) if fact["name"] == "code"}
    assert "infra.provider.manifest_changed" not in codes
    # The provider checks judged the file init wrote, and the run's report names the one it loaded at start, so the
    # stamp is withheld rather than credit the start's bytes.
    assert "provenance" not in doctor
    assert "chain.provenance.not_stamped" in {finding["code"] for finding in doctor["findings"]}


def test_a_settings_edit_after_the_servers_own_init_is_not_taken_and_its_providers_stay_refused(
    tmp_path: Path, lamp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-9v7xw, review r1: an editor adds an out-of-range ``[freecad] addon_fetch_timeout_s`` once init wrote
    ``[project] id`` and before the host is told. The file no longer holds the bytes init wrote, so the host takes
    nothing, and the doctor's provider checks on the same server fail as changed settings."""
    real_open = project_open_tool.open_project

    def open_then_edit(folder: Path, **options: Any) -> Any:
        opened = real_open(folder, **options)
        with (folder / "benchhand.toml").open("a", encoding="utf-8") as file:
            file.write("\n[freecad]\naddon_fetch_timeout_s = 0\n")
        return opened

    monkeypatch.setattr(project_open_tool, "open_project", open_then_edit)
    client = Client(build_edge(lamp, host(tmp_path, tmp_path), server=True))

    opened = client.call("project.open", {"init": True})
    doctor = client.call("env.doctor", {})
    assert client.end_input() == 0

    assert opened["status"] == "ok"
    checks = [check for check in doctor["payload"]["checks"] if check["id"].startswith("provider.")]
    codes = {fact["value"] for check in checks for fact in check.get("facts", []) if fact["name"] == "code"}
    assert "infra.provider.manifest_changed" in codes
    assert "pass" not in {check["status"] for check in checks if check["id"].startswith("provider.manifest.")}


def test_a_tool_of_the_old_layout_is_an_unknown_tool_and_leaves_a_v8_project_as_it_was(
    tmp_path: Path, lamp: Path
) -> None:
    """A direct call to ``version.seal``, which would write the old layout's state into the folder, is refused as an
    unknown tool: the tree is unchanged and the project opens again."""
    client = Client(build_edge(None, host(lamp, tmp_path), server=True))
    opened = client.call("project.open", {"init": True})
    before = tree(lamp)

    written = client.call("version.seal", {})
    not_built = client.call("selection.assess", {})
    assert client.end_input() == 0

    assert opened["status"] == "ok"
    assert (written["status"], [finding["code"] for finding in written["findings"]]) == (
        "error",
        ["chain.dispatch.unknown_tool"],
    )
    assert [finding["code"] for finding in not_built["findings"]] == ["chain.dispatch.unknown_tool"]
    assert tree(lamp) == before
    assert not (lamp / "design").exists()
    again = Client(build_edge(None, host(lamp, tmp_path), server=True))
    reopened = again.call("project.open", {})
    assert again.end_input() == 0
    assert (reopened["status"], reopened["payload"]["project_id"]) == ("ok", opened["payload"]["project_id"])


def test_an_unknown_tool_is_the_chains_error_envelope_not_a_protocol_error(unbound: Client) -> None:
    envelope = unbound.call("no.such_tool", {})

    assert envelope["status"] == "error"
    assert [finding["code"] for finding in envelope["findings"]] == ["chain.dispatch.unknown_tool"]


def test_invalid_arguments_reach_the_chain_as_sent(unbound: Client) -> None:
    envelope = unbound.call("record.read", {"path": "../benchhand.toml"})

    assert [finding["code"] for finding in envelope["findings"]] == ["chain.validation.argument_invalid"]


def test_end_of_input_ends_the_server_with_status_0(tmp_path: Path) -> None:
    client = Client(build_edge(None, host(tmp_path, tmp_path), server=True))

    assert client.end_input() == 0


def test_every_request_written_before_end_of_input_is_answered_before_the_server_exits(
    tmp_path: Path,
) -> None:
    """Bead bhn-zajv8: a scripted client that writes its requests and closes stdin at once gets every reply. The
    server drains the requests it read, calls included, and flushes their replies before it exits on end of input,
    where it had exited without them, or refused a call as shutting down."""
    work = tmp_path / "work"
    work.mkdir()
    calls = 6
    script = [
        INITIALIZE,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        *(
            {"jsonrpc": "2.0", "id": 2 + number, "method": "tools/call", "params": {"name": "flow.guide"}}
            for number in range(calls)
        ),
    ]
    sink = io.StringIO()
    stdin = io.BytesIO(b"".join(json.dumps(message).encode() + b"\n" for message in script))

    status = serve(
        build_edge(None, host(work, tmp_path), server=True), stdin=stdin, stdout=anyio.wrap_file(sink)
    )

    replies = [json.loads(line) for line in sink.getvalue().splitlines()]
    by_id = {reply["id"]: reply for reply in replies}
    assert status == 0
    assert sorted(reply["id"] for reply in replies) == [0, 1, *range(2, 2 + calls)]  # each exactly once
    assert by_id[0]["result"]["serverInfo"]["name"] == "benchhand"
    assert by_id[1]["result"]["tools"]
    for number in range(calls):
        result = by_id[2 + number]["result"]
        assert (result["structuredContent"]["status"], result["isError"]) == ("ok", False)


def test_a_project_option_without_a_benchhand_toml_is_a_start_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("BENCHHAND_STATE_DIR", str(tmp_path / "state"))

    with pytest.raises(SystemExit) as stopped:
        main(["mcp", "--project", str(empty)])

    out, err = capsys.readouterr()
    assert (stopped.value.code, out) == (2, "")
    assert "cli.project_required" in err


@pytest.fixture
def servers(monkeypatch: pytest.MonkeyPatch) -> list[Server[Any]]:
    """Each SDK ``Server`` that ``serve()`` builds in the test, in the order it built them."""
    built: list[Server[Any]] = []

    class Recorded(Server[Any]):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(serve_module, "Server", Recorded)
    return built


def test_the_server_carries_no_sdk_telemetry_middleware(tmp_path: Path, servers: list[Server[Any]]) -> None:
    """FR-043, research R6: the SDK installs its ``OpenTelemetryMiddleware`` by default; the server's list is empty,
    so spec 011's telemetry slot stays the only one and no span is made."""
    work = tmp_path / "work"
    work.mkdir()
    client = Client(build_edge(None, host(work, tmp_path), server=True))
    client.call("flow.guide", {})
    assert client.end_input() == 0

    [server] = servers
    assert server.middleware == []


def test_a_registry_with_a_body_lacking_a_descriptor_is_a_refused_start(
    tmp_path: Path,
    lamp: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    servers: list[Server[Any]],
) -> None:
    """FR-004: a registry that ``ToolRegistry.load`` refuses ends the start: the finding's code on stderr, a non-zero
    exit, nothing on stdout, and no server built, so no tool is served."""
    folder = tmp_path / "registry"
    shutil.copytree(BUNDLED, folder)
    registry = json.loads((folder / REGISTRY_FILE).read_text(encoding="utf-8"))
    registry["tools"] = [entry for entry in registry["tools"] if entry["descriptor"]["name"] != "env.doctor"]
    (folder / REGISTRY_FILE).write_text(json.dumps(registry), encoding="utf-8")
    for name, value in {
        "HOME": tmp_path,
        "XDG_CONFIG_HOME": tmp_path / "xdg-config",
        "XDG_STATE_HOME": tmp_path / "xdg-state",
        "XDG_CACHE_HOME": tmp_path / "xdg-cache",
        "XDG_DATA_HOME": tmp_path / "xdg-data",
        "BENCHHAND_STATE_DIR": tmp_path / "state",
    }.items():
        monkeypatch.setenv(name, str(value))
    real = Host.current
    monkeypatch.setattr(Host, "current", lambda: replace(real(), registry_folder=folder))

    with pytest.raises(SystemExit) as stopped:
        main(["mcp", "--project", str(lamp)])

    out, err = capsys.readouterr()
    assert stopped.value.code == 2
    assert out == ""
    assert BODY_WITHOUT_DESCRIPTOR in err
    assert "env.doctor" in err
    assert servers == []


def _one_point() -> MetricsData:
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    provider.get_meter("benchhand").create_counter("benchhand.cache.hits").add(1, {"kind": "part"})
    data = reader.get_metrics_data()
    provider.shutdown()
    assert data is not None
    return data


def _metrics_files_under(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*") if not path.is_dir())


def _session_files(client: Client, record: Callable[[], Path | None]) -> None:
    """Export one point to the file the session's binding names, as ``benchhand mcp`` does, and end the session."""
    exporter = metrics.JsonLinesExporter(record)
    assert exporter.export(_one_point()) is MetricExportResult.SUCCESS
    assert client.end_input() == 0


def test_a_bound_and_an_unbound_session_write_metrics_only_in_the_project_and_nothing_in_home(
    tmp_path: Path, private_user_state: Path
) -> None:
    """ADR-0035: ``benchhand mcp`` writes its metrics to the file of the project its session is bound to, and none
    while it is unbound; nothing goes to HOME, the user state folder or the state directory the host names."""
    work, project = tmp_path / "work", tmp_path / "lamp-fdm"
    work.mkdir()
    shutil.copytree(LAMP_FDM, project)
    unbound_edge = build_edge(None, host(work, tmp_path), server=True)
    _session_files(Client(unbound_edge), lambda: bound_root(unbound_edge))
    bound_edge = build_edge(None, host(project.resolve(), tmp_path), server=True)
    client = Client(bound_edge)
    assert client.call("project.open", {"init": True})["status"] == "ok"
    _session_files(client, lambda: bound_root(bound_edge))

    assert _metrics_files_under(private_user_state) == []
    written = [path for path in _metrics_files_under(tmp_path) if path.name.startswith("metrics")]
    assert written == [
        project.resolve() / STATE_FOLDER / metrics.FILE_NAME,
        project.resolve() / STATE_FOLDER / metrics.LOCK_NAME,
    ]
    assert not (work / STATE_FOLDER).exists()
