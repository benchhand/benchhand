# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part model's output in the build job's log, and the SDK's report hook (spec 016, FR-013, FR-066, IR-219; bead
bhn-i7m). Each case builds through the real provider and the real kernel (``task kernel-test -- cadquery|build123d``):
what a model prints, on standard output or error, reaches the job log under its part number as ``$/log`` lines, and
never the protocol stream; ``report(...)`` values reach the part's record."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from _builds import build, model_source

REPORT = "from benchhand_sdk.report import report\n"
SYNC = (
    "import os, time\n"
    "marks = {marks!r}\n"
    "open(marks + '/tmp-{pn}', 'w').write('x')\n"
    "os.replace(marks + '/tmp-{pn}', marks + '/{pn}')\n"
    "deadline = time.monotonic() + 60\n"
    "while len([n for n in os.listdir(marks) if not n.startswith('tmp-')]) < 2:\n"
    "    assert time.monotonic() < deadline, 'the other part never started'\n"
    "    time.sleep(0.02)\n"
)
"""A rendezvous: each part waits until both are running, so their output is written at the same time."""


def _messages(result_logs: list[dict[str, object]], pn: str) -> list[str]:
    """The ``$/log`` messages of the lines the model of ``pn`` printed, ``[PN] `` and all."""
    return [str(each["message"]) for each in result_logs if each["data"] == {"pn": pn, "source": "model"}]


def _lines(result_logs: list[dict[str, object]], pn: str) -> list[str]:
    """The text of the lines the model of ``pn`` printed, as the log carries them."""
    return [each.removeprefix(f"[{pn}] ") for each in _messages(result_logs, pn)]


@pytest.mark.usefixtures("two_slots")
def test_two_parts_printing_in_parallel_workers_each_appear_under_their_own_part_number(
    tmp_path: Path,
) -> None:
    marks = tmp_path / "marks"
    marks.mkdir()
    sources = {
        pn: model_source(
            SYNC.format(marks=str(marks), pn=pn)
            + f"for i in range(200):\n    print('{word} line', i, flush=True)"
        )
        for pn, word in (("TST-0001", "alpha"), ("TST-0002", "beta"))
    }

    _, result, _ = build(tmp_path / "run", sources, workers=2)

    assert [each["status"] for each in result.parts] == ["pass", "pass"]
    assert _lines(result.logs, "TST-0001") == [f"alpha line {i}" for i in range(200)]
    assert _lines(result.logs, "TST-0002") == [f"beta line {i}" for i in range(200)]
    owners = [each["data"]["pn"] for each in result.logs if each["data"].get("source") == "model"]
    assert [
        owner for index, owner in enumerate(owners) if index == 0 or owners[index - 1] != owner
    ] == sorted(set(owners), key=owners.index), (
        "a part's lines are one run, never interleaved with the other part's"
    )
    assert len(set(owners)) == 2


def test_the_output_of_a_part_that_fails_still_reaches_the_log(tmp_path: Path) -> None:
    source = model_source("print('before the failure')\nraise ValueError('boom')")

    _, result, _ = build(tmp_path, {"TST-0001": source})

    assert result.parts[0]["status"] == "fail"
    assert _lines(result.logs, "TST-0001") == ["before the failure"]


def test_a_report_call_appears_in_that_parts_metrics_and_not_in_the_next_parts(tmp_path: Path) -> None:
    reporting = model_source("report(width=3.0, holes=[12.0, 24.0], finish='anodised', ok=True)", REPORT)
    plain = model_source()

    out, result, _ = build(tmp_path, {"TST-0001": reporting, "TST-0002": plain}, workers=1)

    assert [each["status"] for each in result.parts] == ["pass", "pass"]
    first = json.loads((out / "parts/TST-0001/build.json").read_text(encoding="utf-8"))
    second = json.loads((out / "parts/TST-0002/build.json").read_text(encoding="utf-8"))
    assert first["report"] == {"width": 3.0, "holes": [12.0, 24.0], "finish": "anodised", "ok": True}
    assert "report" not in second


def test_a_list_the_model_changes_after_reporting_it_reaches_the_record_as_reported(tmp_path: Path) -> None:
    source = model_source(
        "holes = [12.0, 24.0]\nreport(holes=holes)\nholes.clear()\nholes.append(-1.0)", REPORT
    )

    out, result, _ = build(tmp_path, {"TST-0001": source})

    assert result.parts[0]["status"] == "pass"
    record = json.loads((out / "parts/TST-0001/build.json").read_text(encoding="utf-8"))
    assert record["report"] == {"holes": [12.0, 24.0]}


