# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The migration rule table: one row per prototype change, applied in this order to each file it names.

Porting a later prototype change (ADR-0015, `task reference-changes`) is one new row here plus its fixture
under packages/benchhand-core/tests/record/migrate_fixtures/<id>/ (before/ and after/ trees). The prototype at
`release.toml` reference_commit 412b5d9 reads record_version 2 only; each row's source names the prototype
commit or PR that introduced the form the row rewrites. docs/contract/record-migration.md lists every row.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_core.record.documents import LEGACY
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.formats import FormatError
from benchhand_core.record.migrate import decisions, hand_edits, product, sub_builds
from benchhand_core.record.migrate.inventory import matches
from benchhand_core.record.migrate.renames import csv_columns, csv_numbers, yaml_keys
from benchhand_core.record.migrate.rule import Rule
from benchhand_core.record.migrate.yaml_edit import ANY

DECISIONS = (f"{LEGACY}/decisions/DR-*.md",)


def _fixture(rule_id: str) -> str:
    return f"migrate_fixtures/{rule_id}"


RULES: tuple[Rule, ...] = (
    Rule(
        id="record-version",
        documents=(f"{LEGACY}/product.yaml",),
        changes="record_version 2, or the record version 1 of prototype PR #319, becomes 3",
        source="b0bce410 (record_version 2, the manufacturing-intent work)",
        fixture=_fixture("record-version"),
        transform=product.record_version,
    ),
    Rule(
        id="human-approval",
        documents=(f"{LEGACY}/product.yaml",),
        changes="flow.profile.human_approval and its flow.profile.asked entry are removed; no design/policy.yaml "
        "is written, so every gate asks, and a value other than all is reported",
        source="1903d0a0 (#307, the project-start profile)",
        fixture=_fixture("human-approval"),
        transform=product.human_approval,
    ),
    Rule(
        id="heat-set-keys",
        documents=(f"{LEGACY}/interfaces.yaml",),
        changes="interfaces[].limits.heat_set[]: hole_d, hole_tol and depth_min become hole_diameter_mm, "
        "hole_deviation_mm and min_depth_mm",
        source="164ab11c (the plugin import; hole_d reworded in b0bce410)",
        fixture=_fixture("heat-set-keys"),
        transform=yaml_keys(
            (("interfaces", ANY, "limits", "heat_set", ANY),),
            {"hole_d": "hole_diameter_mm", "hole_tol": "hole_deviation_mm", "depth_min": "min_depth_mm"},
        ),
    ),
    Rule(
        id="bom-columns",
        documents=(f"{LEGACY}/bom.csv",),
        changes="the columns specification_ref and specification_rev become specification_reference and "
        "specification_revision",
        source="164ab11c (the plugin import)",
        fixture=_fixture("bom-columns"),
        transform=csv_columns(
            {"specification_ref": "specification_reference", "specification_rev": "specification_revision"}
        ),
    ),
    Rule(
        id="verification-column",
        documents=(f"{LEGACY}/verification.csv",),
        changes="the column requirement_id becomes requirement",
        source="164ab11c (the plugin import)",
        fixture=_fixture("verification-column"),
        transform=csv_columns({"requirement_id": "requirement"}),
    ),
    Rule(
        id="bom-number-spacing",
        documents=(f"{LEGACY}/bom.csv",),
        changes="white space around a number in a numeric column (level, qty, mass) is removed; the "
        "prototype's int() and float() accepted it",
        source="164ab11c (the plugin import, validate.py)",
        fixture=_fixture("bom-number-spacing"),
        transform=csv_numbers("bom-row"),
    ),
    Rule(
        id="evidence-configuration-rev",
        documents=(f"{LEGACY}/manufacturing/evidence.yaml",),
        changes="entries[].configuration.part_rev becomes rev",
        source="b0bce410 (the manufacturing-intent work)",
        fixture=_fixture("evidence-configuration-rev"),
        transform=yaml_keys((("entries", ANY, "configuration"),), {"part_rev": "rev"}),
    ),
    Rule(
        id="waiver-valid-until",
        documents=(f"{LEGACY}/manufacturing/evidence.yaml", f"{LEGACY}/manufacturing/findings.yaml"),
        changes="a waiver's expires becomes valid_until, in evidence entries[] and findings dispositions[]",
        source="b0bce410 (the manufacturing-intent work)",
        fixture=_fixture("waiver-valid-until"),
        transform=yaml_keys(
            (("entries", ANY, "waiver"), ("dispositions", ANY, "waiver")), {"expires": "valid_until"}
        ),
    ),
    Rule(
        id="fit-limits-mm",
        documents=(f"{LEGACY}/interfaces.yaml",),
        changes="a fit's limits_mm key is refused until the user moves its limits into the fit's note and "
        "deletes it; record version 3 has no field for explicit fit limits",
        source="the test project's patched plugin (no prototype commit; prototype PR #348 is open)",
        fixture=_fixture("fit-limits-mm"),
        transform=hand_edits.fit_limits,
    ),
    Rule(
        id="assembly-bench-unit",
        documents=(f"{LEGACY}/assembly.yaml",),
        changes="each bench step's unit becomes a record subassembly: sub_build is added to the bench step and to "
        "every step of its unit, a subassembly that holds exactly the unit's members is keyed, or a child "
        "subassembly is written (parent: the base's subassembly) and takes the members, and the step that "
        "installs the unit takes the key as its part. Refuses a unit installed into another open unit, a key "
        "another subassembly or unit has, a key that is a step's or an occurrence's id, a step reference that "
        "names no one occurrence while a unit is open, and a move that would change a member's composed "
        "placement, role or context group",
        source="the test project's local bench kind (IR-005; no prototype commit)",
        fixture=_fixture("assembly-bench-unit"),
        transform=sub_builds.bench_sub_build,
    ),
    Rule(
        id="assembly-bench-sub-build",
        documents=(f"{LEGACY}/assembly.yaml",),
        changes="a bench step with no sub_build is refused until the user names the sub-build it opens",
        source="the test project (no prototype commit; the sub-build form is prototype #334)",
        fixture=_fixture("assembly-bench-sub-build"),
        transform=hand_edits.bench_sub_build,
        yields_to="assembly-bench-unit",
    ),
    Rule(
        id="assembly-place-retained-by",
        documents=(f"{LEGACY}/assembly.yaml",),
        changes="a step whose retained_by is one step id is refused until the user writes it as a list",
        source="the test project (no prototype commit)",
        fixture=_fixture("assembly-place-retained-by"),
        transform=hand_edits.retained_by_scalar,
    ),
    Rule(
        id="decision-gate",
        documents=DECISIONS,
        changes="a MADR gate: {from, to} key becomes the migrated_gate trace; the decision stays kind: design "
        "with its status, and the result notes it. A gate key the trace can't hold refuses the file",
        source="6575b883 (#318, a stage advance approved only on its gate decision)",
        fixture=_fixture("decision-gate"),
        transform=decisions.gate,
    ),
    Rule(
        id="decision-deprecated",
        documents=DECISIONS,
        changes="status deprecated without superseded-by is refused until the user picks accepted, rejected "
        "or superseded",
        source="1a7efb7e (#110, MADR 4.0.0 decision records)",
        fixture=_fixture("decision-deprecated"),
        transform=decisions.deprecated,
    ),
    Rule(
        id="decision-front-matter",
        documents=DECISIONS,
        changes="MADR front matter becomes kind: design: id, kind and title are added, decision-makers and "
        "superseded-by become decision_makers and superseded_by, superseded-by makes status superseded, "
        "and empty name lists are removed",
        source="1a7efb7e (#110, MADR 4.0.0 decision records)",
        fixture=_fixture("decision-front-matter"),
        transform=decisions.front_matter,
    ),
)


