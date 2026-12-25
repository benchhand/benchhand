# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 1 acceptance (docs/release/candidates.md): what Phases 0 and 1 built, run from installed
wheels outside this checkout. The release gate runs it as `pytest -m rc1`.

Migrate is deprecated (spec 003 FR-002): no benchhand code path writes under `hw/`. So the installed wheels' dry
run on the reference lamp-arm record succeeds and writes nothing, and `apply` refuses with `migrate.deprecated` and
writes nothing. `validate()` reads a prototype `hw/` record only with `legacy_record`, the record-migration flag
the edge decides (bhn-86zf): with it off a project with only `hw/` is `record.missing`; with it on the record is
read where it lies, read only, and its findings name the files under `hw/`.

Historical, owner decision 2026-12-21 (bead bhn-g4zs0): `benchhand record migrate` and its record-migration flag are
removed from the CLI, so the installed CLI's `feature.disabled` refusal is no longer built and its case is skipped.
rc.1 was signed off with it; its tag tested it. `migrate()` stays importable and runs through the API case below.

Superseded by bhn-86zf. History: `validate()` reads `design/` only. It never reads a prototype `hw/` record.

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _rc_wheels import ROOT, UV, install_wheels, ok, run

LAMP_ARM_HW = ROOT / "reference" / "examples" / "lamp-arm" / "hw"

# One xdist group, so `-n 4 --dist loadgroup` builds the module's venv once, on one worker (`task test-wheel`).
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc1,
    pytest.mark.xdist_group("rc1"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]

# Runs in the fresh venv on a copy of the prototype's lamp-arm record under hw/ (spec 003 FR-002): the dry run
# succeeds and writes nothing, apply refuses with migrate.deprecated and writes nothing, validate() with the flag
# off reads design/ only (a project with only hw/ is a record.missing refusal, never a clean pass), with it on
# reads hw/ where it lies and writes nothing, and an unreadable authored file under design/ is still
# record.unreadable.
MIGRATE_AND_VALIDATE = """
import sys
from pathlib import Path

import benchhand_core
from benchhand_core.record.migrate import MigrationStatus, migrate
from benchhand_core.record.validate import validate


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
project = Path(sys.argv[2])
before = tree(project)
dry = migrate(project)
assert dry.status == MigrationStatus.ready, (dry.findings, dry.remaining)
assert dry.remaining == (), dry.remaining
assert dry.changes, "the dry run lists no change"
assert tree(project) == before
assert not (project / "design").exists() and not (project / ".benchhand").exists()
refused = migrate(project, apply=True)
assert refused.status == MigrationStatus.refused, refused.status
assert [finding.code for finding in refused.refusals] == ["migrate.deprecated"], refused.refusals
assert refused.changes == ()
assert tree(project) == before
assert not (project / "design").exists() and not (project / ".benchhand").exists()
missing = {finding.code for finding in validate(project)}
assert missing == {"record.missing"}, missing
legacy = validate(project, legacy_record=True)
assert legacy and "record.missing" not in {finding.code for finding in legacy}, legacy
assert all(finding.path is None or finding.path.startswith("hw/") for finding in legacy), legacy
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
    assert ok(tmp_path, venv / "bin" / "benchhand", "version").strip() == built.strip()


def test_the_installed_wheels_dry_run_the_reference_record_and_refuse_apply(
    venv: Path, tmp_path: Path
) -> None:
    project = tmp_path / "lamp-arm"
    shutil.copytree(LAMP_ARM_HW, project / "hw")
    assert ok(tmp_path, venv / "bin" / "python", "-c", MIGRATE_AND_VALIDATE, ROOT, project).strip() == "ok"


@pytest.mark.skip(
    reason="historical: record migrate and its flag were removed from the CLI (owner, 2026-12-21, bhn-g4zs0); "
    "rc.1 was signed off with it"
)
def test_the_installed_cli_refuses_migrate_while_its_flag_is_off(venv: Path, tmp_path: Path) -> None:
    project = tmp_path / "lamp-arm"
    shutil.copytree(LAMP_ARM_HW, project / "hw")
    done = run(project, venv / "bin" / "benchhand", "record", "migrate", "hw")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "feature.disabled" in done.stdout + done.stderr
    assert not (project / ".benchhand").exists()
