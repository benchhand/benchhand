# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The benchhand feature flags: one typed definition per flag, chosen in flags.yaml (flagd format) and read
through OpenFeature by the provider in flag_provider.py. The CLI decides every flag once per run and passes
the decisions on; nothing else evaluates a flag, and benchhand-core never sees one."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from openfeature.provider import FeatureProvider

FLAGS_FILE = Path(__file__).with_name("flags.yaml")
DOMAIN = "benchhand"
"""The OpenFeature domain the CLI binds its provider to."""


@dataclass(frozen=True)
class BooleanFlag:
    key: str
    default: bool
    """Served when flags.yaml is missing, unreadable or lacks the flag, or its variant isn't a boolean."""
    kind: Literal["release"]
    owner: str
    remove_by: date


RECORD_MIGRATION = BooleanFlag(
    key="record-migration", default=False, kind="release", owner="sjors", remove_by=date(2027, 2, 26)
)
"""`benchhand record migrate`, prototype record version 2 to 3. Not offered at the first release (owner,
2026-11-27): prototype record v2 exists only inside the benchhand repositories. The evidence reader's
in-memory upgrade of sealed v2 snapshots uses the migrate rules directly and is not behind this flag."""

# remove_by is provisional (lead, 2026-12-03).
FLOW_MIGRATION = BooleanFlag(
    key="flow-migration", default=False, kind="release", owner="sjors", remove_by=date(2027, 6, 30)
)
"""The `flow.migrate` tool, the opt-in move to the hybrid flow profile (spec 001, FR-075). Off until the hybrid
profile loads outside the tests and the preview's facts are supplied."""

# remove_by is the same as flow-migration's (lead ruling, bhn-1i5p).
JOBS_START = BooleanFlag(
    key="jobs-start", default=False, kind="release", owner="srobroek", remove_by=date(2027, 6, 30)
)
"""The `jobs.start` tool (spec 004, FR-046; spec 014, FR-035). Off until Phase 4 registers the first job kind;
the other three jobs.* tools aren't gated."""

# remove_by is the Phase 4 review gate, provisional as the other Phase 4 dates are (spec 016, research R12).
KERNEL_TOOLS = BooleanFlag(
    key="kernel-tools", default=False, kind="release", owner="spec 016", remove_by=date(2027, 6, 30)
)
"""The eight model.* tools of spec 016: model.build, model.export, the five inspect tools and model.diff. Off until
the end-to-end build of lamp-arm through MCP passes, then removed (spec 016, plan.md, Closing). sdk.describe isn't
gated."""

FLAGS = (RECORD_MIGRATION, FLOW_MIGRATION, JOBS_START, KERNEL_TOOLS)


@dataclass(frozen=True)
class FlagDecisions:
    """Every flag in ``FLAGS``, decided once for a run. ``enabled`` holds the key of each one that is on, for the
    views of spec 011's tool registry, so a flag added to ``FLAGS`` is honoured with no new field. A flag the CLI
    itself branches on also has a typed property, read from ``enabled``."""

    enabled: frozenset[str]
    """The key of every flag in ``FLAGS`` that is on. A key flags.yaml defines but ``FLAGS`` doesn't is never
    decided, so it is never here."""

    @property
    def record_migration(self) -> bool:
        """Whether `benchhand record migrate` is on."""
        return RECORD_MIGRATION.key in self.enabled


def file_provider(path: Path = FLAGS_FILE) -> FeatureProvider:
    """The provider over a flags.yaml; it reads the file on each evaluation."""
    from benchhand.flag_provider import FlagsFileProvider

    return FlagsFileProvider(path)


def decide(provider: FeatureProvider) -> FlagDecisions:
    """Bind ``provider``, decide each flag in ``FLAGS`` once, and release the provider. A provider that fails to
    start, or can't serve a flag, gives that flag its default."""
    from openfeature import api
    from openfeature.exception import OpenFeatureError

    with contextlib.suppress(OpenFeatureError):
        api.set_provider_and_wait(provider, DOMAIN)
    try:
        client = api.get_client(DOMAIN)
        return FlagDecisions(
            enabled=frozenset(flag.key for flag in FLAGS if client.get_boolean_value(flag.key, flag.default))
        )
    finally:
        api.clear_providers()
