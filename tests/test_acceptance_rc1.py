# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 1 acceptance (docs/release/candidates.md): what still holds of Phases 0 and 1, run from
installed wheels outside this checkout. The release gate runs it as `pytest -m rc1`.

The migrate cases left with M5.7 slice (d), which deleted `record/migrate/`; the rc.1 tag tested them. The case of
`validate()` on the prototype's lamp-arm record left with M5.7 slice (f2), which deleted `record.validate` with the
old layout (design-v8.7 §1, D15); rc.5's acceptance opens the v8 reference record, lamp-fdm, from installed wheels
(`tests/test_acceptance_rc5.py`).

What stays: the installed CLI reports the wheel's version, and refuses a folder that holds the prototype's layout
with `project.old_layout` and its fix, writing nothing there.

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from _rc_wheels import UV, install_wheels, ok, run

# One xdist group, so `-n 4 --dist loadgroup` builds the module's venv once, on one worker (`task test-wheel`).
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc1,
    pytest.mark.xdist_group("rc1"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]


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


def test_the_installed_cli_refuses_the_prototype_s_layout_and_writes_nothing(
    venv: Path, tmp_path: Path
) -> None:
    """M5.7 slice (f2): a one-shot command on a folder with ``design/`` exits 2 with the opener's
    ``project.old_layout`` and its fix, as ``benchhand mcp``'s open refuses it, and nothing is written there."""
    project = tmp_path / "prototype"
    (project / "design").mkdir(parents=True)
    (project / "design" / "product.yaml").write_text("product: lamp\n", encoding="utf-8")
    before = sorted(str(path.relative_to(project)) for path in project.rglob("*"))

    done = run(tmp_path, venv / "bin" / "benchhand", "config", "list", "--json", "--project", project)

    assert done.returncode == 2, done
    findings = json.loads(done.stdout)["findings"]
    (old,) = [finding for finding in findings if finding["code"] == "project.old_layout"]
    assert (old["path"], "start a new project in another folder" in old["message"]) == ("design", True)
    assert sorted(str(path.relative_to(project)) for path in project.rglob("*")) == before
