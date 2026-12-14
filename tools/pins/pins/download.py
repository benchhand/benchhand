# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Download a pinned file and hash it, streaming, with a bound on the wait and on the size."""

from __future__ import annotations

import hashlib
import time
import urllib.request

from .entries import PinsError

TIMEOUT_SECONDS = 60  # per socket operation
DEADLINE_SECONDS = 45 * 60  # per file: the largest archive is about a gigabyte
MAX_BYTES = 8 * 1024**3
_CHUNK = 1024 * 1024


def sha256_of_url(url: str) -> str:
    if not url.startswith("https://"):
        raise PinsError(f"{url}: a pinned download must use https")
    digest = hashlib.sha256()
    total = 0
    deadline = time.monotonic() + DEADLINE_SECONDS
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            while chunk := response.read(_CHUNK):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise PinsError(f"{url}: more than {MAX_BYTES} bytes")
                if time.monotonic() > deadline:
                    raise PinsError(f"{url}: the download took longer than {DEADLINE_SECONDS} s")
                digest.update(chunk)
    except OSError as exc:  # URLError, HTTPError, timeouts and resets are all OSErrors
        raise PinsError(f"{url}: download failed: {exc}") from exc
    return digest.hexdigest()
