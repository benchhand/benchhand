# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand freecad probe --json`` through the mount, under the real FreeCAD behind a wrapper ``freecadcmd`` (PR
#1816 review r1, P1): a selection the list supports, with every module imported and a round trip that passed, still
never passes when the job's FreeCAD then exits nonzero, or when the job reports another version than the one the host
selected. Both are what an ordinary reinstall or a teardown crash looks like.

The wrapper hands every call to the real ``freecadcmd`` (the version read, the environment build, the provider), and
changes only the probe's job: it exits 3 after the real job wrote its result, or it rewrites the result's version
before the runner sees the result. It needs the ``freecadcmd`` of the FreeCAD the list supports, and uv."""

from __future__ import annotations

import dataclasses
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand.cli.edge import Host
from freecad_real import real_freecadcmd, wanted_version

VERSION = wanted_version()
_FOUND = real_freecadcmd(VERSION)
FREECADCMD = _FOUND.resolve() if _FOUND else None
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.skipif(FREECADCMD is None, reason=f"needs the freecadcmd of FreeCAD {VERSION}"),
    pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv"),
]

WRAPPER = """#!{python}
import json, os, subprocess, sys
REAL, MODE = {real!r}, {mode!r}
if MODE == "unlisted" and sys.argv[1:] == ["--version"]:
    print("FreeCAD 1.0.9, Libs: 1.0.9R00000")
    sys.exit(0)
if len(sys.argv) < 2 or not sys.argv[1].endswith("probe_job.py"):
    os.execv(REAL, [REAL, *sys.argv[1:]])
spec_path = os.environ["BENCHHAND_FREECAD_JOB_SPEC"]
spec = json.load(open(spec_path))
target = spec["result_path"]
if MODE == "crash":
    code = subprocess.call([REAL, *sys.argv[1:]])
    sys.exit(3 if code == 0 else code)
inner = dict(spec, result_path=os.path.join(os.path.dirname(target), "inner-result.json"))
inner_spec = os.path.join(os.path.dirname(spec_path), "inner-spec.json")
json.dump(inner, open(inner_spec, "w"))
code = subprocess.call([REAL, *sys.argv[1:]], env=dict(os.environ, BENCHHAND_FREECAD_JOB_SPEC=inner_spec))
result = json.load(open(inner["result_path"]))
result["result"]["output"]["version"] = "1.1.3"
json.dump(result, open(target + ".tmp", "w"))
os.replace(target + ".tmp", target)
sys.exit(code)
"""


@pytest.fixture(scope="module")
def cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One cache for both cases, so the FreeCAD environment is built once."""
    return tmp_path_factory.mktemp("freecad-cache")


def wrapper(folder: Path, mode: str) -> Path:
    path = folder / "bin" / "freecadcmd"
    path.parent.mkdir(parents=True)
    path.write_text(WRAPPER.format(python=sys.executable, real=str(FREECADCMD), mode=mode), encoding="utf-8")
    path.chmod(0o755)
    return path


def mounted_probe(  # noqa: PLR0913 - the folders, the wrapper's mode, the fixtures and the CLI's own words
    tmp_path: Path,
    cache: Path,
    mode: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *words: str,
) -> tuple[int, dict[str, Any]]:
    """The exit code and the envelope of ``benchhand freecad probe --json`` with ``words`` under the wrapper in
    ``mode``."""
    project = tmp_path / "project"
    project.mkdir(parents=True)
    (project / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n[providers]\nselect = ["freecad"]\n')
    monkeypatch.chdir(project)
    real = Host.current  # the user's own benchhand settings stay out of it
    monkeypatch.setattr(
        Host, "current", lambda: dataclasses.replace(real(), user_config_dir=tmp_path / "user")
    )
    monkeypatch.delenv("BENCHHAND_STATE_DIR", raising=False)
    monkeypatch.setenv("FREECADCMD", str(wrapper(tmp_path, mode)))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(cache))
    code = 0
    try:
        main(["freecad", "probe", "--json", *words])
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    return code, json.loads(capsys.readouterr().out)


def report(envelope: dict[str, Any]) -> dict[str, Any]:
    payload = envelope["payload"]
    assert isinstance(payload, dict)
    return payload.get("output", payload)


def test_a_freecad_that_exits_nonzero_after_a_complete_result_never_passes(
    tmp_path: Path, cache: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, envelope = mounted_probe(tmp_path, cache, "crash", capsys, monkeypatch)
    found = report(envelope)
    facts = {fact["name"]: fact["value"] for fact in found["facts"]}

    assert code != 0
    assert found["verdict"] == "unsupported"
    assert found["version"] == VERSION and all(found["modules"].values()) and found["round_trip"] is True
    assert facts["exit"] == "freecadcmd exited with 3 after its result"


def test_a_job_that_reports_another_version_than_the_selected_one_never_passes(
    tmp_path: Path, cache: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, envelope = mounted_probe(tmp_path, cache, "other-version", capsys, monkeypatch)
    found = report(envelope)
    facts = {fact["name"]: fact["value"] for fact in found["facts"]}

    assert code != 0
    assert (found["verdict"], found["version_status"], found["version"]) == ("unknown", "supported", "1.1.3")
    assert facts["selected_version"] == VERSION
    assert "exit" not in facts


def test_allow_unsupported_through_the_mount_runs_an_unlisted_freecad_and_answers_unknown(
    tmp_path: Path, cache: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-009, FR-057 (PR #1816 review r1, P2): without the flag the host selects no FreeCAD the list doesn't hold,
    so nothing is probed, and with ``--allow-unsupported`` on the mounted command the probe runs under it and answers
    ``unknown`` for the unlisted version: never a pass."""
    refused_code, refused = mounted_probe(tmp_path / "refused", cache, "unlisted", capsys, monkeypatch)
    code, envelope = mounted_probe(
        tmp_path / "allowed", cache, "unlisted", capsys, monkeypatch, "--allow-unsupported"
    )
    found = report(envelope)

    assert refused_code != 0
    assert "provider.external_missing" in [each["code"] for each in refused["findings"]]
    assert "verdict" not in ((refused.get("payload") or {}).get("output") or {})  # nothing was probed
    assert code != 0
    assert (found["verdict"], found["version_status"]) == ("unknown", "unlisted")
