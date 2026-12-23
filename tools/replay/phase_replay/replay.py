# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Replays a record copy under the pinned legacy flow and the draft hybrid profile, one version at a time.

The record is the only state. A version's failure is its failed check results, which the record keeps beside any
rerun (``evidence.py``). The hybrid's new records (commitments, dispositions, trials, the release purpose,
confirmations of migrated decisions, invalidations and project limits) live in the copy's ``hybrid.yaml``, a draft
record that docs/contract/flow-hybrid-delta.md proposes contracts for. Without it, the replay migrates what the
legacy record supports and backfills no consent: the ``layout_freeze`` approval becomes an unconfirmed approach,
and a decision that accepts unproved results becomes an unscoped acceptance that needs confirmation.

The legacy verdicts replay the stage check and the gate decisions of the pinned flow, and judge evidence only as
the aggregate of the runs present. They don't replay the legacy guards or its evidence check, so they compare
evidence eligibility, not the whole legacy freeze.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar, cast

from .commitments import CommitmentState, changed_items, requirement_items
from .evidence import EvidenceView, Result, current
from .profile import Profile, commitment_modes
from .record import (
    Bundle,
    Decision,
    Finding,
    Version,
    load_yaml,
    read_bundles,
    read_decisions,
    read_record_file,
    read_version,
    sha256_data,
    sha256_file,
    version_labels,
    version_number,
)

HYBRID_RECORD = "hybrid.yaml"
HYBRID_KEYS = ("commitments", "dispositions", "trials", "confirmed", "invalidations")
ESCALATE_LIMIT = "flow.escalate_after_attempts"
WHOLE_RECORD_DEPENDENCIES = ("version_manifest", "assembly_yaml", "interfaces_yaml")
T = TypeVar("T")


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reasons: tuple[str, ...]

    @classmethod
    def of(cls, reasons: list[str]) -> Verdict:
        return cls(not reasons, tuple(reasons))


@dataclass(frozen=True)
class RoutedFinding:
    kind: str
    code: str
    subject: str
    outcome: str
    activity: str
    attempts: int


@dataclass(frozen=True)
class Assessment:
    label: str
    stage: str
    phase: str
    legacy_freeze: Verdict
    legacy_issue: Verdict
    evidence: Verdict
    hybrid_freeze: Verdict
    hybrid_issue: Verdict
    failed: tuple[str, ...]
    commitments: tuple[CommitmentState, ...]
    accepted_not_verified: tuple[str, ...]
    needs_confirmation: tuple[str, ...]
    findings: tuple[RoutedFinding, ...]

    @property
    def not_current(self) -> tuple[str, ...]:
        return tuple(c.text for c in self.commitments if not c.current)


