# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of bundle, objects, staging, state, storage, version: the sealed project store (spec 004).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "bundle.exists": "something already stands at a bundle's path, so it wasn't published",
    "objects.absent": "a version cites an object whose bytes are absent, so its binaries aren't there",
    "objects.changed": "an object in the store no longer matches its name",
    "objects.collection_deferred": "a seal didn't collect, because a job in staging is running (info)",
    "objects.collection_failed": "garbage collection stopped, or couldn't refresh its index, after the version was published; nothing is lost (warning)",
    "objects.manifest_unreadable": "garbage collection can't read a manifest, so it removed nothing",
    "staging.build_complete": "a staged build is complete, so it takes no more steps",
    "staging.build_exists": "the staging folder of a job already exists",
    "staging.build_gone": "the staging folder of a job is gone, so a result can't be staged",
    "staging.build_incomplete": "a staged build has no valid build.json of its own",
    "staging.build_taken": "a seal took the staged build, so a result can't be staged",
    "staging.manifest_too_large": "a staged build's build.json would pass its byte limit",
    "staging.path_taken": "a path is already an output or a binary of the staged build",
    "staging.result_not_carried": "a result was published, but the seal won't carry it, because the state database is unavailable",
    "state.check_skipped": "a check of the state database didn't run",
    "state.foreign_project": "a state database belongs to another project, so it was left unread",
    "state.kept_table_changed": "a kept table of the state database changed, so it was rebuilt",
    "state.reset": "a state database was moved aside and replaced by a fresh one",
    "state.unavailable": "the state database can't be used, so the work runs without it",
    "storage.budget_exceeded": "a bundle's manifest would pass the byte limit that every reader applies",
    "storage.build_kept": "a seal's cleanup kept a staged build that an interrupted seal left for recovery (info)",
    "storage.busy": "another step holds the project lock",
    "storage.cancelled": "a bundle was cancelled before it was published",
    "storage.cleanup_failed": "a seal's cleanup of staging stopped, but the version is published (warning)",
    "storage.disk_full": "the disk is full, so nothing was written",
    "storage.durability_unconfirmed": "a bundle is published, but its folder couldn't be synced to disk",
    "storage.object_unusable": "an object a bundle names isn't in the object store, so it wasn't linked",
    "storage.path_refused": "a path leaves the project, is a link, or isn't a regular file or folder, so it isn't used",
    "storage.publish_unsupported": "the file system has no no-replace rename, so a bundle wasn't published",
    "storage.setup_changed": "the plan of project setup changed before it was applied, so setup wrote nothing",
    "storage.write_failed": "a file of a seal couldn't be read or written, so the version wasn't published",
    "version.build_changed": "the outputs of a staged build differ from its build.json",
    "version.bytes_absent": "a binary of a version isn't in this clone, so it wasn't assessed",
    "version.carry_lost": "a check that an interrupted seal chose to carry changed or is gone, so it isn't assessed",
    "version.check_conflict": "an interrupted seal's version or carried check doesn't match its intent, so nothing changed",
    "version.file_changed": "a file of a sealed version doesn't match its manifest",
    "version.file_missing": "a file of a sealed version is missing",
    "version.file_unlisted": "a file stands in a bundle and its manifest doesn't list it",
    "version.git_unavailable": "git can't tell the current branch, so a seal is refused",
    "version.hand_back_failed": "the results of a staged build couldn't be handed back, and they stay where they are",
    "version.job_unavailable": "a seal that runs only as a job was called where no job service runs",
    "version.label_collision": "one version label has more than one different seal",
    "version.label_taken": "something already stands at the version's path, so the bundle wasn't published",
    "version.main_line_unset": "no main line is recorded, so a seal in git is refused",
    "version.no_freeze": "the project has no freeze, so there is no baseline to compare with",
    "version.no_staged_build": "no completed staged build is left to seal",
    "version.not_main_line": "the current branch isn't the main line, so a seal is refused",
    "version.not_sealed": "a version isn't sealed in this project",
    "version.part_unknown": "a sealed version has no part of the name asked for",
    "version.read_failed": "a file of the sealed versions couldn't be read, so their parts weren't listed",
    "version.record_changed": "the record changed since the inputs of a build were recorded",
    "version.recovered": "a seal completed the steps an interrupted seal left (info)",
    "version.seal_incomplete": "a seal didn't finish: its version stands with steps left, or its staged build is gone",
    "version.symlink": "a bundle holds a link, which is never followed",
}
