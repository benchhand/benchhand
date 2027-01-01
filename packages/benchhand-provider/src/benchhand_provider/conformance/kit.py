# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What every conformance case shares: the registry of a case group, the :class:`Kit` each case gets and the
helpers more than one group uses."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import contract, framing
from . import messages, watch
from .session import CaseFailure, CaseIncomplete, Reply, Session, SuiteError, Timers, expect_error

ALL_FEATURES = (
    "progress",
    "artifacts",
    "project-root",
    "cancel",
    "rich-unfold",
    "integer-parameters",
    "step-import",
    "reach-engagement",
    "reach-insertion",
    "fit-diameter",
    "multi-sheet",
)
"""Every feature benchhand's host offers (protocol section 3), so a case's host is the real one: a provider that lists
``rich-unfold`` gets the richer ``cad-app/unfold`` input it negotiated, one that lists ``integer-parameters`` a
``kernel/build`` part's integer parameter, one that lists ``step-import`` a part imported as STEP, one that lists
``reach-engagement`` a ``tool_reach`` request, one that lists ``reach-insertion`` a reach whose unit travels, one that lists ``fit-diameter`` may add a fitted feature's
diameter to a sheet, and one that lists ``multi-sheet`` may draw a part on several sheets."""
PROPOSED_LIMIT = framing.DEFAULT_MAX_MESSAGE_BYTES
SMALLEST_LIMIT = 65536
"""The lowest ``maxMessageBytes`` the contract allows, which the message-limits case proposes."""
REFUSALS = ("invalid-request", "invalid-params", "method-not-found", "internal-error")
UNTESTABLE_INPUT = ("input-unsupported", "external-missing")
DEFAULT_MIN_VERSION = 1
"""The lowest version a host speaks when ``InitializeParams`` leaves out ``minProtocolVersion``."""


CaseFn = Callable[["Kit"], str | None]
"""A case: it gets the kit and returns a note on what it checked, or nothing."""


@dataclass(frozen=True)
class Case:
    name: str
    summary: str
    run: CaseFn


def registrar(group: list[Case]) -> Callable[[str, str], Callable[[CaseFn], CaseFn]]:
    """The ``case`` decorator of one group: it appends each case to ``group``, which ``cases.CASES`` joins in order."""

    def case(name: str, summary: str) -> Callable[[CaseFn], CaseFn]:
        def register(fn: CaseFn) -> CaseFn:
            group.append(Case(name, summary, fn))
            return fn

        return register

    return case


FIXTURES_DIR = "fixtures"
"""Where a session's project root holds the copy of the inputs file's ``$fixtures`` folder."""


