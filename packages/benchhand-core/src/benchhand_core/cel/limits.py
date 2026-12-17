# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 002's fixed bounds (002 FR-048, FR-049 and FR-052; research R20; ADR-0024, ADR-0026): the limits the CEL
pipeline reads and runs within. Each was a ``cel.*`` setting once; each is now a constant, and ``benchhand.toml`` holds no ``cel`` table.
Each constant keeps its old default, except two. The rule-list source cap moves from 256 KiB to the shared 4 MiB
text-read cap, ``record.formats.MAX_TEXT_BYTES`` (ADR-0024; ADR-0026, line 63). The expression depth moves from 64
to the CEL parser's own 32 (bhn-ronp). Past a compile's time the host
refuses with ``cel.compile.timeout``. A tool's error stream is cut at its bound and the compile goes on. Past any
other bound the pipeline refuses with ``cel.limit.exceeded``.
The evaluation cost stays deferred under ``cel-evaluation-cost``, so it has no bound here."""

from __future__ import annotations

MAX_ARTIFACT_BYTES = 4_194_304
"""The largest bundle, manifest or descriptor set, in bytes: 4 MiB."""
MAX_JSON_DEPTH = 64
"""The deepest JSON nesting the pipeline reads. The manifest object is level 1."""

MAX_EXPRESSION_DEPTH = 32
"""The deepest expression nesting the pipeline checks: the parser's own limit, as cel-expr-python counts it. Its
parser refuses deeper nesting ("Expression recursion limit exceeded. limit: 32"), and the host reports that refusal
as ``cel.limit.exceeded``, so the bound and the parser can't disagree (bhn-ronp; FR-048 had 64)."""
COMPILE_TIMEOUT_SECONDS = 10
"""The longest one compile may run, in seconds, ``compile.py``'s bound (FR-048)."""
MAX_OUTPUT_BYTES = 1_048_576
"""The most the compile tool may write to its output, in bytes: 1 MiB, ``compile.py``'s bound (FR-048)."""
MAX_ERROR_BYTES = 65_536
"""The most of the compile tool's error stream the host keeps, in bytes: 64 KiB (FR-048). ``compile.py`` keeps none:
it sends the stream to ``/dev/null`` unread, so the compile goes on however much the tool writes, and no finding
can carry it (FR-049)."""
MAX_AUTHORED_TEXT_BYTES = 1024
"""The most authored text a finding may show, in bytes: an explanation's result, or a design-parameter rule's
message. ``rule_lists.authored_text`` cuts an explanation's result at it (FR-049)."""
