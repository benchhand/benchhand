# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report of the FreeCAD provider (spec 015, FR-033, FR-058; research R13; task T016).

The report is built in process from a stand-in ``FreeCAD`` module, because the workspace environment has no FreeCAD,
and the provider process runs under a stand-in ``freecadcmd`` (``freecad_stand_in.py``).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest
from benchhand_cad_app_freecad import EXIT_NO_RUNTIME
from benchhand_cad_app_freecad.runtime_report import (
    ADDONS_FILE,
    MARKER_FILE,
    MAX_MARKER_BYTES,
    MAX_RECORD_BYTES,
    RuntimeReporter,
    environment_addons,
    read_capped,
)
from benchhand_contracts import ContractViolation, violations
from benchhand_contracts.models.common.runtime_schema import RuntimeAddon
from benchhand_core.freecad.environment import ADDONS_FILE as BUILT_ADDONS_FILE
from benchhand_core.providers.environments.store import MARKER_FILE as BUILT_MARKER_FILE
from benchhand_core.providers.environments.store import MAX_MARKER_BYTES as BUILT_MAX_MARKER_BYTES
from benchhand_provider import contract, framing
from freecad_stand_in import (
    Codeload,
    build_environment,
    codeload,  # noqa: F401 - a fixture
    make_environment,
    make_stand_in,
)
from repo_support import CHECKOUT

RECORD_ID = "https://benchhand.dev/contracts/provider/environment-record.schema.json"
REPORT_ID = "https://benchhand.dev/contracts/common/runtime.schema.json#/$defs/RuntimeReport"
SOURCE = Path(__file__).resolve().parents[1] / "src"

SHEET_METAL = RuntimeAddon(
    url="https://github.com/shaise/FreeCAD_SheetMetal", commit="5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c"
)
FASTENERS = RuntimeAddon(
    url="https://github.com/shaise/FreeCAD_FastenersWB", commit="e1f0d9c8b7a6958473625140f9e8d7c6b5a49382"
)


class StandInFreeCAD:
    """The ``FreeCAD`` module of a FreeCAD 1.1.4, counting its version reads."""

    def __init__(self) -> None:
        self.reads = 0

    def Version(self) -> list[str]:  # noqa: N802 - FreeCAD's own name
        self.reads += 1
        return ["1", "1", "4", "45912 (Git)", "2026/05/01 10:00:00", "main", "abc123"]


@pytest.fixture
def freecad(monkeypatch: pytest.MonkeyPatch) -> StandInFreeCAD:
    stand_in = StandInFreeCAD()
    monkeypatch.setitem(sys.modules, "FreeCAD", types.SimpleNamespace(Version=stand_in.Version))
    return stand_in


def test_report_names_freecad_its_version_and_both_addons_sorted_by_url(freecad: StandInFreeCAD) -> None:
    report = RuntimeReporter([SHEET_METAL, FASTENERS]).report()

    wire = report.model_dump(mode="json")
    assert wire == {
        "name": "freecad",
        "version": "1.1.4",
        "addons": [
            {
                "url": "https://github.com/shaise/FreeCAD_FastenersWB",
                "commit": "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
            },
            {
                "url": "https://github.com/shaise/FreeCAD_SheetMetal",
                "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
            },
        ],
    }
    assert violations(REPORT_ID, wire) == []


def test_report_with_no_addons_has_an_empty_list(freecad: StandInFreeCAD) -> None:
    assert RuntimeReporter().report().model_dump(mode="json") == {
        "name": "freecad",
        "version": "1.1.4",
        "addons": [],
    }


def test_report_is_built_once_per_reporter(freecad: StandInFreeCAD) -> None:
    reporter = RuntimeReporter([FASTENERS])

    first, second = reporter.report(), reporter.report()

    assert second is first
    assert freecad.reads == 1


