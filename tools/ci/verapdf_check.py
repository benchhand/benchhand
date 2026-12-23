# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Run a PDF through veraPDF for one profile and say which rules failed (the release gate's golden part sheets,
bead bhn-hdcaj.31).

``failures`` reads veraPDF's JSON report and fails closed: it returns no failure only for a report that names this
file, comes from the pinned veraPDF, ran this profile to a normal end, checked at least one rule and found none
failed. A missing, unreadable, unexpected or partial report is a failure with its reason, never a pass. A failed rule
is named by its specification, clause and test number (``ISO 19005-3:2012 6.6.4-1``).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from install_verapdf import Layout

RUN_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class Profile:
    name: str
    flavour: str
    profile_name: str
    """The ``profileName`` veraPDF reports for it."""


PDF_A_3A = Profile("PDF/A-3a", "3a", "PDF/A-3a validation profile")
PDF_UA_1 = Profile("PDF/UA-1", "ua1", "PDF/UA-1 validation profile")
PROFILES = (PDF_A_3A, PDF_UA_1)


def validate(layout: Layout, pdf: Path, profile: Profile, version: str) -> list[str]:
    """The reasons ``pdf`` doesn't pass ``profile`` under veraPDF ``version``; an empty list is a pass."""
    try:
        done = subprocess.run(
            [str(layout.launcher), "--flavour", profile.flavour, "--format", "json", str(pdf)],
            env=layout.environment(),
            capture_output=True,
            text=True,
            timeout=RUN_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"{pdf.name}: {profile.name}: veraPDF did not run: {exc}"]
    found = failures(done.stdout, pdf, profile, version)
    if not found and done.returncode != 0:
        found.append(
            f"{pdf.name}: {profile.name}: veraPDF exited {done.returncode} with no failed rule in its report"
        )
    return found


def failures(report_text: str, pdf: Path, profile: Profile, version: str) -> list[str]:
    """The reasons veraPDF's JSON report doesn't show ``pdf`` passing ``profile``; none means it passed."""
    prefix = f"{pdf.name}: {profile.name}"
    try:
        report = json.loads(report_text)["report"]
    except (ValueError, KeyError, TypeError):
        return [f"{prefix}: veraPDF wrote no readable report"]
    problems = _report_problems(report, pdf, version)
    if problems:
        return [f"{prefix}: {problem}" for problem in problems]
    result = report["jobs"][0]["validationResult"]
    if len(result) != 1 or result[0].get("profileName") != profile.profile_name:
        return [f"{prefix}: the report is not for the profile {profile.profile_name!r}"]
    return [f"{prefix}: {problem}" for problem in _result_problems(result[0])]


def _report_problems(report: Any, pdf: Path, version: str) -> list[str]:
    try:
        apps = [d["version"] for d in report["buildInformation"]["releaseDetails"] if d["id"] == "apps"]
        jobs = report["jobs"]
        summary = report["batchSummary"]
        problems = [] if apps == [version] else [f"veraPDF is {apps}, not the pinned {version}"]
        if len(jobs) != 1 or jobs[0]["itemDetails"]["name"] != str(pdf) or "validationResult" not in jobs[0]:
            problems.append("the report doesn't hold exactly one result for this file")
        for counter in ("failedParsingJobs", "veraExceptions", "outOfMemory"):
            if summary[counter] != 0:
                problems.append(f"veraPDF reports {counter} = {summary[counter]}")
    except (KeyError, TypeError, IndexError):
        return ["the report lacks a field this check reads"]
    return problems


def _result_problems(result: dict[str, Any]) -> list[str]:
    try:
        details = result["details"]
        rules = [_rule_id(rule) + f" failed: {rule['description']}" for rule in details["ruleSummaries"]]
        if rules:
            return rules
        problems = [] if result["jobEndStatus"] == "normal" else [f"the job ended {result['jobEndStatus']!r}"]
        if result["compliant"] is not True or details["failedRules"] != 0 or details["failedChecks"] != 0:
            problems.append("the file is not reported compliant, and no failed rule is named")
        if not isinstance(details["passedRules"], int) or details["passedRules"] <= 0:
            problems.append("no rule was checked")
    except (KeyError, TypeError):
        return ["the result lacks a field this check reads"]
    return problems


def _rule_id(rule: dict[str, Any]) -> str:
    return f"rule {rule['specification']} {rule['clause']}-{rule['testNumber']}"