@dataclass
class Kit:
    """What every case gets: the command, the kit inputs and a scratch directory for project roots."""

    command: list[str]
    scratch: Path
    env: dict[str, str]
    timers: Timers = field(default_factory=Timers)
    manifest: dict[str, Any] | None = None
    inputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    probe_deadline: float = 0.5
    fixtures: Path | None = None
    _sessions: int = 0
    _first: dict[str, Any] | None = None
    _range: tuple[int, int] | None = None

    @contextlib.contextmanager
    def session(self) -> Iterator[Session]:
        """A fresh provider in a fresh project root with a ``TMPDIR`` of its own, ended by ``finish``."""
        self._sessions += 1
        root = self.scratch / f"project-{self._sessions}"
        tmp = self.scratch / f"tmp-{self._sessions}"
        _seed(root, self.fixtures)
        tmp.mkdir(parents=True)
        env = {**self.env, "TMPDIR": str(tmp)}
        session = Session(self.command, project_root=root, tmp_dir=tmp, env=env, timers=self.timers)
        try:
            yield session
            session.finish()
        except CaseFailure as exc:
            tail = session.stderr_tail()
            if tail:
                raise CaseFailure(f"{exc}\nstderr tail:\n{tail}") from exc
            raise
        finally:
            session.close()

    def initialize_params(
        self,
        session: Session,
        *,
        features: tuple[str, ...] = ALL_FEATURES,
        versions: tuple[int, int] | None = None,
        limit: int = PROPOSED_LIMIT,
    ) -> dict[str, Any]:
        low, high = versions or (1, contract.protocol_version())
        return messages.initialize_params(
            features=features,
            versions=(low, high),
            limit=limit,
            project_root=str(session.project_root) if "project-root" in features else None,
        )

    def initialize_reply(self, session: Session, params: Any = None, **options: Any) -> dict[str, Any]:
        """Send initialize and return the reply, result or error. ``initialized`` isn't sent yet."""
        if params is None:
            params = self.initialize_params(session, **options)
        if isinstance(params, dict):
            capabilities = params.get("capabilities")
            features = capabilities.get("features", []) if isinstance(capabilities, dict) else []
            session.features = frozenset(f for f in features if isinstance(f, str))
            limits = params.get("limits")
            stated = limits.get("maxMessageBytes") if isinstance(limits, dict) else None
            session.proposed_limit = stated if isinstance(stated, int) else PROPOSED_LIMIT
        request_id = session.request("initialize", params, check=False)
        reply = session.require(request_id, self.timers.initialize, "initialize")
        session.initialized_ok = "result" in reply
        if session.initialized_ok:
            self._check_negotiated(params, reply["result"]["protocolVersion"])
        return reply

    def _check_negotiated(self, params: Any, chosen: int) -> None:
        """Protocol section 3: the version is the highest in both the offered range and the provider's."""
        offer, found = contract.receive("InitializeParams", params)
        if found:
            return  # an offer the provider must refuse: the case judges the reply
        low, high = offer.get("minProtocolVersion", DEFAULT_MIN_VERSION), offer["protocolVersion"]
        if not low <= chosen <= high:
            raise CaseFailure(
                f"initialize chose protocol version {chosen}, outside the offered range {low}..{high}"
            )
        lowest, highest = self.provider_range()
        if not lowest <= chosen <= highest:
            raise CaseFailure(
                f"initialize chose protocol version {chosen}, outside the provider's range {lowest}..{highest}"
            )
        if chosen != min(high, highest):
            raise CaseFailure(
                f"initialize chose protocol version {chosen}; the highest in both {low}..{high} and "
                f"{lowest}..{highest} is {min(high, highest)}"
            )

    def provider_range(self) -> tuple[int, int]:
        """The provider's protocol range: the manifest's, else the one it states refusing a range beyond it."""
        if self._range is None:
            stated = self.manifest["protocol"] if self.manifest is not None else self.refused_range()
            self._range = (stated["min"], stated["max"])
        return self._range

    def refused_range(self) -> dict[str, int]:
        """``data.supported`` from the refusal of a version range beyond the contract's."""
        beyond = contract.protocol_version() + 1000
        with self.session() as session:
            params = self.initialize_params(session, versions=(beyond, beyond))
            request_id = session.request("initialize", params)
            reply = session.require(request_id, self.timers.initialize, "initialize")
            what = f"the version range {beyond}..{beyond}"
            supported = expect_error(reply, "protocol-version-unsupported", what)["data"].get("supported")
            if supported is None:
                raise CaseFailure("protocol-version-unsupported must carry data.supported")
            if supported["min"] <= beyond <= supported["max"]:
                raise CaseFailure(f"data.supported {supported} includes the refused version {beyond}")
        return dict(supported)

    def initialize(self, session: Session, **options: Any) -> dict[str, Any]:
        """Run initialize; the reply must be a result."""
        reply = self.initialize_reply(session, **options)
        if "error" in reply:
            raise CaseFailure(
                f"initialize failed: {reply['error']['data']['code']}: {reply['error']['message']}"
            )
        return reply["result"]

    @contextlib.contextmanager
    def ready(self, **options: Any) -> Iterator[tuple[Session, dict[str, Any]]]:
        """A provider after initialize and initialized (protocol section 2, steps 2 and 3)."""
        with self.session() as session:
            result = self.initialize(session, **options)
            session.initialized()
            yield session, result

    def first_result(self) -> dict[str, Any]:
        """The provider's reply to a plain initialize, from one session."""
        if self._first is None:
            with self.ready() as (_, result):
                self._first = result
        return self._first

    def declared_hooks(self) -> list[str]:
        return [contract.hook_method(h["kind"], h["id"]) for h in self.first_result()["hooks"]]

    def hook_params(
        self, session: Session, method: str, which: str = "call", index: int = 0
    ) -> messages.Message:
        """Params for one call, in a fresh empty ``outDir`` under the session's project root. A string of the
        input holds ``${outDir}`` and ``${projectRoot}`` as this call's, so a file the hook writes lands in its
        own ``outDir``."""
        out_dir = session.project_root / "out" / f"{session.next_id()}"
        out_dir.mkdir(parents=True)
        session.kit_paths.update({out_dir.parent, out_dir})
        given = self.input_for(method, which, index)
        here = {"outDir": str(out_dir), "projectRoot": str(session.project_root)}
        return messages.hook_params(
            method,
            str(session.project_root),
            str(out_dir),
            None if given is None else messages.expand(given, here),
        )

    def input_for(self, method: str, which: str, index: int = 0) -> dict[str, Any] | None:
        """The ``index``th input of ``which`` for ``method``: only ``call`` holds several, and the others are
        their own first."""
        entry = self.inputs.get(method, {}).get(which)
        if isinstance(entry, list):
            return entry[index] if index < len(entry) else None
        return entry if index == 0 else None

    def expectation(self, method: str, index: int, params: dict[str, Any]) -> dict[str, Any] | None:
        """What the inputs file says the ``index``th ``call`` of ``method`` must give, with this call's
        ``${outDir}`` and ``${projectRoot}``, or ``None``."""
        given = self.input_for(method, "expect", index)
        if given is None:
            return None
        here = {"outDir": params["outDir"], "projectRoot": params["projectRoot"]}
        expanded: dict[str, Any] = messages.expand(given, here)
        return expanded

    def call_count(self, method: str) -> int:
        """How many ``call`` inputs ``method`` has, at least one: with none, the call is the empty default."""
        entry = self.inputs.get(method, {}).get("call")
        return len(entry) if isinstance(entry, list) else 1

    def need_input(self, method: str, which: str) -> None:
        if self.input_for(method, which) is None:
            raise CaseIncomplete(f"no `{which}` input given for {method} (--inputs)")

    def checked_call(self, session: Session, method: str, params: Any, *, check: bool = True) -> Reply:
        """A hook call under its deadline that may write only in its own ``outDir`` (protocol section 4).
        The reply is reconciled with that directory as it is read (``Session._record_reply``)."""
        before = watch.snapshot(session.watch_roots)
        request_id = session.request(method, params, check=check)
        reply = session.await_call(request_id, time.monotonic() + self.timers.hook_seconds(method))
        session.judge_call(request_id, before)
        return reply


