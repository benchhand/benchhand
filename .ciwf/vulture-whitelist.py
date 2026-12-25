# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Names the shared vulture check (ci.yml's `hygiene` job, ci-workflows docs/hygiene.md) must count as used.

That check runs vulture at 100% confidence in each package's `src` and doesn't read the root `[tool.vulture]`, so the
parameters a protocol names but its body ignores need listing here. Never imported: vulture only reads the attribute
names.
"""

from typing import Any

_: Any = None
_ = (
    _.evaluation_context,  # the OpenFeature provider methods' parameter (benchhand/flag_provider.py)
    _.parent_schema,  # jsonschema-rs's KeywordValidator protocol (benchhand_contracts/validation.py)
    _.exc_type,  # the arguments of __exit__ (benchhand_core/jobs/service.py)
    _.tb,
    _.traceback,  # the same, as process.py, residency.py and record/store.py name it
    _.exc_val,  # the arguments of __aexit__ as the MCP SDK's WriteStream protocol names them (benchhand/server/stdio.py)
    _.exc_tb,
)
