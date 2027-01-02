# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of the release: the gate view, ``requirements_met``, waivers, the stored approval, the zip,
the release tag and the withdrawal (design-v8.7 §§2, 5 Release and Delete, 10, 12; M4.5, M4.6 and M5.3)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "machine.not_needed": "no made part of the version has a process with a machine kind, so machine_resolved has nothing to resolve and the release registry declares it not applicable",
    "output.reuse_unbound": "a part row of the kept build's receipt names a key that the version's source doesn't recompute to, so outputs_present fails and the build's reused outputs aren't credited",
    "release.approval_missing": "a release approval has a blank by or quote, a channel other than chat or app, or no by with neither a configured [user] name nor git's user.name to fill it, so it approves nothing and nothing is written",
    "release.approver_unconfirmed": "a release approval names no by and doesn't echo the approver release.prepare returned, or echoes one that differs from the name now in force, so nothing is written and the user confirms the current name again",
    "release.blocked": "a release check pair fails, or a waivable pair has no waiver, so the release can't be approved",
    "release.exports_unusable": "the project's exports/ folder is a link or can't be written, so no zip is written through it and nothing is tagged",
    "release.findings_open": "a reviewer finding the version's decisions record has no disposition whose decision the user accepted, or has two that differ, so release.approve refuses the release; release.prepare shows it as a warning beside the gate view",
    "release.interrupted": "an approved release has a pending ref and no release tag yet, so its zip isn't composed; the next step is release.compose",
    "release.missing_output": "a planned zip entry isn't in the kept build, its large files or the version's tree with the bytes the approval planned, so the release isn't composed",
    "release.no_project": "a release tool call names no open project, so there is no version to prepare or approve",
    "release.not_approved": "the version has no stored approval (no pending release ref), so there is nothing to compose and exports/ gains no file",
    "release.not_built": "the version has no whole kept build, so there is nothing to release",
    "release.not_pending": "the version has no pending release ref, so there is nothing to withdraw",
    "release.pending_moved": "the version's pending release ref names another approval than the commit the call names, such as one stored since, so nothing is withdrawn and it stays pending",
    "release.record_unreadable": "the version's manifest, save checks, requirements or source, or its build's receipt or checks, can't be read, so no gate view is formed",
    "release.released": "the version's release tag exists, so it isn't approved again",
    "release.reused_results": "the kept build's receipt lists a result it reused from the result cache instead of running it, so outputs_present fails, which no waiver clears, and the version is built again with fresh before it is released",
    "release.sign_failed": "git couldn't sign the release tag, or couldn't say whether a signing key is set, and no release tag is there, so the approval stays pending for a rerun of release.compose",
    "release.stale": "the gate view the user approved isn't the view now, so the approval is refused with the fresh digest",
    "release.unplanned_entry": "a handover zip entry the version needs has no planned role in its build, so it can't ship",
    "release.unsigned": "the release tag isn't signed, because git isn't installed or user.signingkey isn't set",
    "release.version_deleted": "a tombstone holds the version's tag, so it can't be released",
    "release.version_unknown": "the project saved no version of that name, so there is nothing to release",
    "release.view_unserved": "on the MCP surface, the session wasn't served the gate view the approval names whole, every part retrieved and none lossy, so the approval is refused and nothing is written; when the saved result records that a refit dropped findings, retrieving again can't clear it: run release.prepare again",
    "release.zip_conflict": "the zip's name in exports/ holds other bytes than the zip composed now, so it is left as it is and nothing is tagged",
    "release.zip_name_too_long": "the handover zip's name, <project>-<tag>-<sha8>.zip, would pass the 255 bytes a file name holds, so the release can't write it",
    "requirement.no_must": "the project has no must requirement, so requirements_met has nothing to judge and the release registry declares it not applicable",
    "requirement.not_evaluated": "a requirement has no requirements_met result, because the evaluator judges only must requirements, so serve shows it unknown and gives no credit",
    "requirement.not_measured": "a must requirement names no quantity, or one no check establishes, so nothing measures it; its author's met is only an assertion",
    "requirement.not_met": "a must requirement's verified_by pair fails, or measured a value outside its limit, so the requirement is measured and not met",
    "requirement.pair_unknown": "a must requirement's verified_by pair is unknown, warn or has no result, or passed without measuring the quantity, so the requirement is unknown",
    "requirement.unverified": "a must requirement has no verified_by pair, so nothing measures it",
    "waiver.duplicate": "two waivers of a release approval name one (check, subject)",
    "waiver.not_needed": "a waiver names a (check, subject) that the gate view doesn't list as waivable",
    "waiver.on_fail": "a waiver names a (check, subject) whose result fails; a fail is never waived",
}
