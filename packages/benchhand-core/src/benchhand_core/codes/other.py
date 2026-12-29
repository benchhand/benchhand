# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of the families with no module of their own."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "evidence.version_unbuilt": "a version is not built, or its manifest can't be read",
    "freecad.absent": "no supported FreeCAD is found: no override, no managed install and none on PATH",
    "freecad.extract_refused": "a FreeCAD download or an addon archive can't be extracted inside its staging folder within the fixed caps",
    "freecad.install_conflict": "a managed FreeCAD version folder has no valid install record, its executable leads out of its install, or its version lock is a link or not a regular file",
    "freecad.unsupported_version": "the FreeCAD found is a version this release doesn't support",
    "freecad.unusable_override": "FREECADCMD or BENCHHAND_FREECAD_ROOT names no executable FreeCAD that can be probed",
    "freecad.version_deprecated": "the FreeCAD selected is a deprecated version; it still runs",
    "jobs.executable_not_approved": "a job kind's work runs an executable that its registration doesn't list",
    "jobs.journal_unavailable": "the job journal can't be used, so a start with an idempotency key, or of a model.build of a version, is refused",
    "jobs.key_conflict": "an idempotency key already belongs to a job with other inputs",
    "jobs.kind_requires_own_tool": "a job kind starts only through its own tool, not jobs.start",
    "jobs.launch_failed": "a job's process couldn't be launched, so the job is recorded failed",
    "jobs.log_folder_refused": "a folder on the way to .benchhand/logs/jobs below the project is a link or not a folder, or the project isn't the folder the job started in, so no job file is written there and no job starts",
    "jobs.not_finalised": "a job has no kept result yet, because it is queued, running or interrupted",
    "jobs.owned_elsewhere": "a job is owned by another live server process, so it isn't cancelled here",
    "jobs.provider_not_approved": "a job kind's work names a provider that its registration doesn't list",
    "jobs.result_missing": "a job's kept result is gone or unreadable, so it can't be served",
    "jobs.result_too_large": "a job's result is over the result cap, so it is refused or wasn't kept",
    "jobs.shutting_down": "the server's job thread took no more operations at its first end signal, so a job operation queued behind the running one never ran",
    "jobs.start_undetermined": "a job start's commit couldn't be confirmed, and nothing was spawned",
    "jobs.too_many_running": "the service already runs the most jobs it runs at once",
    "jobs.unknown_kind": "no job kind of that name is registered",
    "jobs.unverifiable": "a job's state can't be verified, so its row stays as written",
    "kernel.artifact_unmatched": "a kernel reply's verified artifacts don't match the outputs the request expected, one for one",
    "kernel.build_job_mismatch": "a build's child job doesn't match its kind's stage, its coordinator's running parent build of this server or its provider, so it isn't started",
    "kernel.destination_refused": "a kernel request's output destination is outside its fresh request root or shared by two outputs, or, for a part the kernel provider builds, already holds a file or is a file the part reads, such as its imported STEP, so nothing of the part is written and no file it names is removed",
    "kernel.output_alias": "two outputs of a kernel request or build have names that differ only in case, so a case-insensitive volume would keep one",
    "kernel.record_refused": "a part's build record doesn't name the staged outputs it was given, or breaks its contract or bound",
    "kernel.reply_too_large": "a kernel reply advertises an artifact over 1 GiB or artifacts over 4 GiB together, or a staged copy is over 1 GiB",
    "kernel.tree_refused": "a model's product and scene trees can't be built from its record, so nothing is dispatched",
    "obligation.id_collision": "two evidence policy obligations have the same id",
    "save.files_changing": "a source file changed each time capture read it, so nothing was captured",
    "save.input_outside": "a [build.inputs] path is absolute or leads out of the project folder, so no version can bind it",
    "save.invalid": "a project file is unrepresentable: it isn't valid TOML, holds a value RFC 8785 can't, repeats an id, gives a key that can't name a file, or closes an assembly cycle",
    "save.path_alias": "two captured project paths differ only in case or Unicode normalisation, so a case-insensitive volume would hold one and no version can be saved",
    "save.source_ignored": "a named source file that a git ignore rule hides is captured all the same",
    "solver.reply_too_large": "a solver/mesh or solver/density reply lists one of its hook's roles twice, an artifact with no size or past its role's cap, or artifacts past the hook's caps together, so none of it is copied",
    "trial.identity_unverified": "a trial binds to a seal that can't be read, so the trial doesn't count",
    "trial.seal_integrity": "a trial binds to a seal that fails verification, so the trial doesn't count",
}
