# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record rules' limits, declared for the limit registry (ADR-0024): spec 006's assembly nesting depth (FR-055;
research R21), a field of the ``assembly`` table in ``benchhand.toml``, spec 007's quote length (FR-040;
research R16), a field of the ``record`` table, and spec 007's job threshold of ``evidence.assess`` (FR-044;
research R16), the two fields of the ``evidence`` table. The record's read bounds are fixed constants in
``record/formats.py`` (ADR-0026), not settings. The one setting of a record file's size is the owner's
``record.yaml_max_bytes`` (decision of 2026-12-14): the most bytes of one record YAML file the host parses. The record
store that read it went in M5.7 slice (f), so no v8 read applies it; the wiring still puts it in force.

Each entry's default and minimum come from its generated field in ``config/benchhand``. Each ceiling is derived
(ADR-0024, decision 7): 16 times the default, or ``DEPTH_CEILING`` for a nesting depth. Each layer overrides the
ones below it within that range (ADR-0026)."""

from __future__ import annotations

from types import MappingProxyType

from benchhand_contracts.models.config.benchhand_schema import (
    AssemblySettings,
    EvidenceSettings,
    RecordSettings,
)
from benchhand_contracts.models.config.limits_schema import LimitUnit

from benchhand_core.config.limits import LimitEntry
from benchhand_core.record.formats import MAX_TEXT_BYTES

ASSEMBLY_OWNER = "006"
RECORD_OWNER = "007"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("assembly.max_depth", ASSEMBLY_OWNER, AssemblySettings, LimitUnit.levels),
    LimitEntry("record.quote_max_chars", RECORD_OWNER, RecordSettings, LimitUnit.chars),
    # The ceiling is the fixed text-read cap: a record file is never read past it, so a larger value would do nothing.
    LimitEntry("record.yaml_max_bytes", RECORD_OWNER, RecordSettings, LimitUnit.bytes, MAX_TEXT_BYTES),
    LimitEntry("evidence.job_threshold_packets", RECORD_OWNER, EvidenceSettings, LimitUnit.entries),
    LimitEntry("evidence.job_threshold_bytes", RECORD_OWNER, EvidenceSettings, LimitUnit.bytes),
)
"""Spec 006's nesting depth of its research R21, then spec 007's quote length, record YAML bound and the two job
thresholds of ``evidence.assess``. The registry loads them; this module registers nothing."""

ENTRIES = MappingProxyType({entry.name: entry for entry in LIMITS})
"""Each entry by its name."""
