# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of project, git: opening and creating a v8 project folder (design-v8.7 §§1, 3, 5 Open)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "git.enclosing_repo": "the git repository that holds the project folder has its root above it, and this worktree hasn't adopted it yet; project.open with adopt_repository confirms it",
    "git.sparse_checkout": "sparse checkout keeps some of the project folder's tracked paths out of the worktree, so nothing is opened",
    "git.unsupported_repo": "the git repository that holds the project folder is bare, or one libgit2 can't open, such as one with reftable refs, so nothing is opened",
    "project.changed": "benchhand.toml's project id isn't the one the project was opened with, changed while an open waited for its lock or since a handle opened it, so nothing more was written",
    "project.folder_missing": "the project folder doesn't exist or isn't a folder",
    "project.identity_conflict": "project.open with init was called on a folder whose history holds versions, tags or location refs of another project id, so a new id would orphan them and nothing is written; keep the recorded id in benchhand.toml, or confirm the new identity with allow_new_identity",
    "project.init_unconfirmed": "project.open with init would create a project in a server's session without the init_confirmation that only a refusal gives, which is the user's yes; the refusal's next action carries the token and needs the user",
    "project.location_ambiguous": "benchhand.toml is missing or names no project id, and more than one of this worktree's location refs names the folder, so which project to recover is unknown, and nothing is written",
    "project.location_invalid": "this worktree's location ref of the project names no location record, or the folder's path can't be recorded as one",
    "project.moved": "this worktree's project lives in another folder, so the one opened is a copy, and nothing is written",
    "project.not_a_copy": "project.open with new_id was called on the folder this worktree records the project in, which is the project and not a copy of it, so it isn't given a new id and nothing is written",
    "project.not_bound": "project.open was called with no folder in a session with no bound project, so nothing opens; the user names the folder",
    "project.not_found": "the folder holds no project: it has no benchhand.toml, or one with no [project] id; project.open with init creates one",
    "project.not_opened": "the folder's project isn't opened in this worktree yet",
    "project.old_layout": "the folder holds the prototype's layout, design/ or .benchhand/sealed/, which benchhand no longer opens, so nothing is written",
    "project.pending_recovery": "benchhand.toml is missing while this worktree's location ref names the folder: init is refused, and an open goes on only once a recovered write put the file back",
    "project.pending_work": "an interrupted restore or named save of this worktree, or a decision write a kill left in the folder, still names the folder the project was recorded in, or this worktree records the project nowhere, so the project isn't relocated or given a new id, and no ref changed; finish it under the project's own id first",
    "project.session_bound": "the session keeps its project, so another folder isn't opened in it",
    "project.stage_behind": "the project's flow stage comes before the stage whose work a call does, such as a release or a critique's findings, so the flow record is behind the work; the call runs all the same, and flow.advance moves the stage with no restart",
    "project.stage_edited": "benchhand.toml's [flow] stage isn't the stage the last flow move set, so it was edited by hand and the conditions of the stages between were never evaluated",
    "project.stage_unrecorded": "a flow move set the stage and couldn't record it in .benchhand/flow-stage.json, so a later edit by hand can't be told from it",
    "project.stale_open": "the folder an open project was opened in now holds another worktree or project, or moved in its worktree, such as after git worktree move and a new worktree at the old path, so a draft or a save wrote nothing; open the project again",
    "project.worktree_id_invalid": "the worktree's id file holds no worktree id",
}