def test_a_report_whose_addon_url_holds_a_control_character_is_refused_and_not_kept(
    freecad: StandInFreeCAD,
) -> None:
    """The generated model's URL pattern lets U+0001 through; the published schema doesn't (common/url)."""
    broken = RuntimeAddon(url="https://github.com/shaise/FreeCAD\u0001SheetMetal", commit=SHEET_METAL.commit)
    reporter = RuntimeReporter([broken])

    with pytest.raises(ValueError, match="breaks common/runtime") as refused:
        reporter.report()
    assert violation_of(refused.value).pointer == "/addons/0/url"
    with pytest.raises(ValueError, match="breaks common/runtime"):
        reporter.report()  # nothing was kept: the next call checks again
    assert freecad.reads == 2


def test_a_failed_version_read_builds_no_report_and_the_next_call_reads_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "FreeCAD", types.SimpleNamespace(Version=lambda: ["1", "1"]))
    reporter = RuntimeReporter()
    with pytest.raises(ValueError, match="no major, minor and patch"):
        reporter.report()

    monkeypatch.setitem(sys.modules, "FreeCAD", types.SimpleNamespace(Version=lambda: ["1", "1", "4"]))

    assert reporter.report().version == "1.1.4"


INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": 1,
        "host": {"name": "benchhand", "version": "0"},
        "capabilities": {"hooks": ["cli"], "features": ["progress", "cancel", "artifacts"]},
        "limits": {},
    },
}
SHIPPED_MANIFEST = (
    CHECKOUT / "packages/benchhand-core/src/benchhand_core/providers/builtin/freecad/benchhand-provider.toml"
)
SHIPPED_ENTRY = tomllib.loads(SHIPPED_MANIFEST.read_text())["command"][2]
"""The code the shipped manifest's command gives ``freecadcmd -c``. With no ``BENCHHAND_FREECAD_ENVIRONMENT`` it
starts the provider under no environment."""


class Session:
    """One provider process on pipes, spoken to frame by frame."""

    def __init__(self, command: list[str]) -> None:
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(framing.encode_frame(framing.dumps(message)))
        self.process.stdin.flush()

    def reply(self) -> dict[str, Any]:
        assert self.process.stdout is not None
        body = framing.read_frame(self.process.stdout, lambda: framing.DEFAULT_MAX_MESSAGE_BYTES)
        assert body is not None, self.close()
        return framing.loads_strict(body)

    def close(self) -> bytes:
        """End the process; its standard error."""
        self.process.kill()
        _, stderr = self.process.communicate()
        return stderr


def probe_request(request_id: int, root: Path) -> dict[str, Any]:
    params = {"projectRoot": str(root), "outDir": str(root), "input": {"command": "probe", "args": []}}
    return {"jsonrpc": "2.0", "id": request_id, "method": "cli/run", "params": params}


def test_initialize_carries_the_runtime_report_and_validates_against_the_protocol(tmp_path: Path) -> None:
    """The shipped entry point under a stand-in ``freecadcmd`` of FreeCAD 1.1.4: ``initialize`` sends the report
    (FR-033), and the reply is a valid ``InitializeResult``."""
    stand_in = make_stand_in(tmp_path / "freecad")
    session = Session([str(stand_in.freecadcmd), "-c", SHIPPED_ENTRY])
    try:
        session.send(INITIALIZE)
        result = session.reply()["result"]
    finally:
        session.close()

    assert contract.check("InitializeResult", result) == []
    assert result["runtime"] == {"name": "freecad", "version": "1.1.4", "addons": []}
    # codeDigest is left out when the code can't be covered (an editable install), so it isn't part of the check
    assert sorted(set(result) - {"codeDigest"}) == [
        "features",
        "hooks",
        "limits",
        "needs",
        "protocolVersion",
        "provider",
        "runtime",
    ]