def test_what_two_parts_on_one_worker_write_through_c_stdio_appears_under_each_part_alone(
    tmp_path: Path,
) -> None:
    """C stdio buffers a write to a pipe whatever its newlines, so only a flush before descriptors 1 and 2 are
    given back keeps a part's native output with the part."""
    sources = {
        pn: model_source(f"import ctypes\nctypes.CDLL(None).printf(b'{word} through C stdio\\n')")
        for pn, word in (("TST-0001", "alpha"), ("TST-0002", "beta"))
    }

    _, result, _ = build(tmp_path, sources, workers=1)

    assert [each["status"] for each in result.parts] == ["pass", "pass"]
    assert _lines(result.logs, "TST-0001") == ["alpha through C stdio"]
    assert _lines(result.logs, "TST-0002") == ["beta through C stdio"]


def test_a_long_multibyte_line_is_sent_as_at_most_4_kib_with_its_prefix_cut_on_a_character(
    tmp_path: Path,
) -> None:
    source = model_source("print('é' * 3000)")

    _, result, _ = build(tmp_path, {"TST-0001": source})

    assert result.parts[0]["status"] == "pass"
    [message] = _messages(result.logs, "TST-0001")
    assert len(message.encode("utf-8")) <= 4096
    assert message == "[TST-0001] " + "é" * ((4096 - len("[TST-0001] ")) // 2)


def test_many_short_lines_are_sent_as_at_most_64_kib_of_messages_with_their_prefixes(tmp_path: Path) -> None:
    source = model_source("for index in range(10000):\n    print(f'{index:09d}')")

    _, result, _ = build(tmp_path, {"TST-0001": source})

    assert result.parts[0]["status"] == "pass"
    messages = _messages(result.logs, "TST-0001")
    assert sum(len(each.encode("utf-8")) for each in messages) <= 64 * 1024
    assert messages == [f"[TST-0001] {index:09d}" for index in range(len(messages))]
    assert len(messages) == 64 * 1024 // len("[TST-0001] 000000000")


def test_a_report_call_the_record_cannot_hold_fails_the_part_at_the_models_line(tmp_path: Path) -> None:
    source = model_source("report(Width=3.0)", REPORT)

    _, result, _ = build(tmp_path, {"TST-0001": source})

    failed = result.parts[0]
    assert failed["status"] == "fail"
    assert (failed["error"]["file"], failed["error"]["line"]) == ("parts/TST-0001/model.py", 8)
    assert "report name 'Width' isn't a lower-case name" in failed["error"]["message"]


def test_nothing_a_model_prints_reaches_the_protocol_stdout(tmp_path: Path) -> None:
    noisy = model_source(
        "import os, subprocess, sys\n"
        "print('to stdout')\n"
        "sys.stdout.write('written to stdout\\n')\n"
        "sys.stderr.write('to stderr\\n')\n"
        "os.write(1, b'raw to descriptor 1\\n')\n"
        "os.write(2, b'raw to descriptor 2\\n')\n"
        "subprocess.run([sys.executable, '-c', \"print('from a child')\"], check=True)\n"
        "sys.__stdout__.write('to the original stdout\\n')"
    )

    _, result, stderr = build(tmp_path, {"TST-0001": noisy})

    assert result.parts[0]["status"] == "pass"
    assert sorted(_lines(result.logs, "TST-0001")) == sorted(
        [
            "to stdout",
            "written to stdout",
            "to stderr",
            "raw to descriptor 1",
            "raw to descriptor 2",
            "from a child",
            "to the original stdout",
        ]
    )
    assert b"to stdout" not in stderr
    assert b"raw to descriptor" not in stderr


def test_a_model_that_prints_10_mib_finishes_and_the_log_keeps_64_kib_with_no_line_over_4_kib(
    tmp_path: Path,
) -> None:
    flood = model_source(
        "line = 'y' * 9999\nfor index in range(1100):\n    print(line)\nprint('the last line')"
    )
    started = time.monotonic()

    _, result, stderr = build(tmp_path, {"TST-0001": flood})

    assert result.parts[0]["status"] == "pass"
    assert time.monotonic() - started < 120
    messages = _messages(result.logs, "TST-0001")
    assert sum(len(each.encode()) for each in messages) <= 64 * 1024
    assert 0 < max(len(each.encode()) for each in messages) <= 4096
    assert messages[0] == "[TST-0001] " + "y" * (4000 - len("[TST-0001] "))
    assert b"yyyy" not in stderr
