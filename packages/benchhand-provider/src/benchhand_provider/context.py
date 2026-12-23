# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a hook gets besides its params: cancellation, progress, logs and artifacts."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from benchhand_contracts.models.provider.protocol_schema import Artifact, LogParams, ProgressParams

from .contract import to_wire
from .errors import RequestCancelled, RuleViolation
from .framing import DEFAULT_MAX_MESSAGE_BYTES

MAX_ARTIFACT_BYTES = 1024**3
"""The largest file :meth:`Context.artifact` describes: a fixed read cap (ADR-0026), not a setting, so a
runaway file can't hang the provider's read. A file that grows while it is read is stopped at the same cap."""
_CHUNK_BYTES = 1024 * 1024

Notify = Callable[[str, dict[str, Any]], None]
"""Sends one notification about the request, or raises :class:`RuleViolation` (the runtime's check)."""


@dataclass(frozen=True)
class Request:
    """The request a :class:`Context` is about, as the runtime received it."""

    request_id: int
    out_dir: Path
    features: frozenset[str]
    """The features the host offered and the provider asked for (protocol section 3)."""
    cancelled: threading.Event
    max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES
    """The ``maxMessageBytes`` initialize negotiated, which binds the hook's reply (protocol section 1)."""


class Context:
    """One hook request in flight. The runtime makes it; a hook only reads and calls it."""

    def __init__(self, request: Request, notify: Notify) -> None:
        self.request_id = request.request_id
        self.out_dir = request.out_dir
        self.features = request.features
        self.max_message_bytes = request.max_message_bytes
        self._cancelled = request.cancelled
        self._notify = notify
        self._fraction = 0.0
        self._fraction_lock = threading.Lock()

    @property
    def cancelled(self) -> bool:
        """True once the host sent ``$/cancelRequest`` for this request, or shut the provider down."""
        return self._cancelled.is_set()

    @property
    def artifacts(self) -> bool:
        """Whether the result may carry ``artifacts``: the host offered the feature (protocol section 3)."""
        return "artifacts" in self.features

    def raise_if_cancelled(self) -> None:
        """Stop the hook with ``request-cancelled`` if the host cancelled it."""
        if self._cancelled.is_set():
            raise RequestCancelled()

    def wait_cancelled(self, seconds: float) -> bool:
        """Sleep up to ``seconds``, waking early on a cancel. Returns whether the request is cancelled."""
        return self._cancelled.wait(seconds)

    def progress(
        self, fraction: float | None = None, message: str | None = None, stage: str | None = None
    ) -> None:
        """Send ``$/progress`` about this request (protocol section 5). Dropped when the host didn't offer
        ``progress``.

        Raises :class:`RuleViolation` for a ``fraction`` below the last one, before ``initialized``, and once
        the request is answered (FR-056)."""
        params = to_wire(ProgressParams(id=self.request_id, fraction=fraction, message=message, stage=stage))
        with self._fraction_lock:
            if fraction is not None and fraction < self._fraction:
                raise RuleViolation(f"progress fraction {fraction} is below the last one, {self._fraction}")
            self._notify("$/progress", params)
            if fraction is not None:
                self._fraction = fraction

    def log(self, level: str, message: str, data: Any = None) -> None:
        """Send ``$/log``: ``debug``, ``info``, ``warning`` or ``error``. Raises :class:`RuleViolation` before
        ``initialized`` and once the request is answered (FR-056)."""
        params = LogParams.model_validate({"level": level, "message": message, "data": data})
        self._notify("$/log", to_wire(params))

    def out_path(self, name: str) -> Path:
        """``outDir/<name>``, the name of an artifact. It only returns the name: it never writes and doesn't
        look at the file system. Raises :class:`RuleViolation` for a name that isn't a plain relative path.

        Writes go through :meth:`write_artifact` where the bytes are at hand, :meth:`open_out` where the hook
        writes the file itself, and :meth:`artifact` describes a file written that way. Each refuses a name
        that resolves outside ``outDir``. A hook that opens the returned name by path itself is outside that
        check."""
        return self.out_dir.joinpath(*_plain_parts(name))

    def open_out(self, name: str) -> BinaryIO:
        """Open ``outDir/<name>`` for writing, emptied, making any missing folder on the way.

        Raises :class:`RuleViolation` for a refused name, or one that resolves outside ``outDir``."""
        path = self._contained(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.open("wb")

    def write_artifact(self, name: str, data: bytes, media_type: str, role: str) -> Artifact:
        """Write ``outDir/<name>`` and describe it (protocol section 6).

        The bytes go to a new temporary file in the leaf's folder, renamed onto the name, so concurrent
        writers of one name never mix their bytes. A name that resolves outside ``outDir`` is refused with
        :class:`RuleViolation`. Refused unless the host offered ``artifacts``."""
        self._need_artifacts()
        path = self._contained(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        return self._describe(path, len(data), hashlib.sha256(data).hexdigest(), media_type, role)

    def artifact(self, path: Path | str, media_type: str, role: str) -> Artifact:
        """Describe a file the hook wrote under ``outDir``, with its size and sha256 (protocol section 6).

        Refused for a path outside ``outDir`` (:class:`RuleViolation`), and when the host didn't offer
        ``artifacts``. ``ValueError`` for a file that isn't a regular file, or is over
        :data:`MAX_ARTIFACT_BYTES`."""
        self._need_artifacts()
        file = Path(path)
        if file.is_absolute():
            if not file.is_relative_to(self.out_dir):
                raise RuleViolation("an artifact path is not under outDir")
            file = file.relative_to(self.out_dir)
        found = self._contained(file.as_posix())
        size, digest = _size_and_sha256(found)
        return self._describe(found, size, digest, media_type, role)

    def _contained(self, name: str) -> Path:
        """``outDir/<name>``, refused when it resolves outside ``outDir``, as through a link."""
        path = self.out_path(name)
        if not path.resolve().is_relative_to(self.out_dir.resolve()):
            raise RuleViolation(f"{name!r} resolves outside outDir")
        return path

    def _need_artifacts(self) -> None:
        if not self.artifacts:
            raise RuleViolation("the host didn't offer the artifacts feature")

    @staticmethod
    def _describe(path: Path, size: int, sha256: str, media_type: str, role: str) -> Artifact:
        return Artifact.model_validate(
            {"path": str(path), "mediaType": media_type, "role": role, "bytes": size, "sha256": sha256}
        )


def _plain_parts(name: str) -> tuple[str, ...]:
    """The parts of a plain relative name, split on ``/``.

    Raises :class:`RuleViolation` for an absolute name, a ``..`` or ``.`` part, and an empty part. The
    message names the relative name only, never a host path."""
    if name.startswith(("/", "\\")) or Path(name).is_absolute():
        raise RuleViolation("an absolute artifact name is refused: name a path relative to outDir")
    parts = tuple(name.split("/"))
    if any(part in ("", ".", "..") or "\\" in part or "\0" in part for part in parts):
        raise RuleViolation(f"{name!r} is not a plain relative name under outDir")
    return parts


def _size_and_sha256(path: Path) -> tuple[int, str]:
    """The size and sha256 of a regular file, read in chunks and refused past :data:`MAX_ARTIFACT_BYTES`."""
    status = path.stat()
    if not stat.S_ISREG(status.st_mode):
        raise ValueError(f"artifact {path.name!r} is not a regular file")
    if status.st_size > MAX_ARTIFACT_BYTES:
        raise ValueError(f"artifact {path.name!r} is larger than {MAX_ARTIFACT_BYTES} bytes")
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            size += len(chunk)
            if size > MAX_ARTIFACT_BYTES:
                raise ValueError(f"artifact {path.name!r} is larger than {MAX_ARTIFACT_BYTES} bytes")
            digest.update(chunk)
    return size, digest.hexdigest()