def test_the_runtime_report_is_built_once_per_process(tmp_path: Path) -> None:
    """Across ``initialize`` and two ``probe`` calls, the provider process reads FreeCAD's version once."""
    stand_in = make_stand_in(tmp_path / "freecad")
    session = Session([str(stand_in.freecadcmd), "-c", SHIPPED_ENTRY])
    try:
        session.send(INITIALIZE)
        assert "result" in session.reply()
        session.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        for request_id in (2, 3):
            session.send(probe_request(request_id, tmp_path))
            assert session.reply()["result"]["coverage"]["status"] == "unknown"
    finally:
        session.close()

    assert stand_in.version_reads() == [session.process.pid]


def test_a_freecad_whose_version_cant_be_read_starts_no_provider() -> None:
    """Under plain Python there is no ``FreeCAD`` module: the provider exits before it serves, and sends nothing."""
    done = subprocess.run(
        [sys.executable, "-m", "benchhand_cad_app_freecad"],
        input=framing.encode_frame(framing.dumps(INITIALIZE)),
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == EXIT_NO_RUNTIME
    assert done.stdout == b""
    assert b"no runtime report, so the provider doesn't start: No module named 'FreeCAD'" in done.stderr


def as_addon(addon: RuntimeAddon) -> dict[str, str]:
    return {"url": addon.url, "commit": addon.commit}


def test_the_addons_are_the_selected_environments_record_the_build_writes(
    tmp_path: Path,
    codeload: Codeload,  # noqa: F811
) -> None:
    """The provider reads the file that the environment build writes (``benchhand_core.freecad.environment``), in an
    environment spec 010's builder built with spec 015's steps, and the marker the builder writes beside it."""
    stand_in = make_stand_in(tmp_path / "freecad")
    environment = build_environment(tmp_path, stand_in, codeload, [as_addon(SHEET_METAL)])

    assert ADDONS_FILE == BUILT_ADDONS_FILE == "addons.json"
    assert (MARKER_FILE, MAX_MARKER_BYTES) == (BUILT_MARKER_FILE, BUILT_MAX_MARKER_BYTES)
    assert environment_addons(environment) == (SHEET_METAL,)


def test_a_record_copied_from_another_build_is_refused(tmp_path: Path, codeload: Codeload) -> None:  # noqa: F811
    """Two builds, of SheetMetal at two commits. The record of one copied into the other, as a cache restore of the
    wrong file would leave it, names a key that isn't the one in the environment's marker: it is refused, so the
    report never names the other build's commit."""
    stand_in = make_stand_in(tmp_path / "freecad")
    moved = SHEET_METAL.model_copy(update={"commit": FASTENERS.commit})
    selected = build_environment(tmp_path / "selected", stand_in, codeload, [as_addon(SHEET_METAL)])
    other = build_environment(tmp_path / "other", stand_in, codeload, [as_addon(moved)])
    assert environment_addons(other) == (moved,)

    shutil.copyfile(other / ADDONS_FILE, selected / ADDONS_FILE)

    with pytest.raises(ValueError, match="written for another environment than its marker names"):
        environment_addons(selected)


KEY = "a" * 64


def violation_of(error: BaseException) -> ContractViolation:
    """The contract violation an error keeps as its cause, however many errors wrap it."""
    cause: BaseException | None = error
    while cause is not None and not isinstance(cause, ContractViolation):
        cause = cause.__cause__
    assert cause is not None, f"{error!r} keeps no ContractViolation as its cause"
    return cause


def keyword_of(violation: ContractViolation) -> str:
    return violation.schema_path.rsplit("/", 1)[-1]


@pytest.mark.parametrize(
    ("record", "problem"),
    [
        (None, "can't be opened"),
        ("", "Expecting value"),
        ("not json", "Expecting value"),
        ('{"key": "' + "b" * 64 + '", "addons": []}', "written for another environment"),
    ],
    ids=["missing", "empty", "not json", "another key"],
)
def test_an_environment_whose_addon_record_cant_be_read_names_no_addons(
    tmp_path: Path, record: str | None, problem: str
) -> None:
    """Fail closed: an environment that names no addons, or only another build's, isn't taken to hold none. A bare
    list is the record of a build from before the record named its key."""
    environment = make_environment(tmp_path / "env")
    (environment / MARKER_FILE).write_text(json.dumps({"key": KEY}))
    if record is None:
        (environment / ADDONS_FILE).unlink()
    else:
        (environment / ADDONS_FILE).write_text(record)

    with pytest.raises(ValueError, match="addon record") as refused:
        environment_addons(environment)
    assert problem in str(refused.value)


@pytest.mark.parametrize(
    ("record", "pointer", "keyword", "missing"),
    [
        ([{"url": "https://x.test", "commit": "c" * 40}], "", "type", None),
        ({"addons": []}, "", "required", "key"),
        ({"key": KEY, "addons": {}}, "/addons", "type", None),
        ({"key": KEY, "addons": [{"url": "https://x.test"}]}, "/addons/0", "required", "commit"),
    ],
    ids=["a bare list", "no key", "not a list", "no commit"],
)
def test_a_record_that_breaks_its_contract_keeps_the_violation_as_the_cause(
    tmp_path: Path, record: object, pointer: str, keyword: str, missing: str | None
) -> None:
    """A bare list is the record of a build from before the record named its key. Each refusal keeps the
    ``ContractViolation``, so the pointer and the keyword it broke are fields, not text to search."""
    environment = make_environment(tmp_path / "env")
    (environment / MARKER_FILE).write_text(json.dumps({"key": KEY}))
    (environment / ADDONS_FILE).write_text(json.dumps(record))

    with pytest.raises(ValueError, match="addon record") as refused:
        environment_addons(environment)

    violation = violation_of(refused.value)
    assert (violation.pointer, keyword_of(violation), violation.missing) == (pointer, keyword, missing)


@pytest.mark.parametrize(
    "record",
    [
        [{"url": "https://leak.test/a-secret-path", "commit": "c" * 40}],
        {"key": KEY, "addons": {"url": "https://leak.test/a-secret-path"}},
    ],
    ids=["a bare list", "an object for the list"],
)
def test_a_refused_record_is_never_quoted_in_what_the_provider_prints(tmp_path: Path, record: object) -> None:
    """The violation's own message quotes the rejected value, a whole list or object of a file that isn't ours.
    It stays the cause; the error the provider prints names only the pointer and the keyword."""
    environment = make_environment(tmp_path / "env")
    (environment / MARKER_FILE).write_text(json.dumps({"key": KEY}))
    (environment / ADDONS_FILE).write_text(json.dumps(record))

    with pytest.raises(ValueError, match="addon record") as refused:
        environment_addons(environment)

    assert "leak.test" not in str(refused.value)


@pytest.mark.parametrize(
    "marker", [None, "", '{"key": 1}', "[]"], ids=["missing", "empty", "no key", "a list"]
)
def test_an_environment_whose_marker_names_no_key_names_no_addons(tmp_path: Path, marker: str | None) -> None:
    """The record's key is checked against the marker's: with no key in the marker, no record is taken."""
    environment = make_environment(tmp_path / "env")
    if marker is None:
        (environment / MARKER_FILE).unlink()
    else:
        (environment / MARKER_FILE).write_text(marker)

    with pytest.raises(ValueError, match="addon record"):
        environment_addons(environment)


@pytest.mark.parametrize("name", [ADDONS_FILE, MARKER_FILE])
def test_a_link_in_place_of_the_record_or_marker_is_refused(tmp_path: Path, name: str) -> None:
    """The link policy of the build's lookup: a link to an in-folder copy with the right bytes isn't read."""
    environment = make_environment(tmp_path / "env")
    (environment / f"{name}.copy").write_bytes((environment / name).read_bytes())
    (environment / name).unlink()
    (environment / name).symlink_to(f"{name}.copy")

    with pytest.raises(ValueError, match="addon record"):
        environment_addons(environment)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (ADDONS_FILE, f'{{"key": "{KEY}", "addons": [], "key": "{KEY}"}}'),
        (ADDONS_FILE, f'{{"key": "{KEY}", "addons": [], "addons": []}}'),
        (MARKER_FILE, f'{{"key": "{KEY}", "key": "{KEY}"}}'),
    ],
    ids=["record names its key twice", "record names its addons twice", "marker names its key twice"],
)
def test_a_record_or_marker_that_names_a_member_twice_is_refused(
    tmp_path: Path, name: str, text: str
) -> None:
    """Two equal members are as ambiguous as two that differ: the file is refused whichever would come last."""
    environment = make_environment(tmp_path / "env")
    (environment / MARKER_FILE).write_text(json.dumps({"key": KEY}))
    (environment / ADDONS_FILE).write_text(json.dumps({"key": KEY, "addons": []}))
    assert environment_addons(environment) == ()
    (environment / name).write_text(text)

    with pytest.raises(ValueError, match="a member appears twice"):
        environment_addons(environment)