def refuse_links(folder: Path) -> None:
    """Refuse a fixtures folder that holds a symlink, naming the first one: a link would point a provider's
    write at a file outside the session, and the kit judges only what changes inside it."""
    for here, dirs, files in os.walk(folder):
        for name in sorted([*dirs, *files]):
            if (link := Path(here) / name).is_symlink():
                raise SuiteError(
                    f"$fixtures folder {folder} holds a symlink, {link.relative_to(folder)}; "
                    "fixtures must be real files, so a provider's write can't reach a file outside the session"
                )


def _seed(root: Path, fixtures: Path | None = None) -> None:
    """A project root with files of its own, so an edit or deletion of one shows up, and the inputs file's
    fixtures folder as ``fixtures/``, real files only (``refuse_links``), copied before the provider starts so
    it is part of what a write is judged against."""
    if fixtures is not None:
        refuse_links(fixtures)
    (root / "hw").mkdir(parents=True)
    if fixtures is not None:
        shutil.copytree(fixtures, root / FIXTURES_DIR)
    (root / "hw" / "product.yaml").write_text("name: conformance\n", encoding="utf-8")
    (root / "benchhand.toml").write_text("", encoding="utf-8")


def normalized(reply: Reply, params: dict[str, Any]) -> str:
    body = {key: value for key, value in reply.message.items() if key != "id"}
    return json.dumps(body, sort_keys=True).replace(params["outDir"], "<outDir>")


def nondeterministic(reply: Reply) -> bool:
    result = reply.message.get("result")
    return isinstance(result, dict) and bool(result.get("nondeterministic"))


def outcome(reply: Reply) -> str:
    if "error" in reply.message:
        return f"error {reply.code}"
    result = reply.message["result"]
    return f"coverage {result['coverage']['status']}, {len(result['artifacts'])} artifacts"
