# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 2 acceptance (docs/release/candidates.md): what the record core on main holds, run from
installed wheels outside this checkout. The release gate runs it as `pytest -m rc2`.

The project is a copy of the reference lamp-arm record converted to `design/` (the record_support.convert of the
core's own tests, which runs the installed wheels' `migrate`). On it the installed wheels validate with no finding
and assess evidence, commit a record write through the record transaction and roll one back, and take the
project lock and create the state database on first use.

Left out because main does not give the wheels a public way to do it: building and sealing a version (the seal
service is open), so `assess()` gets a build that has no sealed record, and any command-line record operation
beyond `benchhand version` (the record commands are behind flags).

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _rc_wheels import ROOT, UV, install_wheels, ok

CORE_TESTS = ROOT / "packages" / "benchhand-core" / "tests"
# record_support imports storage_run, a checkout tool the wheels don't hold: the script puts its folder on sys.path.
STORAGE_RUN = ROOT / "tools" / "storage_run"
LAMP_ARM_HW = ROOT / "reference" / "examples" / "lamp-arm" / "hw"

# One xdist group, so `-n 4 --dist loadgroup` builds the module's venv once, on one worker (`task test-wheel`).
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc2,
    pytest.mark.xdist_group("rc2"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]

# Converts the prototype's lamp-arm hw/ to design/ with the installed wheels' migrate (sealed history stays out).
CONVERT = """
import sys
from pathlib import Path

import benchhand_core

sys.path[:0] = [sys.argv[1], sys.argv[5]]
from record_support import convert

assert not benchhand_core.__file__.startswith(sys.argv[4]), benchhand_core.__file__
convert(Path(sys.argv[2]), Path(sys.argv[3]))
"""

# validate() finds nothing on the clean record, assess() returns an assessment of it, and validate() still
# reports a broken document, so the empty list above is not the validator doing nothing.
VALIDATE_AND_ASSESS = """
import sys
from datetime import date
from pathlib import Path

import benchhand_core
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import BuiltVersion, NotComputed
from benchhand_core.record.store import load_record
from benchhand_core.record.validate import validate

assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
project = Path(sys.argv[2])
assert validate(project) == []
built = BuiltVersion("v1", "0" * 64, NotComputed("no sealed build"))
assessment = assess(load_record(project), built, date(2026, 1, 1))
assert assessment.version == "v1"
assert assessment.build_staleness.value == "not_computed", assessment.build_staleness
# The product-level export is owed, and no producer decides it, so its verdict is open and never a pass.
by_id = {status["obligation"]["id"]: status for status in assessment.model_dump(mode="json", by_alias=True)["statuses"]}
assert by_id["cad.product_exports@product"]["result"] == "unknown", by_id.get("cad.product_exports@product")
(project / "design" / "product.yaml").write_text("product: [unclosed\\n", encoding="utf-8")
codes = {finding.code for finding in validate(project)}
assert "record.unreadable" in codes, codes
print("ok")
"""

# A transaction commits a changed document and a re-read shows it: validate() now reports the changed
# tolerance against the machining policy, which it did not before. A body that raises afterwards writes nothing,
# and that very exception reaches the caller, so a failure of the transaction itself can't pass for it.
WRITE_AND_REREAD = """
import sys
from pathlib import Path

from benchhand_core.record.store import RecordTransaction, load_record
from benchhand_core.record.validate import validate

project = Path(sys.argv[1])
assert validate(project) == []
path = project / "design" / "product.yaml"
before = path.read_text(encoding="utf-8")
after = before.replace('general_tolerance: "ISO 2768-m"', 'general_tolerance: "ISO 2768-f"')
assert after != before
assert "2768-m" in str(load_record(project).product.general_tolerance)
with RecordTransaction(project) as transaction:
    transaction.write("design/product.yaml", after)
assert path.read_text(encoding="utf-8") == after
assert "2768-f" in str(load_record(project).product.general_tolerance)
assert [finding.code for finding in validate(project)] == ["drawing.general_tolerance"]


class Stop(Exception):
    pass


stop = Stop("stop after staging")
try:
    with RecordTransaction(project) as transaction:
        transaction.write("design/product.yaml", before)
        raise stop
except Stop as caught:
    assert caught is stop, caught
else:
    raise AssertionError("the transaction swallowed the exception")
assert path.read_text(encoding="utf-8") == after
assert "2768-f" in str(load_record(project).product.general_tolerance)
print("ok")
"""