def test_a_record_the_core_writes_is_the_generated_envelope_the_provider_reads(
    tmp_path: Path,
    codeload: Codeload,  # noqa: F811
) -> None:
    """One shape on both sides: the bytes of the core's build validate against the published ``AddonsRecord`` and
    the provider takes them."""
    stand_in = make_stand_in(tmp_path / "freecad")
    environment = build_environment(tmp_path, stand_in, codeload, [as_addon(SHEET_METAL)])

    assert violations(RECORD_ID, json.loads((environment / ADDONS_FILE).read_bytes())) == []
    assert environment_addons(environment) == (SHEET_METAL,)


@pytest.mark.parametrize(("name", "cap"), [(ADDONS_FILE, MAX_RECORD_BYTES), (MARKER_FILE, MAX_MARKER_BYTES)])
def test_an_oversized_file_is_refused_by_its_size_before_any_byte_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, cap: int
) -> None:
    environment = make_environment(tmp_path / "env")
    (environment / name).write_bytes(b" " * (cap + 1))
    asked: list[int] = []
    real_read = os.read
    monkeypatch.setattr(os, "read", lambda fd, size: asked.append(size) or real_read(fd, size))

    with pytest.raises(ValueError, match=f"{name} is over {cap} bytes"):
        read_capped(environment / name, cap)

    assert asked == []


