# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of ignores: the managed ignore files of the project.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "ignores.case_collision": "two record paths differ only in case, so the record's own ignore rules can't be judged",
    "ignores.converted": "Git would convert files that a version tracks at checkout",
    "ignores.record_document_ignored": "the record's own ignore rules exclude a record document the reader opens",
    "ignores.restored": "a managed file differed from its managed content and was restored",
    "ignores.shadowed": "Git ignores files that a version would track, despite the managed exceptions",
}