# While ProjectLock.hold is active a second file descriptor on .benchhand/lock can't take the lock, and it can
# once the hold ends. The state database is created on first use with the three storage tables (read from
# sqlite_schema, not from the registry), and a row written to one is still there after the database is reopened.
LOCK_AND_STATE = """
import fcntl
import os
import sqlite3
import sys
from pathlib import Path

from benchhand_core.storage import ProjectLayout
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock
from benchhand_core.storage.state import StateDatabase, storage_registry

project = Path(sys.argv[1])
assert not (project / ".benchhand").exists()
with ProjectLock.hold(project):
    lock_file = project / LOCK_PATH
    assert lock_file.is_file()
    other = os.open(lock_file, os.O_RDWR)
    try:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        raise AssertionError("a second descriptor took the lock while ProjectLock.hold was active")
    finally:
        os.close(other)
other = os.open(lock_file, os.O_RDWR)
try:
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
finally:
    os.close(other)

database = project / ".benchhand" / "state.sqlite"
assert not database.exists()
registry = storage_registry()
tables = {"objects_index", "object_uses", "staged_results"}
row = ("a" * 64, 7, "text/plain", 1.5)
for opening_number in range(2):
    opening = registry.open(ProjectLayout(project))
    assert opening.findings == (), opening.findings
    assert isinstance(opening.state, StateDatabase), opening.state
    assert opening.state.path == database
    opening.state.close()
    assert database.is_file()
    with sqlite3.connect(database) as check:
        names = {name for (name,) in check.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        assert tables <= names, names
        if opening_number == 0:
            check.execute("INSERT INTO objects_index VALUES (?, ?, ?, ?)", row)
        else:
            assert check.execute("SELECT * FROM objects_index").fetchall() == [row]
    check.close()
print("ok")
"""


@pytest.fixture(scope="module")
def venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh venv holding every workspace wheel: the release's, or ones built from this checkout."""
    return install_wheels(tmp_path_factory.mktemp("rc2"))


@pytest.fixture(scope="module")
def converted(venv: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The lamp-arm record as design/ of a project root, converted once by the installed wheels."""
    root = tmp_path_factory.mktemp("rc2-record")
    ok(root, venv / "bin" / "python", "-c", CONVERT, CORE_TESTS, LAMP_ARM_HW, root, ROOT, STORAGE_RUN)
    assert (root / "design" / "product.yaml").is_file()
    return root


@pytest.fixture
def project(converted: Path, tmp_path: Path) -> Path:
    """A copy of the converted record that a test may change."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(converted / "design", root / "design")
    return root


def test_the_installed_wheels_validate_the_record_and_assess_its_evidence(venv: Path, project: Path) -> None:
    assert ok(project, venv / "bin" / "python", "-c", VALIDATE_AND_ASSESS, ROOT, project).strip() == "ok"


def test_the_installed_wheels_commit_a_record_write_and_roll_one_back(venv: Path, project: Path) -> None:
    assert ok(project, venv / "bin" / "python", "-c", WRITE_AND_REREAD, project).strip() == "ok"


def test_the_installed_wheels_take_the_project_lock_and_create_the_state_database(
    venv: Path, project: Path
) -> None:
    assert ok(project, venv / "bin" / "python", "-c", LOCK_AND_STATE, project).strip() == "ok"