@pytest.mark.parametrize(("name", "cap"), [(ADDONS_FILE, MAX_RECORD_BYTES), (MARKER_FILE, MAX_MARKER_BYTES)])
def test_a_file_of_exactly_its_cap_is_taken(tmp_path: Path, name: str, cap: int) -> None:
    environment = make_environment(tmp_path / "env")
    valid = (environment / name).read_bytes()
    (environment / name).write_bytes(valid + b" " * (cap - len(valid)))

    assert read_capped(environment / name, cap) == valid + b" " * (cap - len(valid))


class ShortReads:
    """``os.read`` that gives at most ``step`` bytes however many are asked for, and logs each request with the
    bytes returned before it. With ``grows``, the file never ends: a read the file can't fill is filled with spaces."""

    def __init__(self, step: int, *, grows: bool = False) -> None:
        self.step, self.grows = step, grows
        self.requests: list[tuple[int, int]] = []  # (bytes asked for, bytes returned before this read)
        self.returned = 0
        self._real = os.read

    def __call__(self, fd: int, size: int) -> bytes:
        self.requests.append((size, self.returned))
        chunk = self._real(fd, min(size, self.step))
        if not chunk and self.grows:
            chunk = b" " * min(size, self.step)
        self.returned += len(chunk)
        return chunk


