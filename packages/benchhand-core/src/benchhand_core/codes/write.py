# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of write: one-path writes, multi-file write plans and their slots under
.benchhand/recovered/, and the restore that runs over a write plan (design-v8.7 §5, One-path writes, Write plans
and Restore)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "op.expired": "the op_id was made longer ago than benchhand keeps a call's stored reply, and none is kept, so the call can only be a retry whose reply is gone, and nothing was changed; a new call takes a new op_id",
    "recovered.goal_skipped": "a goal folder under .benchhand/recovered/ holds something other than the one file benchhand kept there, so recovered list and clear skip it and leave it",
    "recovered.slot_skipped": "a slot under .benchhand/recovered/ holds a folder or something else that isn't a file, which can be the only copy of what was moved there, so recovered clear leaves it",
    "recovered.target_missing": "recovered clear names neither one plan nor --all, or both, so nothing is deleted",
    "recovered.write_pending": "recovered clear targets the slots of a one-path write a kill interrupted, which the next open rolls back from them, so nothing is deleted",
    "restore.aborted": "the restore under the op_id was gone back on by an abort, so the project's files are as they were before it and no version was restored",
    "restore.link_unsupported": "a path the restore would change holds a symbolic link now or in the version, and a restore writes only regular files, so nothing was changed",
    "restore.path_unsupported": "a path the restore would change has a name a write plan can't record, such as one with a control character, so nothing was changed",
    "restore.paths_kept": "the restored version was saved before benchhand captured these paths, or under a benchhand.toml that didn't make them source, so the restore kept their files in the folder; version.restore with remove_newly_managed removes them when the user asks",
    "restore.version_unknown": "no saved version of this project has the name the restore asks for, so nothing was changed",
    "write.checkout_changed": "git's HEAD names another ref or commit than when the plan started, so benchhand replay --resume moves nothing; benchhand replay --abort still runs",
    "write.conflict": "a path a write replaces holds bytes that are neither its start nor its goal, so they stay in place and nothing moves there",
    "write.cross_device": "a path a write replaces is on another file system than .benchhand/, so it can't be moved aside and nothing moves",
    "write.goal_kept": "the file system has no no-replace rename, so a write kept its new file under a second name under .benchhand/recovered/, which benchhand never removes",
    "write.interrupted": "a write plan was interrupted in this worktree; it is finished with benchhand replay --resume or benchhand replay --abort, and nothing else writes until then",
    "write.not_interrupted": "no write plan is interrupted in this worktree, so there is nothing to replay",
    "write.not_restored": "a path a write replaces is empty, and benchhand can't tell that a user didn't empty it or remove its folder, so it puts nothing there; the bytes the path held are kept in a slot under .benchhand/recovered/",
    "write.path_outside": "a folder on the way to a path a write moves, .benchhand/recovered/ included, is a link or not a folder, so the write could leave the project, and nothing moved there",
    "write.plan_too_large": "a write plan's intent, or a one-path write's plan.json, would be larger than benchhand reads back, so it wasn't started, and nothing moved",
    "write.record_invalid": "benchhand's record of a write, a plan.json, an intent, a stored reply or a slot record, can't be read or breaks its shape, so nothing was changed",
    "write.recovered": "an editor wrote through a file it held open while benchhand replaced it, or a folder was put at the path meanwhile, and what benchhand moved aside is kept in a slot under .benchhand/recovered/",
    "write.result_owner_unknown": "the only stored reply of the op_id is one an earlier benchhand kept under a worktree's folder name, which two worktrees can share, so nothing shows which worktree's reply it is; it is kept, nothing was changed or written again, and a retry takes a new op_id; a replay it refuses names the check and the delete that let it finish",
    "write.result_recorded": "the interrupted plan already stored its reply, so it is only finished by benchhand replay in that reply's direction, and a replay in the other changes nothing",
}
