# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A host for the kernel provider, for the kernel suites: it starts ``python -m benchhand_kernel`` in this
environment, speaks the protocol to it on pipes and keeps everything the provider sends, so a test sees the reply,
each ``$/log`` line and what the provider wrote to standard error.

It is not the conformance kit (that checks the protocol and keeps none of the logs), nor the real host, which a case
that needs its handshake starts itself (``benchhand_core.providers.start_provider``). By default it offers the
``artifacts``, ``progress`` and ``cancel`` features and a project root, and sends the hook requests it is given."""

from __future__ import annotations

import contextlib
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_provider import contract, framing
from benchhand_provider.conformance import messages

REPLY_TIMEOUT_S = 300
FEATURES = ("progress", "artifacts", "project-root", "cancel")


@dataclass
class Result:
    """The provider's reply to one hook request, and the notifications that came before it."""

    reply: dict[str, Any]
    logs: list[dict[str, Any]] = field(default_factory=list)
    progress: list[dict[str, Any]] = field(default_factory=list)
    body: bytes = b""  # the reply's frame body, as the provider wrote it

    @property
    def result(self) -> dict[str, Any]:
        assert "result" in self.reply, self.reply
        return self.reply["result"]

    @property
    def parts(self) -> list[dict[str, Any]]:
        return self.result["output"]["parts"]


class Host:
    """One provider process. ``stderr`` is everything it wrote to standard error. ``limit`` is the
    ``maxMessageBytes`` it proposes."""

    def __init__(
        self,
        project_root: Path,
        tmp: Path,
        features: tuple[str, ...] = FEATURES,
        limit: int = framing.DEFAULT_MAX_MESSAGE_BYTES,
    ) -> None:
        self.project_root = project_root
        self._next = 1
        self._stderr = bytearray()
        self.process = subprocess.Popen(  # noqa: S603 - this environment's own provider
            [sys.executable, "-m", "benchhand_kernel"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=project_root,
            env={"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp), "HOME": str(tmp)},
        )
        assert self.process.stderr is not None
        threading.Thread(target=self._drain, args=(self.process.stderr,), daemon=True).start()
        self._limit = limit
        params = messages.initialize_params(
            features=features,
            versions=(1, contract.protocol_version()),
            limit=self._limit,
            project_root=str(project_root),
        )
        self.initialized = self._call("initialize", params)
        self._send({"jsonrpc": "2.0", "method": "initialized"})

    @property
    def stderr(self) -> bytes:
        return bytes(self._stderr)

    def _drain(self, stream: Any) -> None:
        while chunk := stream.read1(65536):
            self._stderr += chunk

    def _send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(framing.encode_frame(framing.dumps(message)))
        self.process.stdin.flush()

    def _call(self, method: str, params: Any) -> Result:
        request_id = self._next
        self._next += 1
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        found = Result({})
        assert self.process.stdout is not None
        while True:
            body = framing.read_frame(self.process.stdout, lambda: self._limit)
            assert body is not None, f"the provider ended; stderr: {self.stderr[-2000:]!r}"
            message = framing.loads_strict(body)
            if message.get("id") == request_id:
                found.reply, found.body = message, body
                return found
            if message.get("method") == "$/log":
                found.logs.append(message["params"])
            elif message.get("method") == "$/progress":
                found.progress.append(message["params"])

    def build(
        self, out_dir: Path, parts: list[dict[str, Any]], workers: int = 1, font: dict[str, str] | None = None
    ) -> Result:
        """A ``kernel/build`` request of the ``parts`` stage, with the pinned ``font`` (a path and its sha256) when
        one is given, which every part that names no inputs of its own binds as ``font_path``."""
        out_dir.mkdir(parents=True, exist_ok=True)
        input_value: dict[str, Any] = {"stage": "parts", "parts": parts, "workers": workers}
        if font is not None:
            input_value["font"] = font
            input_value["parts"] = [
                part if "inputs" in part else {**part, "inputs": {"font_path": font}} for part in parts
            ]
        params = messages.hook_params("kernel/build", str(self.project_root), str(out_dir), input_value)
        return self._call("kernel/build", params)

    def assemble(
        self,
        out_dir: Path,
        trees: list[dict[str, Any]],
        geometry: list[dict[str, Any]],
        outputs: list[dict[str, Any]],
    ) -> Result:
        """A ``kernel/build`` request of the ``assemble`` stage."""
        out_dir.mkdir(parents=True, exist_ok=True)
        input_value = {"stage": "assemble", "trees": trees, "geometry": geometry, "outputs": outputs}
        params = messages.hook_params("kernel/build", str(self.project_root), str(out_dir), input_value)
        return self._call("kernel/build", params)

    def export(self, out_dir: Path, input_value: dict[str, Any]) -> Result:
        """A ``kernel/export`` request."""
        out_dir.mkdir(parents=True, exist_ok=True)
        params = messages.hook_params("kernel/export", str(self.project_root), str(out_dir), input_value)
        return self._call("kernel/export", params)

    def inspect(self, out_dir: Path, input_value: dict[str, Any]) -> Result:
        """A ``kernel/inspect`` request of the operation ``input_value`` holds."""
        out_dir.mkdir(parents=True, exist_ok=True)
        params = messages.hook_params("kernel/inspect", str(self.project_root), str(out_dir), input_value)
        return self._call("kernel/inspect", params)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            assert self.process.stdin is not None
            self.process.stdin.close()
        try:
            self.process.wait(30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        for stream in (self.process.stdout, self.process.stderr):
            if stream is not None:
                stream.close()


@contextlib.contextmanager
def provider(
    project_root: Path,
    tmp: Path,
    features: tuple[str, ...] = FEATURES,
    limit: int = framing.DEFAULT_MAX_MESSAGE_BYTES,
) -> Iterator[Host]:
    host = Host(project_root, tmp, features, limit)
    try:
        yield host
    finally:
        host.close()