def test_repeated_short_reads_are_each_asked_for_what_the_cap_leaves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each read is asked for the lesser of a chunk and what the cap and one more byte leave after the bytes
    returned so far, so short reads can't push a later request past the budget; the whole file arrives."""
    cap, chunk = 100, 16
    content = bytes(range(cap))
    path = tmp_path / "file"
    path.write_bytes(content)
    reads = ShortReads(step=5)
    monkeypatch.setattr(os, "read", reads)
    monkeypatch.setattr("benchhand_cad_app_freecad.runtime_report._CHUNK", chunk)

    assert read_capped(path, cap) == content

    assert len(reads.requests) > 10, "several short reads in a row"
    assert [asked for asked, _ in reads.requests] == [
        min(chunk, cap + 1 - before) for _, before in reads.requests
    ]
    assert reads.returned == cap


def test_a_file_that_grows_under_short_reads_is_refused_within_one_byte_of_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cap, chunk = 100, 16
    path = tmp_path / "file"
    path.write_bytes(b" " * cap)
    reads = ShortReads(step=7, grows=True)
    monkeypatch.setattr(os, "read", reads)
    monkeypatch.setattr("benchhand_cad_app_freecad.runtime_report._CHUNK", chunk)

    with pytest.raises(ValueError, match=f"file is over {cap} bytes"):
        read_capped(path, cap)

    assert all(asked == min(chunk, cap + 1 - before) for asked, before in reads.requests)
    assert reads.returned == cap + 1


@pytest.mark.parametrize("name", [ADDONS_FILE, MARKER_FILE])
def test_a_fifo_in_place_of_the_record_or_marker_is_refused_without_waiting(
    tmp_path: Path, name: str
) -> None:
    """A FIFO is refused at once, never read: the read doesn't wait for a writer that never comes."""
    environment = make_environment(tmp_path / "env")
    (environment / name).unlink()
    os.mkfifo(environment / name)
    outcome: list[BaseException | object] = []

    def read() -> None:
        try:
            outcome.append(environment_addons(environment))
        except ValueError as error:
            outcome.append(error)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(10)
    if reader.is_alive():  # an open that waits for a writer: give it one, so the thread ends
        os.close(os.open(environment / name, os.O_WRONLY | os.O_NONBLOCK))
        reader.join(10)
        pytest.fail(f"the read of a FIFO {name} waited for a writer")
    (error,) = outcome
    assert isinstance(error, ValueError)
    assert f"{name} isn't a regular file" in str(error)


@pytest.mark.parametrize(("name", "cap"), [(ADDONS_FILE, MAX_RECORD_BYTES), (MARKER_FILE, MAX_MARKER_BYTES)])
def test_a_record_or_marker_over_its_cap_is_refused(tmp_path: Path, name: str, cap: int) -> None:
    """A file one byte over its cap is refused, though it is otherwise valid: JSON with trailing spaces."""
    environment = make_environment(tmp_path / "env")
    valid = (environment / name).read_bytes()
    (environment / name).write_bytes(valid + b" " * (cap + 1 - len(valid)))

    with pytest.raises(ValueError, match=f"{name} is over {cap} bytes"):
        environment_addons(environment)
    (environment / name).write_bytes(valid + b" " * (cap - len(valid)))
    assert environment_addons(environment) == ()


def test_a_provider_under_an_environment_with_no_addon_record_starts_no_provider(tmp_path: Path) -> None:
    """``main(environment)`` exits before it serves, as it does for a FreeCAD with no version."""
    stand_in = make_stand_in(tmp_path / "freecad")
    environment = make_environment(tmp_path / "env")
    (environment / ADDONS_FILE).unlink()
    entry = f"import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main({str(environment)!r})"

    done = subprocess.run(
        [str(stand_in.freecadcmd), "-c", entry],
        input=framing.encode_frame(framing.dumps(INITIALIZE)),
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == EXIT_NO_RUNTIME
    assert done.stdout == b""
    assert b"no runtime report, so the provider doesn't start: the environment's addon record" in done.stderr


def test_no_stub_is_left_in_the_provider() -> None:
    stubs = [
        f"{path.name}: {line.strip()}"
        for path in sorted(SOURCE.rglob("*.py"))
        for line in path.read_text().splitlines()
        if "STUB(" in line
    ]

    assert stubs == []