def rules_for(path: str) -> list[Rule]:
    """The rules whose documents match the project-relative `path`, in table order."""
    return [rule for rule in RULES if any(matches(pattern, path) for pattern in rule.documents)]


@dataclass(frozen=True)
class Rewritten:
    """What the matching rules make of one file's text: the text, the ids of the rules that changed it, what
    they report, and why a rule could not read it (the text and ids are then those before that rule)."""

    text: str
    applied: tuple[str, ...]
    findings: tuple[Finding, ...]
    unreadable: str | None = None


def rewrite(path: str, text: str) -> Rewritten:
    """Run each rule that matches `path` on `text`, in table order. A rule whose `yields_to` row refused the
    file doesn't run on it: that refusal speaks for it. The migrate service plans every file with it, and the
    evidence reader upgrades a sealed snapshot's documents with it."""
    applied: list[str] = []
    findings: list[Finding] = []
    refused: set[str] = set()  # the rows that refused the file
    for rule in rules_for(path):
        if rule.yields_to in refused:
            continue
        try:
            rewrite_of_rule = rule.run(path, text)
        except FormatError as failure:
            return Rewritten(text, tuple(applied), tuple(findings), f"{rule.id}: {failure}")
        findings.extend(rewrite_of_rule.findings)
        if any(finding.severity == Severity.error for finding in rewrite_of_rule.findings):
            refused.add(rule.id)
        if rewrite_of_rule.text != text:
            text = rewrite_of_rule.text
            applied.append(rule.id)
    return Rewritten(text, tuple(applied), tuple(findings))
