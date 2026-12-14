# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The byte limit of each sink that carries text a provider supplied (FR-073; ADR-0026, cut 9).

Text a provider wrote is cut at the limit of the sink it goes to, before it gets there, and is otherwise shown as
it was written: nothing is scanned, masked or replaced. The sinks and their limits:

| sink                                                        | limit                                      |
| ----------------------------------------------------------- | ------------------------------------------ |
| the stderr tail of a failure (a finding's message, the host log) | `providers.stderr_tail_bytes`, 4 KiB by default, enforced by `StderrRing.tail()` |
| `$/log` text (the host log and the MCP log notification)    | `LOG_BYTES`                                |
| `$/progress` `message` (the caller's callback)              | `PROGRESS_MESSAGE_BYTES`                   |
| a provider's error `message` (a `ProviderFailure`, a finding) | `ERROR_MESSAGE_BYTES`                      |

The schema bounds `$/log` text at 4000 characters and `$/progress` messages at 500, which is more bytes than
these limits when the text isn't ASCII. Build output and the build progress line are capped where the builder
reports them (T020), and the CLI's output where the terminal gets it (T031).
"""

from __future__ import annotations

LOG_BYTES = 4096
PROGRESS_MESSAGE_BYTES = 512
ERROR_MESSAGE_BYTES = 4096


def cap(text: str, limit: int) -> str:
    """`text` cut to at most `limit` UTF-8 bytes, on a character boundary."""
    raw = text.encode("utf-8", "surrogatepass")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", "ignore")


def byte_count(text: str) -> int:
    """The size of `text` in UTF-8 bytes."""
    return len(text.encode("utf-8", "surrogatepass"))
