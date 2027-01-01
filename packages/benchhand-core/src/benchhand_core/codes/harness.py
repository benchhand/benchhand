# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of the harness area: benchhand install and doctor's host checks."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "harness.config_changed": "the host's configuration changed while install was editing it, so nothing was written",
    "harness.config_linked": "the host's configuration is a link, so install wrote neither it nor what it points to",
    "harness.config_outside_project": "the project's configuration folder for the host (such as .pi, .codex or .kiro) is a link that leaves the project, so install wrote nothing",
    "harness.config_unreadable": "the host's configuration can't be read as one JSON object (one TOML table for Codex) that install keeps exactly, or OpenCode has an opencode.jsonc beside it, or its benchhand entry isn't an object, so install wrote nothing",
    "harness.config_unwritable": "the host's configuration can't be written, or would be past the size cap, so install wrote nothing",
    "harness.executable_missing": "the installed benchhand program was not found, so there is nothing to register",
    "harness.no_config_folder": "the host's configuration file has no folder to lie in, so install wrote nothing",
    "harness.no_project": "a project registration needs an existing folder, and the one given doesn't exist or isn't a folder",
    "harness.profile_edited": "an agent profile differs from what benchhand install wrote there, such as one the user edited, so install wrote nothing until it is moved aside or --force replaces it",
    "harness.profile_replaced": "--force replaced an agent profile that differed from what benchhand install wrote; its old bytes are kept in the agents folder's .benchhand/recovered/",
}
