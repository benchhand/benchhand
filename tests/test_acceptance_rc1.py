# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 1 acceptance (docs/release/candidates.md): what still holds of Phases 0 and 1, run from
installed wheels outside this checkout. The release gate runs it as `pytest -m rc1`.

The migrate cases left with M5.7 slice (d), which deleted `record/migrate/`; the rc.1 tag tested them.

What stays: the installed CLI reports the wheel's version, and `validate()` on a copy of the prototype's lamp-arm
record under `hw/` reads it only with `legacy_record`, the record-migration flag the edge decides (bhn-86zf). With
the flag off a project with only `hw/` is `record.missing`; with it on the record is read where it lies, read only,
and its findings name the files under `hw/`.

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _rc_wheels import ROOT, UV, install_wheels, ok

LAMP_ARM_HW = ROOT / "reference" / "examples" / "lamp-arm" / "hw"

# One xdist group, so `-n 4 --dist loadgroup` builds the module's venv once, on one worker (`task test-wheel`).
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc1,
    pytest.mark.xdist_group("rc1"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]

# Runs in the fresh venv on a copy of the prototype's lamp-arm record under hw/: validate() with the flag off reads
# design/ only (a project with only hw/ is a record.missing refusal, never a clean pass), with it on reads hw/
# where it lies and writes nothing, and an unreadable authored file under design/ is still record.unreadable.
VALIDATE = """
import sys
from pathlib import Path

import benchhand_core
from benchhand_core.record.validate import validate


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
project = Path(sys.argv[2])
before = tree(project)
missing = {finding.code for finding in validate(project)}
assert missing == {"record.missing"}, missing
legacy = validate(project, legacy_record=True)
assert legacy and "record.missing" not in {finding.code for finding in legacy}, legacy
assert all(finding.path is None or finding.path.startswith("hw/") for finding in legacy), legacy
assert any(finding.path is not None and finding.path.startswith("hw/") for finding in legacy), legacy
assert tree(project) == before
assert not (project / "design").exists() and not (project / ".benchhand").exists()
(project / "design").mkdir()
(project / "design" / "product.yaml").write_text("product: [unclosed\\n", encoding="utf-8")
codes = {finding.code for finding in validate(project)}
assert "record.unreadable" in codes, codes
print("ok")
"""


@pytest.fixture(scope="module")
def venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh venv holding every workspace wheel: the release's, or ones built from this checkout."""
    return install_wheels(tmp_path_factory.mktemp("rc1"))


def test_the_installed_cli_reports_the_wheel_version(venv: Path, tmp_path: Path) -> None:
    built = ok(
        tmp_path,
        venv / "bin" / "python",
        "-c",
        "import importlib.metadata as m; print(m.version('benchhand'))",
    )
    assert built.strip(), "the wheel reports no version"
    assert ok(tmp_path, venv / "bin" / "benchhand", "version").strip() == built.strip()


def test_the_installed_wheels_validate_the_reference_record_as_shipped(venv: Path, tmp_path: Path) -> None:
    project = tmp_path / "lamp-arm"
    shutil.copytree(LAMP_ARM_HW, project / "hw")
    assert ok(tmp_path, venv / "bin" / "python", "-c", VALIDATE, ROOT, project).strip() == "ok"