@dataclass
class Replay:
    root: Path
    profile: Profile
    attempts: dict[tuple[str, str, str], tuple[int, str]] = field(default_factory=dict)
    routed: dict[str, tuple[RoutedFinding, ...]] = field(default_factory=dict)
    _cache: dict[tuple, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuses a project policy that relaxes a commitment, as the engine's policy loading does."""
        path = self.root / "policy.yaml"
        commitment_modes((load_yaml(path.read_text()) if path.is_file() else None) or {})

    # The record

    def _cached(self, key: tuple, make: Callable[[], T]) -> T:
        if key not in self._cache:
            self._cache[key] = make()
        return cast(T, self._cache[key])

    def version(self, label: str) -> Version:
        return self._cached(("version", label), lambda: read_version(self.root, label))

    def bundles(self, label: str) -> tuple[Bundle, ...]:
        return self._cached(("bundles", label), lambda: read_bundles(self.root, label))

    def decisions(self) -> dict[str, Decision]:
        return self._cached(
            ("decisions",), lambda: {d.id: d for d in read_decisions(self.root, self.profile.edge_gates)}
        )

    def labels(self) -> list[str]:
        return version_labels(self.root)

    def hybrid_record(self) -> dict:
        path = self.root / HYBRID_RECORD
        record = (load_yaml(path.read_text()) if path.is_file() else None) or {}
        for key in HYBRID_KEYS:
            record.setdefault(key, [])
        record.setdefault("release", {})
        record.setdefault("limits", {})
        return record

    def write_hybrid_record(self, record: dict) -> None:
        (self.root / HYBRID_RECORD).write_text(json.dumps(record, indent=2, sort_keys=True))

    def stage_of(self, label: str) -> str:
        """The project's stage when ``label`` is its latest version, else the stage the version was sealed at."""
        if label == self.labels()[-1]:
            return load_yaml((self.root / "product.yaml").read_text())["flow"]["stage"]
        return self.version(label).stage

    def view(self, label: str) -> EvidenceView:
        return EvidenceView(self.profile, self.version(label), self.bundles(label), self.stage_of(label))

    def accepted_decision(self, decision_id: str) -> Decision | None:
        decision = self.decisions().get(decision_id)
        return decision if decision is not None and decision.status == "accepted" else None

    # Findings: routing and attempts

    def _operation(self, label: str, op_id: str) -> dict | None:
        def load() -> dict:
            assembly = read_record_file(self.root, label, "assembly.yaml") or {}
            operations = assembly.get("operations") or []
            occurrences = assembly.get("occurrences") or []
            ops = {op["id"]: op for op in operations if isinstance(op, dict) and "id" in op}
            names = {o["id"]: o.get("PN") for o in occurrences if isinstance(o, dict) and "id" in o}
            return ops | {"@occurrences": names}

        return self._cached(("operations", label), load).get(op_id)

    def _subject_inputs(self, label: str, finding: Finding) -> dict | None:
        version = self.version(label)
        part = finding.subject.get("part")
        if part:
            return {"part": version.part_sha.get(str(part))}
        op = self._operation(label, str(finding.subject.get("assembly_operation")))
        if op is None:
            return None
        occurrences = self._operation(label, "@occurrences") or {}
        names = [str(op.get(key, "")) for key in ("part", "into")]
        pns = [occurrences.get(n.removeprefix("@"), n) for n in names]
        return {"operation": op, "parts": {pn: version.part_sha.get(str(pn)) for pn in pns}}

    def fingerprint(self, label: str, finding: Finding, bundle: Bundle) -> str:
        """What a finding depends on: its subject's parameters and parts, and its run's own inputs. A finding
        whose subject can't be resolved depends on the whole version."""
        inputs = self._subject_inputs(label, finding)
        if inputs is None:
            return sha256_data({"version": self.version(label).manifest_sha, "run": bundle.dependencies})
        own = {k: v for k, v in bundle.dependencies.items() if k not in WHOLE_RECORD_DEPENDENCIES}
        return sha256_data({"subject": inputs, "run": own})

    def _open_findings(self, bundle: Bundle) -> list[Finding]:
        found = [f for f in bundle.findings if f.outcome in ("fail", "unknown")]
        if not found and bundle.worst != "pass":
            run = f"{bundle.top}/{bundle.recipe.get('operation') or bundle.kind}"
            found = [Finding(f"{bundle.kind}.{bundle.worst}", {"run": run}, bundle.path, bundle.worst)]
        return found

    def escalate_after(self) -> int:
        return int(self.hybrid_record()["limits"].get(ESCALATE_LIMIT, self.profile.escalate_after))

    def _activity(self, code: str, attempts: int, limit: int) -> str:
        if attempts >= limit:
            return f"chat (owner), after {attempts} attempts"
        return next((a for prefix, a in self.profile.routes if code.startswith(prefix)), "lead")

    def _count(self, key: tuple[str, str, str], fingerprint: str) -> int:
        count, last = self.attempts.get(key, (0, ""))
        count = count if fingerprint == last else count + 1
        self.attempts[key] = (count, fingerprint)
        return count

    def _route(self, label: str) -> tuple[RoutedFinding, ...]:
        bundles = current(self.bundles(label))
        now = {(b.kind, f.code, f.subject_text): (f, b) for b in bundles for f in self._open_findings(b)}
        ran = {b.kind for b in bundles}
        for key in [k for k in self.attempts if k[0] in ran and k not in now]:
            del self.attempts[key]
        limit = self.escalate_after()
        routed = []
        for key, (finding, bundle) in now.items():
            count = self._count(key, self.fingerprint(label, finding, bundle))
            routed.append(
                RoutedFinding(*key, finding.outcome, self._activity(finding.code, count, limit), count)
            )
        return tuple(routed)

    def observe(self, label: str) -> None:
        """What the engine does when a version's checks land: route its findings, and record an invalidation of
        each freeze or issue commitment whose bytes changed."""
        self._cache.pop(("bundles", label), None)
        self._cache.pop(("version", label), None)
        self.routed[label] = self._route(label)
        self._record_invalidations()

    def observe_all(self) -> list[str]:
        labels = self.labels()
        for label in labels:
            self.observe(label)
        return labels

    # Commitments

    def basis(self, kind: str, label: str) -> dict[str, str]:
        return self._cached(("basis", kind, label), lambda: self._basis(kind, label))

    def _basis(self, kind: str, label: str) -> dict[str, str]:
        if kind == "brief":
            requirements = (read_record_file(self.root, label, "requirements.yaml") or {}).get(
                "requirements", []
            )
            return requirement_items(requirements, sha256_data)
        if kind == "approach":
            return self._approach_items(label)
        return self._sealed_items(kind, label)

    def _approach_items(self, label: str) -> dict[str, str]:
        selection = read_record_file(self.root, label, "manufacturing/selection.yaml") or {}
        chosen = {
            "candidate": (selection.get("recommendation") or {}).get("primary"),
            "decision": (selection.get("assessment") or {}).get("decision"),
        }
        items = {"variant:chosen": sha256_data(chosen)}
        candidates = selection.get("candidates") or []
        items |= {f"scores:{c['id']}": sha256_data(c.get("preference_scores")) for c in candidates}
        interfaces = (read_record_file(self.root, label, "interfaces.yaml") or {}).get("interfaces", [])
        return items | {f"interface:{i['id']}": sha256_data(i) for i in interfaces}

    def _sealed_items(self, kind: str, label: str) -> dict[str, str]:
        folder = self.root / "versions" / label
        version = read_version(self.root, label)
        items = {f"versions/{label}/{name}": _sha_or_absent(folder / name) for name in version.files}
        items[f"versions/{label}/manifest.json"] = _sha_or_absent(folder / "manifest.json")
        view = EvidenceView(self.profile, version, read_bundles(self.root, label), self.stage_of(label))
        for bundle in view.evidence_bundles("freeze"):
            base = self.root / bundle.path
            names = ["manifest.json", *json.loads((base / "manifest.json").read_text()).get("files", {})]
            items |= {f"{bundle.path}/{name}": _sha_or_absent(base / name) for name in names}
        if kind == "issue":
            items["release"] = sha256_data(self.hybrid_record()["release"])
        return items

    def _recorded(self) -> list[dict]:
        """The commitments in the hybrid record, and the approach migrated from the legacy approval when the
        record has none."""
        record = self.hybrid_record()["commitments"]
        if any(c["kind"] == "approach" for c in record):
            return record
        gate = self.profile.approach_gate
        approvals = [
            d for d in self.decisions().values() if d.gate == gate and d.step == "approved" and d.version
        ]
        migrated = [
            {"kind": "approach", "version": d.version, "decision": d.id, "migrated": True}
            | {"basis": self.basis("approach", str(d.version))}
            for d in approvals
        ]
        return migrated + record

    def _changed(self, entry: dict, label: str) -> tuple[str, ...]:
        kind, since = entry["kind"], version_number(entry["version"])
        if kind in ("brief", "approach"):
            later = [v for v in self.labels() if since < version_number(v) <= version_number(label)]
            changed = set().union(*(changed_items(entry["basis"], self.basis(kind, v)) for v in later))
        else:
            changed = changed_items(entry["basis"], self._sealed_items(kind, entry["version"]))
            for inv in self.hybrid_record()["invalidations"]:
                if inv["decision"] == entry["decision"]:
                    changed |= set(inv["changed"])
        return tuple(sorted(changed))

    def _state(self, entry: dict, label: str) -> CommitmentState:
        decision_ok = (
            self._commitment_problem(
                entry["kind"], entry["version"], entry["decision"], sha256_data(entry["basis"])
            )
            is None
        )
        migrated = bool(entry.get("migrated"))
        changed = self._changed(entry, label)
        return CommitmentState(
            entry["kind"], entry["version"], entry["decision"], changed, migrated, decision_ok
        )

    def latest(self, kind: str, label: str) -> CommitmentState | None:
        number = version_number(label)
        entries = [
            c for c in self._recorded() if c["kind"] == kind and version_number(c["version"]) <= number
        ]
        return self._state(entries[-1], label) if entries else None

    def commitment_states(self, label: str) -> tuple[CommitmentState, ...]:
        states = (self.latest(kind, label) for kind in self.profile.commitment_items)
        return tuple(s for s in states if s is not None)

    def _record_invalidations(self) -> None:
        record = self.hybrid_record()
        seen = {(i["decision"], item) for i in record["invalidations"] for item in i["changed"]}
        new = []
        for entry in record["commitments"]:
            if entry["kind"] in ("freeze", "issue"):
                changed = changed_items(entry["basis"], self._sealed_items(entry["kind"], entry["version"]))
                fresh = sorted(item for item in changed if (entry["decision"], item) not in seen)
                new += [{"decision": entry["decision"], "changed": fresh}] if fresh else []
        if new:
            record["invalidations"] += new
            self.write_hybrid_record(record)

    def _commitment_problem(self, kind: str, label: str, decision_id: str, digest: str) -> str | None:
        """Why ``decision_id`` doesn't authorize a ``kind`` commitment on ``label`` whose basis has ``digest``. It
        must be the project owner's approval, given in chat with their words, and scoped to this commitment."""
        decision = self.accepted_decision(decision_id)
        if decision is None:
            return f"{decision_id} is not an accepted decision in the record"
        approval = decision.approval or {}
        owner = self.hybrid_record().get("owner")
        if approval.get("channel") != "chat":
            return f"{decision_id} is not approved in chat (channel {approval.get('channel')})"
        if not owner or approval.get("by") != owner or not str(approval.get("quote") or "").strip():
            return f"{decision_id} is not the project owner's quoted approval"
        wanted = {"kind": kind, "version": label, "basis": digest}
        if decision.commits != wanted:
            return f"{decision_id} doesn't scope a {kind} commitment on {label} with its current basis"
        return None

    def basis_digest(self, kind: str, label: str) -> str:
        """The sha256 an owner decision's ``commits`` scope names for a ``kind`` commitment on ``label``."""
        return sha256_data(self._basis(kind, label))

    def commit(self, kind: str, label: str, decision: str) -> Verdict:
        """Records the owner's commitment on ``label``. A freeze or an issue must pass its verdict, and the decision
        must scope this kind, version and basis."""
        self._cache.pop(("decisions",), None)
        verdict = {"freeze": self.hybrid_freeze, "issue": self.hybrid_issue}.get(kind)
        result = verdict(label) if verdict else Verdict.of([])
        problem = self._commitment_problem(kind, label, decision, self.basis_digest(kind, label))
        if problem:
            result = Verdict.of([*result.reasons, problem])
        if result.allowed:
            record = self.hybrid_record()
            basis = self._basis(kind, label)
            record["commitments"].append(
                {"kind": kind, "version": label, "decision": decision, "basis": basis}
            )
            self.write_hybrid_record(record)
            self._cache.clear()
        return result

    # Acceptances of unverified results

    def _row(self, entry: dict) -> tuple[Bundle, str] | None:
        """The current bundle a disposition names, and the outcome of the row it names in that bundle."""
        for bundle in current(self.bundles(entry["version"])):
            if bundle.path == entry.get("bundle"):
                rows = [o.outcome for o in bundle.outcomes if o.obligation == entry["obligation"]]
                return (bundle, rows[0]) if rows else None
        return None

    def _acceptance_problem(self, entry: dict) -> str | None:
        row = self._row(entry)
        decision = self.accepted_decision(entry["decision"])
        scope = (decision.accepts or {}) if decision else {}
        names = f"{entry['requirement']} {entry['obligation']}"
        wanted = {"requirement": entry["requirement"], "obligation": entry["obligation"]}
        wanted |= {"version": entry["version"], "bundle": entry.get("bundle")}
        if row is not None and row[1] == "fail":
            return f"a failed result can't be accepted: {entry['obligation']} ({entry['decision']})"
        if row is not None and row[1] != "unknown":
            return f"only an unknown result can be accepted: {entry['obligation']} reads {row[1]} ({entry['decision']})"
        if decision is None:
            return f"{entry['decision']} is not an accepted decision in the record"
        if (
            row is None
            or {k: scope.get(k) for k in wanted} != wanted
            or scope.get("result") != row[0].identity
        ):
            return f"{entry['decision']} doesn't cover {names} on its current result"
        sealed = (read_record_file(self.root, entry["version"], "requirements.yaml") or {}).get(
            "requirements", []
        )
        if entry["requirement"] not in {r["id"] for r in sealed}:
            return f"{entry['requirement']} is not a requirement of {entry['version']}"
        return None

    def acceptances(self, label: str) -> tuple[dict[tuple[str, str], dict], list[str]]:
        """The effective acceptances on ``label``, by bundle and obligation, and why each other one doesn't count."""
        effective, refused = {}, []
        for entry in self.hybrid_record()["dispositions"]:
            if entry.get("disposition") != "accepted_not_verified" or entry["version"] != label:
                continue
            problem = self._acceptance_problem(entry)
            if problem:
                refused.append(problem)
            else:
                effective[(str(entry["bundle"]), entry["obligation"])] = entry
        return effective, refused

    def needs_confirmation(self, label: str) -> tuple[str, ...]:
        """Migrated decisions on or before ``label`` that the owner hasn't confirmed: each blocks freeze and issue."""
        confirmed = set(self.hybrid_record()["confirmed"])
        number = version_number(label)
        unscoped = [
            f"{d.accepts_unproven} on {d.version}: unscoped acceptance ({d.id}), needs confirmation"
            for d in self.decisions().values()
            if d.accepts_unproven
            and d.version
            and version_number(d.version) <= number
            and d.id not in confirmed
        ]
        return tuple(unscoped)

    # The invariant, freeze and issue

    def _result_reasons(self, label: str, results: tuple[Result, ...]) -> list[str]:
        accepted, refused = self.acceptances(label)
        fails = [r for r in results if r.outcome == "fail"]
        unknown = [
            r
            for r in results
            if r.outcome in ("unknown", "missing") and (r.bundle.path, r.obligation) not in accepted
        ]
        reasons = list(dict.fromkeys(refused))
        reasons += [f"{len(fails)} failed results"] if fails else []
        reasons += [f"{len(unknown)} unverified results not accepted"] if unknown else []
        return reasons

    def evidence(self, label: str, ask: str) -> Verdict:
        """The invariant on the exact sealed version: never failed, every expected check present, every bundle
        bound, sealed and complete, every applicable result a pass or an effective acceptance, every output
        sealed."""
        view = self.view(label)
        reasons = []
        failed = view.failed()
        if failed:
            reasons.append(f"failed on {label} ({', '.join(failed)}); only a new candidate can qualify")
        missing = view.missing(ask)
        reasons += [f"expected checks missing: {', '.join(missing)}"] if missing else []
        bundles = view.evidence_bundles(ask)
        reasons += view.bundle_reasons(bundles) + view.output_reasons()
        selected = frozenset(b.path for b in bundles)
        reasons += self._result_reasons(label, view.results(bundles, selected))
        return Verdict.of(reasons)

    def _gates(self, number: int) -> dict[str, str]:
        state: dict[str, str] = {}
        for d in self.decisions().values():
            if d.gate and d.step and (d.version is None or version_number(d.version) <= number):
                state[d.gate] = d.step
        return state

    def _commitment_reasons(self, label: str, kinds: tuple[str, ...]) -> list[str]:
        states = {s.kind: s for s in self.commitment_states(label)}
        reasons = [f"no {kind} commitment" for kind in kinds if kind not in states]
        reasons += [f"not current: {states[k].text}" for k in kinds if k in states and not states[k].current]
        return reasons + list(self.needs_confirmation(label))

    def _trial_reasons(self, label: str, when: str) -> list[str]:
        """The trials due before ``when`` by the version's sealed requirements that no passing trial on the version
        covers. The trial must name a specimen and a revision: any revision before freeze, and the release's exact
        revision before issue, whether or not the release claims trial evidence."""
        revision = self.hybrid_record()["release"].get("revision") if when == "issue" else None
        tried = {
            t["requirement"]
            for t in self.hybrid_record()["trials"]
            if t["version"] == label
            and t["result"] == "pass"
            and t.get("specimen")
            and t.get("revision")
            and (when != "issue" or t.get("revision") == revision)
        }
        sealed = (read_record_file(self.root, label, "requirements.yaml") or {}).get("requirements", [])
        due = [r["id"] for r in sealed if (r.get("verification") or {}).get("trial") == when]
        return [f"trial missing before {when}: {req}" for req in due if req not in tried]

    def _freeze_stage_reasons(self, label: str) -> list[str]:
        """The stage check of a freeze and each staged gate not yet approved, hybrid or legacy alike."""
        stage = self.stage_of(label)
        reasons = (
            []
            if stage == "design_freeze"
            else [f"stage check: freeze runs only at design_freeze; the stage is {stage}"]
        )
        gates = self._gates(version_number(label))
        reasons += [
            f"gate {g} is {gates.get(g, 'open')}"
            for g in self.profile.staged_gates
            if gates.get(g) != "approved"
        ]
        return reasons

    def hybrid_freeze(self, label: str) -> Verdict:
        reasons = self._freeze_stage_reasons(label)
        reasons += self._commitment_reasons(label, ("brief", "approach"))
        reasons += self.evidence(label, "freeze").reasons
        return Verdict.of(reasons + self._trial_reasons(label, "freeze"))

    def _release_trial_reasons(self, label: str) -> list[str]:
        release = self.hybrid_record()["release"]
        if not release.get("claims_trial_evidence"):
            return []
        revision = release.get("revision")
        for t in self.hybrid_record()["trials"]:
            if (
                t["version"] == label
                and t.get("revision") == revision
                and t.get("specimen")
                and t["result"] == "pass"
            ):
                return []
        return [
            f"the release claims trial evidence; no passing trial of revision {revision} on {label} names a specimen"
        ]

    def hybrid_issue(self, label: str) -> Verdict:
        stage = self.stage_of(label)
        reasons = (
            [] if stage == "release" else [f"stage check: release runs only at release; the stage is {stage}"]
        )
        freeze = self.latest("freeze", label)
        if freeze is None or freeze.version != label:
            reasons.append(f"no freeze commitment on {label}")
        elif not freeze.current:
            reasons.append(f"the freeze is not current: {freeze.text}")
        reasons += self._commitment_reasons(label, ("brief", "approach"))
        reasons += self.evidence(label, "issue").reasons
        reasons += self._release_trial_reasons(label) + self._trial_reasons(label, "issue")
        return Verdict.of(reasons)

    # Legacy: the stage check and gate state of the pinned flow, and evidence as the aggregate of the runs present

    def legacy_freeze(self, label: str) -> Verdict:
        reasons = self._freeze_stage_reasons(label)
        worst = {b.worst for b in current(self.bundles(label))}
        present = next((r for r in ("missing", "fail", "unknown") if r in worst), "pass")
        return Verdict.of(reasons + ([f"runs present: {present}"] if present != "pass" else []))

    def legacy_issue(self, label: str) -> Verdict:
        stage = self.stage_of(label)
        reasons = (
            [] if stage == "release" else [f"stage check: release runs only at release; the stage is {stage}"]
        )
        product = read_record_file(self.root, label, "product.yaml") or {}
        reasons += [] if product.get("flow", {}).get("frozen") else ["no frozen marker"]
        gates = self._gates(version_number(label))
        return Verdict.of(
            reasons + ([] if gates.get("release") == "approved" else ["gate release is not approved"])
        )

    # The derived view of one version

    def phase(self, label: str, commitments: tuple[CommitmentState, ...]) -> str:
        current_kinds = {c.kind: c for c in commitments if c.current}
        if self.profile.make_and_test and "issue" in current_kinds:
            return self.profile.phase_labels["make_and_test"]
        frozen = current_kinds.get("freeze")
        stage = self.stage_of(label)
        if stage == "design_freeze" and frozen is not None and frozen.version == label:
            return self.profile.phase_labels["issue"]
        return self.profile.phase_labels[self.profile.phase_of_stage[stage]]

    def accepted_not_verified(self, label: str) -> tuple[str, ...]:
        effective, _ = self.acceptances(label)
        return tuple(
            f"{d['requirement']} {ob} in {bundle}: accepted, not verified ({d['decision']})"
            for (bundle, ob), d in effective.items()
        )

    def assess(self, label: str) -> Assessment:
        commitments = self.commitment_states(label)
        return Assessment(
            label=label,
            stage=self.stage_of(label),
            phase=self.phase(label, commitments),
            legacy_freeze=self.legacy_freeze(label),
            legacy_issue=self.legacy_issue(label),
            evidence=self.evidence(label, "own"),
            hybrid_freeze=self.hybrid_freeze(label),
            hybrid_issue=self.hybrid_issue(label),
            failed=self.view(label).failed(),
            commitments=commitments,
            accepted_not_verified=self.accepted_not_verified(label),
            needs_confirmation=self.needs_confirmation(label),
            findings=self.routed.get(label, ()),
        )


def _sha_or_absent(path: Path) -> str:
    return sha256_file(path) if path.is_file() else "absent"
