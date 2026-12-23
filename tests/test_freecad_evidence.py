# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A qualification leg's evidence record (spec 015, FR-049, FR-055; ``tools/ci/freecad_evidence.py``): its key, and
that only a leg whose steps all succeeded and whose tests all ran and passed is a pass."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import freecad_evidence
import pytest
from benchhand_core.freecad.versions import downloads, shipped

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="needs git")
PASSED = '<testsuites><testsuite tests="5" failures="0" errors="0" skipped="0"/></testsuites>'
SKIPPED = '<testsuites><testsuite tests="5" failures="0" errors="0" skipped="5"/></testsuites>'


def repository(root: Path, files: dict[str, bytes]) -> Path:
    assert GIT is not None
    subprocess.run([GIT, "init", "-q", str(root)], check=True)
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    subprocess.run([GIT, "-C", str(root), "add", "."], check=True)
    return root


def run(tmp_path: Path, junit: str | None, *steps: str) -> tuple[int, dict[str, object]]:
    """The tool run on this checkout for this machine's platform, with a JUnit report of ``junit`` (none for None)."""
    platform = freecad_evidence.this_platform()
    assert platform is not None
    report = tmp_path / "junit.xml"
    if junit is not None:
        report.write_text(junit)
    out = tmp_path / "evidence.json"
    argv = ["--version", "1.1.4", "--platform", platform, "--junit", str(report), "--out", str(out)]
    code = freecad_evidence.main([*argv, *(f"--step={step}" for step in steps)])
    return code, json.loads(out.read_text())


def test_the_digest_is_sha256sum_over_the_tracked_files_sorted_by_path(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo", {"b/two.txt": b"2\n", "a/one.txt": b"1\n", "c/other.txt": b"3\n"})
    (root / "a" / "untracked.txt").write_text("not tracked\n")
    lines = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        for name, data in (("a/one.txt", b"1\n"), ("b/two.txt", b"2\n"))
    )
    assert freecad_evidence.digest(root, ("b", "a")) == hashlib.sha256(lines.encode()).hexdigest()


def test_a_renamed_file_with_equal_bytes_changes_the_digest(tmp_path: Path) -> None:
    before = freecad_evidence.digest(repository(tmp_path / "one", {"a/one.txt": b"1\n"}), ("a",))
    after = freecad_evidence.digest(repository(tmp_path / "two", {"a/renamed.txt": b"1\n"}), ("a",))
    assert before != after


def test_paths_that_hold_no_tracked_file_are_refused(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo", {"a/one.txt": b"1\n"})
    with pytest.raises(ValueError, match="no tracked file"):
        freecad_evidence.digest(root, ("missing",))


def test_a_leg_whose_steps_succeeded_and_whose_tests_all_passed_is_a_pass_keyed_by_four_inputs(
    tmp_path: Path,
) -> None:
    code, evidence = run(tmp_path, PASSED, "install=success", "tests=success")

    platform = freecad_evidence.this_platform()
    entry = shipped().find("1.1.4")
    assert entry is not None
    pinned = next(each.sha256 for each in downloads(entry) if each.name.value == platform)
    lock = (ROOT / freecad_evidence.LOCK).read_bytes()
    assert (code, evidence["result"], evidence["reasons"]) == (0, "pass", [])
    assert evidence["key"] == {
        "archiveSha256": pinned,
        "runtimeDigest": freecad_evidence.digest(ROOT, freecad_evidence.RUNTIME_PATHS),
        "lockSha256": hashlib.sha256(lock).hexdigest(),
        "suiteRevision": freecad_evidence.digest(ROOT, freecad_evidence.SUITE_PATHS),
    }
    assert evidence["tests"] == {"total": 5, "failures": 0, "errors": 0, "skipped": 0}


def test_skipped_tests_are_no_evidence(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, SKIPPED, "install=success", "tests=success")
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        "the tests ran 5 with 0 failed, 0 errors and 5 skipped; a pass needs at least one, all passed and none skipped"
    ]


def test_a_failed_install_and_no_junit_report_fail_the_leg(tmp_path: Path) -> None:
    code, evidence = run(tmp_path, None, "install=failure", "tests=skipped")
    assert (code, evidence["result"]) == (1, "fail")
    assert evidence["reasons"] == [
        "the step install gave failure",
        "the step tests gave skipped",
        "the tests wrote no JUnit report",
    ]
    assert evidence["tests"] is None
