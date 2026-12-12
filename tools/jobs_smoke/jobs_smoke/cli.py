# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m jobs_smoke <project copy>``: run the jobs smoke on a copy of a project and print what it found."""

from __future__ import annotations

import argparse
from pathlib import Path

from .run import Report, run


def render(report: Report) -> str:
    start = report.start_report
    lines = [
        f"record copy: {report.files} files outside .benchhand/",
        f"tree sha256 before: {report.digest_before}",
        f"tree sha256 after:  {report.digest_after}",
        f"the job service process: ended with return code {report.owner_returncode} (SIGKILL is -9)",
        f"start report: journal available {start.journal_available}; interrupted {list(start.interrupted)}; "
        f"unverifiable {list(start.unverifiable)}; pruned {list(start.pruned)}; "
        f"unjudged staging {len(start.unjudged_staging)}; legacy run folder {start.legacy_run_folder is not None}; "
        f"findings {[finding.code for finding in start.findings]}",
        *report.answers,
    ]
    lines += [f"PROBLEM: {problem}" for problem in report.problems]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jobs_smoke", description=__doc__)
    parser.add_argument("project", type=Path, help="a copy of a project folder")
    report = run(parser.parse_args(argv).project)
    print(render(report))
    return 0 if not report.problems else 1
