# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Quiet OCCT logs (spec 016, FR-012, SC-006; research R10; bead bhn-bjed).

Each kernel worker silences OCCT's default message printers before the model runs and forwards OCCT messages as
``$/log`` lines. These cases run the real kernel in each kernel's environment (``task kernel-test -- cadquery|build123d``):
a STEP write leaves no banner byte and no ANSI escape on descriptors 1 and 2 or on the provider's standard error, and
a message the model forces through OCCT's messenger arrives as one log line with its level."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from _builds import build, model_source

WRITE = (
    "import sys\n"
    "{install}"
    "from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox\n"
    "from benchhand_kernel import step\n"
    "from pathlib import Path\n"
    "shape = BRepPrimAPI_MakeBox(10, 20, 30).Shape()\n"
    "step.write_step(shape, 'TST-0001', Path(sys.argv[1]))\n"
    "step.read_step(Path(sys.argv[1]))\n"
)
BANNER = b"Statistics on Transfer"
FORCE = (
    "from OCP.Message import Message, Message_Gravity\n"
    "Message.DefaultMessenger_s().Send('forced by the model', Message_Gravity.Message_Warning)\n"
)


def _run(tmp_path: Path, install: bool) -> subprocess.CompletedProcess[bytes]:
    script = WRITE.format(install="from benchhand_kernel import quiet\nquiet.install()\n" if install else "")
    return subprocess.run(  # noqa: S603 - this environment's own interpreter
        [sys.executable, "-c", script, str(tmp_path / "part.step")],
        capture_output=True,
        check=False,
        timeout=120,
    )


def test_without_quiet_a_step_write_prints_the_banner_in_colour(tmp_path: Path) -> None:
    done = _run(tmp_path, install=False)

    assert done.returncode == 0, done.stderr
    assert BANNER in done.stdout + done.stderr
    assert b"\x1b[" in done.stdout + done.stderr


def test_a_step_write_and_read_leave_0_banner_bytes_and_0_ansi_escapes_after_install(tmp_path: Path) -> None:
    done = _run(tmp_path, install=True)

    assert done.returncode == 0, done.stderr
    assert (len(done.stdout), len(done.stderr)) == (0, 0)


def test_a_part_build_leaves_no_banner_byte_or_escape_on_the_providers_stderr_or_in_its_logs(
    tmp_path: Path,
) -> None:
    _, result, stderr = build(tmp_path, {"TST-0001": model_source(), "TST-0002": model_source()}, workers=2)

    assert [each["status"] for each in result.parts] == ["pass", "pass"]
    assert BANNER not in stderr
    assert b"\x1b" not in stderr
    assert not [
        line for line in result.logs if BANNER.decode() in line["message"] or "\x1b" in line["message"]
    ]


def test_a_forced_occt_message_arrives_as_one_log_line_with_its_level(tmp_path: Path) -> None:
    _, result, _ = build(tmp_path, {"TST-0001": model_source(FORCE)})

    forced = [line for line in result.logs if "forced by the model" in line["message"]]
    assert forced == [
        {
            "level": "warning",
            "message": "[TST-0001] forced by the model",
            "data": {"pn": "TST-0001", "source": "occt"},
        }
    ]


def test_occt_messages_keep_their_gravity_as_a_log_level_lowest_first() -> None:
    from benchhand_kernel import quiet
    from OCP.Message import Message, Message_Gravity

    quiet.install()
    quiet.drain()
    messenger = Message.DefaultMessenger_s()
    for gravity, text in [
        (Message_Gravity.Message_Fail, "fail text"),
        (Message_Gravity.Message_Warning, "warning text"),
        (Message_Gravity.Message_Info, "info text"),
        (Message_Gravity.Message_Trace, "trace text"),
    ]:
        messenger.Send(text, gravity)

    assert quiet.drain() == [
        {"level": "debug", "message": "trace text"},
        {"level": "info", "message": "info text"},
        {"level": "warning", "message": "warning text"},
        {"level": "error", "message": "fail text"},
    ]
    assert quiet.drain() == []


def test_the_messages_a_drain_returns_are_bounded_and_the_rest_counted() -> None:
    from benchhand_kernel import quiet
    from OCP.Message import Message, Message_Gravity

    quiet.install()
    quiet.drain()
    for index in range(quiet.MAX_MESSAGES + 7):
        Message.DefaultMessenger_s().Send(f"m{index}", Message_Gravity.Message_Warning)

    rows = quiet.drain()

    assert len(rows) == quiet.MAX_MESSAGES + 1
    assert rows[-1] == {"level": "warning", "message": "7 more OCCT messages were dropped"}


@pytest.mark.parametrize("text", ["x" * 5000])
def test_a_long_occt_message_is_cut_at_the_log_bound(text: str) -> None:
    from benchhand_kernel import quiet
    from OCP.Message import Message, Message_Gravity

    quiet.install()
    quiet.drain()
    Message.DefaultMessenger_s().Send(text, Message_Gravity.Message_Warning)

    assert quiet.drain() == [{"level": "warning", "message": "x" * quiet.MAX_CHARS}]
