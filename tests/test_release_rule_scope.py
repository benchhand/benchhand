# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release rules of rules/ scan every workflow file GitHub runs, `.yml` and `.yaml` alike.

`ast-grep test` (rule-tests/) checks what a rule matches in a snippet; which files a rule scans is its `files:`
scope, which only a scan of real files shows. Each case writes a workflow that breaks one rule into a copy of the
project's sgconfig.yml and rules/, scans it with ast-grep and reads the findings.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
needs_ast_grep = pytest.mark.skipif(
    shutil.which("ast-grep") is None, reason="needs ast-grep, which `task lint-ast` runs"
)

BREAKS = {
    "release-no-release-write": 'jobs:\n  j:\n    steps:\n      - run: gh release create "${TAG}"\n',
    "release-only-release-yml-uploads-to-pypi": "jobs:\n  j:\n    steps:\n      - run: twine upload dist/*\n",
    "release-only-release-yml-publishes": "jobs:\n  j:\n    steps:\n      - uses: some/action@v1\n        with: {draft: false}\n",
}


def findings(project: Path) -> set[tuple[str, str]]:
    done = subprocess.run(
        ["ast-grep", "scan", "--no-ignore", "hidden", "--json=compact"],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode in {0, 1}, done.stderr
    return {(found["ruleId"], found["file"]) for found in json.loads(done.stdout)}


@needs_ast_grep
@pytest.mark.parametrize("name", ["other.yml", "other.yaml", "release.yaml"])
def test_every_release_rule_flags_a_workflow_of_either_extension(name: str, tmp_path: Path) -> None:
    shutil.copy(ROOT / "sgconfig.yml", tmp_path / "sgconfig.yml")
    shutil.copytree(ROOT / "rules", tmp_path / "rules")
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    for rule, text in BREAKS.items():
        (workflows / name).write_text(text, encoding="utf-8")
        assert (rule, f".github/workflows/{name}") in findings(tmp_path), rule


@needs_ast_grep
def test_release_yml_alone_may_publish_and_upload_to_pypi(tmp_path: Path) -> None:
    shutil.copy(ROOT / "sgconfig.yml", tmp_path / "sgconfig.yml")
    shutil.copytree(ROOT / "rules", tmp_path / "rules")
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    for rule in ("release-only-release-yml-uploads-to-pypi", "release-only-release-yml-publishes"):
        (workflows / "release.yml").write_text(BREAKS[rule], encoding="utf-8")
        assert findings(tmp_path) == set(), rule
