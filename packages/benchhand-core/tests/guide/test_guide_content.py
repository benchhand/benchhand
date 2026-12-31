# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stage guides' content (spec 008, B4; FR-021 to FR-027, research R16).

The guides sit beside the shipped flow, in flow/data/guides/, and flow.yaml names each by a path relative to itself.
Each test reads the stages and roles from flow.yaml as the guide reads it, and reads the guides as files. COVERED
lists the stages whose guides exist, and a stage outside it skips. All 13 stages are covered.
"""

from __future__ import annotations

import json
import re
import shutil
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

import benchhand_contracts
import benchhand_core.flow as flow_package
import pytest
from benchhand_contracts import UnknownSchemaError, schema_at, violations
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.record.formats import FormatError, parse_yaml
from capability_catalogue.catalogue import load_catalogue
from repo_support import CHECKOUT

REPOSITORY = CHECKOUT
SHIPPED = Path(flow_package.__file__).resolve().parent / "data"
SHIPPED_FLOW = SHIPPED / "flow.yaml"

STAGES = [stage.value for stage in Stage]
COVERED = (
    "ground",
    "intent",
    "specify",
    "concept",
    "layout",
    "parts",
    "detail",
    "bom",
    "analysis",
    "critique",
    "reconcile",
    "design_freeze",
    "release",
)


REQUIREMENTS = "https://benchhand.dev/contracts/record/requirements.schema.json"

# The nine project-start questions, ported by hand from reference/skills/cad-flow/tests/test_flow_profile.py:39 to :50.
QUESTIONS = [
    "Must any part carry a load where breaking or bending would matter? Should I simulate it?",
    "Which fits must not jam or rattle with real, imperfect parts: only the critical ones, all of them, or none?",
    "How much review before release: full, a quick re-check of retainers, mounts and walls, or none?",
    "Which printer, nozzle and filament? What is the bed size?",
    "Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and "
    "smallest-feature limits, or should I wait for a test print?",
    "Will you pick the print orientation, or should I propose options? Which faces must stay clean?",
    "Would you like hinges or joints printed already assembled where that fits?",
    "Should every stage gate wait for your approval, or only intent, variant, freeze and release?",
    "Should generated results (STEP, GLB, renders) be committed to git?",
]
# IR-171 and RULE-03 (research R16): the fifth question loses its offer to wait for a test print.
TEST_PRINT_OFFER = ", or should I wait for a test print?"
FIFTH = (
    "Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and "
    "smallest-feature limits?"
)
# v8 has no gate mode and no gate policy (docs/phases/m2-13.md, "Conditions of `flow.yaml` that were dropped"), so the
# prototype's eighth question, whether a gate goes ahead without asking, is not asked: the guide asks the other eight.
# Two named exceptions to the oracle; the other six questions match it exactly.
EXPECTED_QUESTIONS = [*QUESTIONS[:4], FIFTH, *QUESTIONS[5:7], QUESTIONS[8]]

# Calibration and a test print are no way to pass a gate (RULE-03, FR-024).
SHORTCUT = re.compile(r"test[- ]print|calibrat(?:e|ion)\b", re.IGNORECASE)

# The two IR-175 questions of the intent guide (FR-025) and the words an answer recorded as a requirement holds.
SCOPE_QUESTION = (r"one model", r"class of equipment")
ROUTE_QUESTION = (r"power", r"data", r"route")
RULE06_STAGES = ("ground", "intent", "concept")
EACH_VARIANT = r"each product variant or size class is its own project"
CONFIGURATIONS = r"assembly configurations exist only for operating envelopes"


class Heading(NamedTuple):
    level: int
    text: str
    line: int


class Fence(NamedTuple):
    info: str
    body: str
    line: int
    end: int


# A fence opens with three or more backticks or tildes, indented by at most three spaces (CommonMark). The info string
# of a backtick fence holds no backtick. It closes on a line of the same character, at least as long, and nothing else.
FENCE_OPENING = re.compile(r"( {0,3})(`{3,}(?=[^`]*$)|~{3,})(.*)")
# A fence opened inside a container is no top-level fence: after a blockquote or list marker, or after four spaces of
# indent (an indented code block, or a list item's continuation). The parser does not read these, so a guide that
# opens one fails a named check, and no example hides there.
CONTAINED_FENCE = re.compile(
    r"[ \t]*(?:(?:>|[-*+]|\d+[.)])[ \t]*)+(?P<m1>`{3,}|~{3,})|(?: {4}|\t)[ \t]*(?P<m2>`{3,}|~{3,})"
)
HEADING = re.compile(r"(#{1,6}) +(.+?)")


def slug(heading: str) -> str:
    """The anchor of a heading, as Markdown renderers write it: lower case, punctuation dropped, spaces hyphens."""
    return re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", heading.strip().lower()))


def closes_fence(line: str, marker: str) -> bool:
    return re.fullmatch(rf" {{0,3}}{re.escape(marker[0])}{{{len(marker)},}}[ \t]*", line) is not None


def fences(text: str) -> list[Fence]:
    """Every fenced block of `text`, backtick or tilde: its info string, its body (without the indent of its opening
    line), the line it opens on and the line it ends on. A fence that never closes runs to the end of the text."""
    lines = text.splitlines()
    found: list[Fence] = []
    index = 0
    while index < len(lines):
        opening = FENCE_OPENING.fullmatch(lines[index])
        if opening is None:
            index += 1
            continue
        indent, marker, info = len(opening[1]), opening[2], opening[3].strip()
        close = next((i for i in range(index + 1, len(lines)) if closes_fence(lines[i], marker)), len(lines))
        body = [re.sub(rf"^ {{0,{indent}}}", "", line) for line in lines[index + 1 : close]]
        found.append(Fence(info, "\n".join(body), index + 1, min(close + 1, len(lines))))
        index = close + 1
    return found


def fenced_lines(text: str) -> set[int]:
    """The numbers of the lines that belong to a fenced block, its fence lines included."""
    return {number for fence in fences(text) for number in range(fence.line, fence.end + 1)}


def container_fence_lines(text: str) -> list[int]:
    """The lines that open a fence inside a blockquote, a list item or an indented block, which `fences` doesn't read.
    The closing line of such a fence is not reported again."""
    inside = fenced_lines(text)
    opened: str | None = None
    found: list[int] = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = None if number in inside else CONTAINED_FENCE.match(line)
        if match is None:
            continue
        char = (match["m1"] or match["m2"])[0]
        if opened is None:
            found.append(number)
            opened = char
        elif char == opened:
            opened = None
    return found


def headings(text: str) -> list[Heading]:
    """The headings of `text`, leaving out any line inside a fenced block."""
    inside = fenced_lines(text)
    return [
        Heading(len(match[1]), match[2], number)
        for number, line in enumerate(text.splitlines(), start=1)
        if number not in inside and (match := HEADING.fullmatch(line))
    ]


def section(text: str, anchor: str) -> str | None:
    """The body under the heading with this anchor, up to the next heading of its level or above."""
    lines = text.splitlines()
    marks = headings(text)
    for index, heading in enumerate(marks):
        if slug(heading.text) == anchor:
            end = next((m.line - 1 for m in marks[index + 1 :] if m.level <= heading.level), len(lines))
            return "\n".join(lines[heading.line : end])
    return None


def prose(text: str) -> str:
    """`text` without its fenced blocks."""
    inside = fenced_lines(text)
    return "\n".join(line for number, line in enumerate(text.splitlines(), start=1) if number not in inside)


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", prose(text)).strip()


def first_paragraph(fragment: str) -> str:
    """The first paragraph after the fragment's title."""
    lines = re.sub(r"<!--.*?-->", "", fragment, flags=re.DOTALL).strip().splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    paragraph: list[str] = []
    for line in lines:
        if line.strip():
            paragraph.append(line.strip())
        elif paragraph:
            break
    return " ".join(paragraph)


def numbered(text: str) -> list[tuple[int, str]]:
    return [(int(match[1]), match[2]) for match in re.finditer(r"^(\d+)\. (.+)$", text, flags=re.MULTILINE)]


# --- the flow's stages and roles -------------------------------------------------------------------------------------


def stage_guides(flow_yaml: Path) -> dict[str, dict[str, str]]:
    """Each stage's guide references by role, from `flow_yaml` as the guide reads it (`guide.fragments`)."""
    stages = parse_yaml(flow_yaml.read_text(encoding="utf-8"))["stages"]
    return {name: dict(stage["guides"]) for name, stage in stages.items()}


@pytest.fixture(scope="module")
def shipped_guides() -> dict[str, dict[str, str]]:
    return stage_guides(SHIPPED_FLOW)


@pytest.fixture(params=STAGES)
def stage(request: pytest.FixtureRequest) -> str:
    if request.param not in COVERED:
        pytest.skip(f"the guide of {request.param} lands in a later unit")
    return request.param


def reference_problems(root: Path, stage_name: str, role: str, reference: str) -> list[str]:
    """What is wrong with one guide reference: no file, an anchor the file has no heading for, or an empty fragment."""
    path, _, anchor = reference.partition("#")
    where = f"{stage_name}/{role} -> {reference}"
    if not (root / path).is_file():
        return [f"{where}: no file {path}"]
    text = (root / path).read_text(encoding="utf-8")
    body = text if not anchor else section(text, anchor)
    if body is None:
        return [f"{where}: no heading with the anchor {anchor}"]
    return [] if body.strip() else [f"{where}: the fragment is empty"]


def resolution_problems(
    root: Path, guides: Mapping[str, Mapping[str, str]], stage_names: list[str]
) -> list[str]:
    problems: list[str] = []
    for name in stage_names:
        if "lead" not in guides[name]:
            problems.append(f"{name}: no lead fragment")
        for role, reference in guides[name].items():
            problems += reference_problems(root, name, role, reference)
    return problems


def guide_text(guides: Mapping[str, Mapping[str, str]], stage_name: str) -> str:
    return (SHIPPED / guides[stage_name]["lead"].partition("#")[0]).read_text(encoding="utf-8")


def lead_fragment(guides: Mapping[str, Mapping[str, str]], stage_name: str) -> str:
    path, _, anchor = guides[stage_name]["lead"].partition("#")
    text = (SHIPPED / path).read_text(encoding="utf-8")
    return text if not anchor else section(text, anchor) or ""


# --- fragment resolution (FR-021) ------------------------------------------------------------------------------------


def test_fragments_resolve(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    assert resolution_problems(SHIPPED, shipped_guides, [stage]) == []


def test_missing_anchor_fails(tmp_path: Path, shipped_guides: dict[str, dict[str, str]]) -> None:
    copy = tmp_path / "flow"
    shutil.copytree(SHIPPED / "guides", copy / "guides")
    concept = copy / "guides" / "concept.md"
    text = concept.read_text(encoding="utf-8")
    assert "## Variant unit" in text
    concept.write_text(text.replace("## Variant unit", "## Variant worker"), encoding="utf-8")
    problems = resolution_problems(copy, shipped_guides, ["concept"])
    assert len(problems) == 1
    assert "variant-unit" in problems[0]


def test_missing_file_fails(tmp_path: Path, shipped_guides: dict[str, dict[str, str]]) -> None:
    copy = tmp_path / "flow"
    shutil.copytree(SHIPPED / "guides", copy / "guides")
    (copy / "guides" / "ground.md").unlink()
    assert resolution_problems(copy, shipped_guides, ["ground"]) == [
        "ground/lead -> guides/ground.md: no file guides/ground.md"
    ]


def test_goal_paragraph(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    goal = first_paragraph(lead_fragment(shipped_guides, stage))
    assert goal.startswith("Goal: "), goal
    assert len(goal.split()) >= 12, goal


# --- embedded examples (FR-023, SC-009) ------------------------------------------------------------------------------


def parse_example(fence: Fence) -> object:
    """The parsed body of one example, in the language its info string names: TOML, YAML or JSON."""
    language = fence.info.partition(" ")[0]
    if language == "toml":
        return tomllib.loads(fence.body)
    return parse_yaml(fence.body) if language == "yaml" else json.loads(fence.body)


def fence_problems(fence: Fence, name: str) -> list[str]:
    """What is wrong with one fenced block: no contract `$id` after its language, an `$id` no packaged contract has,
    a body that doesn't parse, or an instance its contract refuses."""
    where = f"{name}:{fence.line}"
    schema_id = fence.info.partition(" ")[2]
    schema_id = schema_id.strip()
    if not schema_id:
        return [f"{where}: the block names no contract $id"]
    try:
        schema_at(schema_id)
    except UnknownSchemaError:
        return [f"{where}: no packaged contract has the $id {schema_id}"]
    try:
        instance = parse_example(fence)
    except (FormatError, ValueError) as error:
        return [f"{where}: the body doesn't parse: {error}"]
    return [
        f"{where}: {violation.pointer or '/'}: {violation.message}"
        for violation in violations(schema_id, instance)
    ]


def container_fence_problems(text: str, name: str) -> list[str]:
    return [
        f"{name}:{line}: a fence opens inside a blockquote, a list item or an indented block; "
        "write an example as a top-level fence"
        for line in container_fence_lines(text)
    ]


def example_problems(text: str, name: str) -> list[str]:
    return container_fence_problems(text, name) + [
        problem for fence in fences(text) for problem in fence_problems(fence, name)
    ]


def test_examples_validate(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    assert example_problems(guide_text(shipped_guides, stage), stage) == []


def test_every_covered_guide_has_an_example(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    assert fences(guide_text(shipped_guides, stage)) != []


def test_every_rendered_role_fragment_of_the_shipped_flow_has_the_shape_of_its_role(
    stage: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    """Each role of the shipped flow renders one fragment. A lead fragment opens with a goal and holds validated
    examples. A unit fragment opens with `You are` and holds no example: its brief and its report are prose."""
    fragments = {name: text for name, text in rendered_fragments(SHIPPED, shipped_guides, (stage,)).items()}
    assert f"{stage}/lead" in fragments
    for name, text in fragments.items():
        assert example_problems(text, name) == []
        if name.endswith("/lead"):
            goal = first_paragraph(text)
            assert goal.startswith("Goal: ") and len(goal.split()) >= 12, name
        else:
            assert first_paragraph(text).startswith("You are "), name
            assert fences(text) == [], name


def test_an_example_with_an_unknown_id_fails() -> None:
    unknown = REQUIREMENTS.replace("requirements", "nothing")
    problems = example_problems(f"```yaml {unknown}\nrequirements: []\n```\n", "probe")
    assert problems == [f"probe:1: no packaged contract has the $id {unknown}"]


def test_an_untagged_example_fails() -> None:
    assert example_problems("```yaml\nrequirements: []\n```\n", "probe") == [
        "probe:1: the block names no contract $id"
    ]


def test_an_example_the_contract_refuses_fails() -> None:
    problems = example_problems(f"```yaml {REQUIREMENTS}\nrequirements: []\n```\n", "probe")
    assert len(problems) == 1
    assert problems[0].startswith("probe:1: /requirements: ")


PART = "https://benchhand.dev/contracts/project/part.schema.json"


def test_a_toml_example_is_checked_against_its_contract() -> None:
    """A part.toml example is TOML, and a field its contract doesn't hold, or a body that isn't TOML, fails."""
    good = 'title = "Base"\nsupply = "buy"\n'
    assert example_problems(f"```toml {PART}\n{good}```\n", "probe") == []
    refused = example_problems(f'```toml {PART}\n{good}make_buy = "buy"\n```\n', "probe")
    assert len(refused) == 1 and refused[0].startswith("probe:1: /: ")
    broken = example_problems(f"```toml {PART}\ntitle = \n```\n", "probe")
    assert len(broken) == 1 and broken[0].startswith("probe:1: the body doesn't parse: ")


UNKNOWN_ID = REQUIREMENTS.replace("requirements", "nothing")


@pytest.mark.parametrize(
    "block",
    [
        pytest.param(f"  ```yaml {UNKNOWN_ID}\n  requirements: []\n  ```\n", id="indented"),
        pytest.param(f"   ~~~yaml {UNKNOWN_ID}\n   requirements: []\n   ~~~\n", id="indented-tilde"),
        pytest.param(f"~~~yaml {UNKNOWN_ID}\nrequirements: []\n~~~\n", id="tilde"),
        pytest.param(f"~~~~yaml {UNKNOWN_ID}\nrequirements: []\n~~~\n~~~~\n", id="long-tilde"),
        pytest.param(f"````yaml {UNKNOWN_ID}\nrequirements: []\n```\n````\n", id="long-backtick"),
    ],
)
def test_an_example_in_any_fence_with_a_bad_id_fails(block: str) -> None:
    assert example_problems(f"Intro.\n\n{block}", "probe") == [
        f"probe:3: no packaged contract has the $id {UNKNOWN_ID}"
    ]


def test_an_indented_tilde_example_the_contract_refuses_fails() -> None:
    problems = example_problems(f"  ~~~yaml {REQUIREMENTS}\n  requirements: []\n  ~~~\n", "probe")
    assert len(problems) == 1
    assert problems[0].startswith("probe:1: /requirements: ")


def test_fences_follow_the_markdown_fence_rule() -> None:
    text = (
        "````yaml a\nx: 1\n```\ny: 2\n````\n"  # the inner three backticks don't close a four-backtick fence
        "~~~json b\n{}\n```\n~~~\n"  # backticks don't close a tilde fence
        "    ```yaml c\n    not a fence\n    ```\n"  # four spaces of indent make a code block
        "```yaml d\nz: 3\n"  # an unclosed fence runs to the end of the text
    )
    assert [(f.info, f.body, f.line) for f in fences(text)] == [
        ("yaml a", "x: 1\n```\ny: 2", 1),
        ("json b", "{}\n```", 6),
        ("yaml d", "z: 3", 13),
    ]


def test_a_heading_inside_a_fence_is_no_heading() -> None:
    text = "# One\n\n~~~text\n## Not a heading\n~~~\n\n  ```text\n  ## Nor this\n  ```\n\n## Two\n"
    assert [h.text for h in headings(text)] == ["One", "Two"]
    assert "Not a heading" not in prose(text)
    assert "Nor this" not in prose(text)
    assert "Two" in prose(text)


VALID_EXAMPLE = (
    f"```yaml {REQUIREMENTS}\n"
    "requirements:\n"
    "  - id: REQ-001\n"
    "    text: The lamp head pivots at least 45 degrees.\n"
    "    rationale: Users direct the light.\n"
    "    source: Project brief\n"
    "    priority: must\n"
    "    verification:\n"
    "      method: T\n"
    "      criteria: Measure the head travel.\n"
    "```\n"
)
CONTAINER_NAME = "a fence opens inside a blockquote, a list item or an indented block"


@pytest.mark.parametrize(
    "block",
    [
        pytest.param(f"> ```yaml {REQUIREMENTS}\n> requirements: []\n> ```\n", id="blockquote"),
        pytest.param(f"> ~~~yaml {UNKNOWN_ID}\n> requirements: []\n> ~~~\n", id="blockquote-tilde-bad-id"),
        pytest.param(f">> ```yaml {REQUIREMENTS}\n>> requirements: []\n>> ```\n", id="nested-blockquote"),
        pytest.param(f"- ```yaml {REQUIREMENTS}\n  requirements: []\n  ```\n", id="list-item"),
        pytest.param(f"1. ```yaml {REQUIREMENTS}\n   requirements: []\n   ```\n", id="numbered-item"),
        pytest.param(
            f"- Step.\n\n    ```yaml {REQUIREMENTS}\n    requirements: []\n    ```\n", id="list-item-indent"
        ),
    ],
)
def test_an_example_inside_a_container_fails_a_named_check(block: str) -> None:
    """A second example in a blockquote or a list item never reaches validation while a regular example is present,
    so the guide fails the check that names it."""
    text = f"Intro.\n\n{VALID_EXAMPLE}\n{block}"
    assert example_problems(VALID_EXAMPLE, "probe") == []
    problems = example_problems(text, "probe")
    rows = block.splitlines()
    line = (
        text.splitlines().index(rows[0])
        + 1
        + next(i for i, row in enumerate(rows) if "```" in row or "~~~" in row)
    )
    assert problems != [], "the guide passed"
    assert problems[0].startswith(f"probe:{line}: {CONTAINER_NAME}"), problems


def test_a_blockquote_that_only_quotes_a_fence_marker_outside_a_block_is_reported_once() -> None:
    text = f"> ```yaml {REQUIREMENTS}\n> a: 1\n> ```\n\n```yaml {REQUIREMENTS}\nrequirements: []\n```\n"
    assert container_fence_lines(text) == [1]


def test_a_quote_marker_followed_by_many_tab_space_runs_is_scanned_without_backtracking() -> None:
    assert container_fence_lines(">" + " \t>" * 200 + "x") == []
    assert container_fence_lines(">" + " \t" * 5000 + "x") == []


def test_a_heading_like_line_inside_a_blockquoted_fence_is_no_heading() -> None:
    text = "# One\n\n> ```text\n> ## Not a heading\n> ```\n\n## Two\n"
    assert [h.text for h in headings(text)] == ["One", "Two"]


# --- the start questions (FR-024, IR-171) ----------------------------------------------------------------------------


def start_questions(specify: str) -> list[tuple[int, str]]:
    return numbered(section(specify, "start-questions") or "")


def test_start_questions_match_oracle(shipped_guides: dict[str, dict[str, str]]) -> None:
    assert QUESTIONS[4].endswith(TEST_PRINT_OFFER)
    assert QUESTIONS[4].removesuffix(TEST_PRINT_OFFER) + "?" == FIFTH
    found = start_questions(guide_text(shipped_guides, "specify"))
    assert found == list(enumerate(EXPECTED_QUESTIONS, start=1))
    oracle = [question for number, question in enumerate(QUESTIONS, start=1) if number != 8]
    pairs = zip(EXPECTED_QUESTIONS, oracle, strict=True)
    assert [number for number, (new, old) in enumerate(pairs, start=1) if new == old] == [1, 2, 3, 4, 6, 7, 8]


def test_the_shortcut_check_flags_the_prototype_question() -> None:
    assert SHORTCUT.search(QUESTIONS[4])
    assert not any(SHORTCUT.search(question) for question in EXPECTED_QUESTIONS)
    assert SHORTCUT.search("Run a printer calibration first.")


def test_no_gate_shortcut(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    text = guide_text(shipped_guides, stage)
    assert SHORTCUT.findall(text) == []
    if stage == "specify":
        assert len(start_questions(text)) == 8


# --- the intent questions (FR-025, IR-175) ---------------------------------------------------------------------------


def asks(question: str, words: tuple[str, ...]) -> bool:
    return all(re.search(word, question, re.IGNORECASE) for word in words)


def test_intent_questions(shipped_guides: dict[str, dict[str, str]]) -> None:
    text = guide_text(shipped_guides, "intent")
    found = numbered(section(text, "intent-questions") or "")
    assert [number for number, _ in found] == [1, 2]
    assert asks(found[0][1], SCOPE_QUESTION), found[0][1]
    assert asks(found[1][1], ROUTE_QUESTION), found[1][1]


def requirement_texts(text: str) -> list[str]:
    """The `text` of every requirement in the guide's requirements examples. An open question or an assumption that
    holds the same words is no requirement."""
    texts: list[str] = []
    for fence in fences(text):
        if fence.info.partition(" ")[2].strip() == REQUIREMENTS:
            texts += [requirement["text"] for requirement in parse_yaml(fence.body)["requirements"]]
    return texts


def test_intent_answers_recorded(shipped_guides: dict[str, dict[str, str]]) -> None:
    text = guide_text(shipped_guides, "intent")
    recorded = requirement_texts(text)
    scope = [t for t in recorded if asks(t, SCOPE_QUESTION[:1]) or asks(t, SCOPE_QUESTION[1:])]
    routes = [t for t in recorded if asks(t, ROUTE_QUESTION)]
    assert scope != [], recorded
    assert routes != [], recorded
    assert set(scope).isdisjoint(routes)
    assert example_problems(text, "intent") == []


# --- one project for each variant (FR-026, RULE-06) ------------------------------------------------------------------


@pytest.mark.parametrize("stage_name", RULE06_STAGES)
def test_rule06_statement(stage_name: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    text = one_line(guide_text(shipped_guides, stage_name))
    assert re.search(EACH_VARIANT, text, re.IGNORECASE), stage_name
    assert re.search(CONFIGURATIONS, text, re.IGNORECASE), stage_name


# --- the files themselves (FR-027) -----------------------------------------------------------------------------------


# v8 has no gate mode: no guide branches on whether a gate asks (docs/phases/m2-13.md). The user's choice at the intent and
# the concept, and the freeze and the release, are asked of the user whatever a project sets.
PROFILE_NAMES = re.compile(r"hybrid|asks_user|flow\.yaml", re.IGNORECASE)
GATE_MODE = re.compile(
    r"gate does not ask|gate asks|policy\.mode|gate policy|mode: auto|auto for them|"
    r"gates your profile marks|the (?:intent|variant) gate",
    re.IGNORECASE,
)


def test_no_guide_branches_on_a_gate_that_asks_or_does_not_ask(
    stage: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    """v8 has no gate mode and no gate policy: the intent, concept, design freeze and release guides always ask the
    user, and no guide tells the agent to choose for the user when "the gate does not ask"."""
    fragments = rendered_fragments(SHIPPED, shipped_guides, (stage,))
    for name, text in fragments.items():
        assert GATE_MODE.findall(one_line(text)) == [], name


@pytest.mark.parametrize("stage_name", ("intent", "concept"))
def test_the_intent_and_concept_guides_record_the_users_choice_as_a_decision_the_user_approves(
    stage_name: str,
) -> None:
    """The user chooses the route and the variant: the lead writes the choice as a proposed decision, records the
    user's own answer with `record.approve_decision`, and only then moves (tools.md: record.approve_decision)."""
    payload = _served(stage_name)
    prose = _served_prose(payload)
    named = _named_tools(prose)
    order = ["record.write_decision", "record.approve_decision", "flow.advance"]
    assert [name for name in named if name in order] == order
    assert "Only after the user explicitly approves" in prose
    assert "record.approve_decision" in {tool["tool"] for tool in payload["tools"]}  # type: ignore[attr-defined]
    _assert_served_tools(payload)


def test_the_guides_name_no_flow_or_profile(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    assert PROFILE_NAMES.findall(guide_text(shipped_guides, stage)) == []


def test_the_guides_name_no_host_path(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    text = guide_text(shipped_guides, stage)
    assert not re.search(r"/(?:Users|home)/", text)


def test_the_guides_name_no_removed_profile_field(
    stage: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    """Record v3 removed flow.profile.human_approval (record migrate's product rule); no guide stores an answer there."""
    assert "human_approval" not in guide_text(shipped_guides, stage)


# The prose gate of CI lints the guides (FR-027): it runs slopvac on every changed Markdown file (docs/tooling.md).


def test_all_stages_have_guides(shipped_guides: dict[str, dict[str, str]]) -> None:
    """SC-005, content part: the shipped flow names a lead guide for each of the 13 stages, and a file exists for each
    covered stage. Every stage is covered, so no file is missing."""
    assert len(STAGES) == 13
    assert set(shipped_guides) == set(STAGES)
    missing = [
        name for name in STAGES if not (SHIPPED / shipped_guides[name]["lead"].partition("#")[0]).is_file()
    ]
    assert missing == [name for name in STAGES if name not in COVERED]


def test_every_role_the_flow_names_has_a_fragment(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    fragments = rendered_fragments(SHIPPED, shipped_guides, COVERED)
    assert {
        "parts/cad-part-designer",
        "parts/cad-sourcing-researcher",
        "parts/cad-mech-reviewer",
        "parts/cad-dfm-reviewer",
        "detail/cad-part-designer",
        "bom/cad-clerk",
        "analysis/cad-analyst",
        "critique/cad-mech-reviewer",
        "critique/cad-dfm-reviewer",
    } <= set(fragments)
    assert [name for name, text in fragments.items() if not text.strip()] == []


# --- the tool notes and the no-project guide (FR-020, FR-032, FR-018; research R15) ----------------------------------

OPEN_PROJECT = SHIPPED / "guides" / "open-project.md"
CATALOGUE = REPOSITORY / "docs" / "architecture" / "capabilities"
TOOL_NOTES = SHIPPED / "guides" / "tools.md"
# The list retired from the package data in M2.14 (design-v8.7 section 5). The guide cases that read it keep the
# frozen copy until M5.7e deletes the gate machinery's lists with their guides' checks.
CHECKS_BY_ITERATION = (
    CHECKOUT / "tests" / "fixtures" / "flow" / "legacy-lists" / "checks-by-iteration.celpolicy"
)
# What a rule's output holds besides check ids: a stage or a role compared with a literal, and a stage list.
NOT_CHECK_IDS = (
    re.compile(r'\.entries\["[^"]*"\]'),
    re.compile(r'==\s*"[^"]*"'),
    re.compile(r"\bin \[[^\]]*\]"),
)
# The check ids the shipped checks-by-iteration list selects, by the catalogue tool that replaces each (docs/architecture/capabilities/,
# `replaces`). An id that is no key is its own catalogue name, as fits.stackup and recheck.stamp are.
CATALOGUE_NAME_OF_CHECK = {
    "validate": "record.validate",
    "validate.result": "record.validate",
    "build": "model.build",
    "scratch.build": "work.build",
    "evidence.check": "evidence.assess",
    "evidence.check_scratch": "evidence.assess",
    "evidence.check_stage": "evidence.assess",
    "evidence.check_stage_after_advance": "evidence.assess",
    "form_check.unit": "checks.form",
    "form_check.changed": "checks.form",
    "form_check.due": "checks.form",
    "form_check.result": "checks.form",
    "sweep.full": "motion.sweep",
    "sweep.smoke_changed": "motion.sweep",
    "sweep.smoke_result": "motion.sweep",
    "motion.default_render": "motion.render",
    "motion.default_render_result": "motion.render",
    "fea.all_cases": "fea.static",
    "fea.smoke_coarse": "fea.static",
    "fea.stale_cases": "fea.static",
    "render.views": "render.product",
    "render.visibility": "render.product",
    "render.visibility_result": "render.product",
    "build_guide": "docset.build",
    "release.seal": "release.package",
}
LISTED_TOOL = re.compile(r"^- `([^`]+)`$", re.MULTILINE)


@pytest.fixture(scope="module")
def catalogue_tools() -> set[str]:
    """The names of the catalogue's tools that are not dropped."""
    tools = load_catalogue(CATALOGUE).tools
    return {tool["name"] for tool in tools if tool["status"] != "dropped"}


def selectable_checks() -> set[str]:
    """The catalogue name of every check the checks-by-iteration rule list can select, read from the rule list's
    outputs."""
    rule_list = parse_yaml(CHECKS_BY_ITERATION.read_text(encoding="utf-8"))
    ids: set[str] = set()
    for rule in rule_list["rule"]["match"]:
        output = rule["output"]
        for pattern in NOT_CHECK_IDS:
            output = pattern.sub("", output)
        ids.update(re.findall(r'"([^"]+)"', output))
    return {CATALOGUE_NAME_OF_CHECK.get(check, check) for check in ids}


def unlisted_checks() -> set[str]:
    """The checks the rule list selects that a guide doesn't list: those no v8 tool serves. checks-by-iteration
    retires in v8 (ADR-0032 §35), so `model.build`, which a v8 agent calls itself, is listed where a guide uses it
    (PR #1689 review r1)."""
    from benchhand_core.middleware.registry import v8_tool_names

    return selectable_checks() - set(v8_tool_names())


def listed_tools(text: str) -> list[str]:
    """The tools a guide lists: the bullets under its Tools heading."""
    return LISTED_TOOL.findall(section(text, "tools") or "")


def tool_notes(text: str) -> dict[str, str]:
    """Each note of tools.md by its tool name: the body under a level-two heading."""
    return {
        heading.text: (section(text, slug(heading.text)) or "")
        for heading in headings(text)
        if heading.level == 2
    }


def tool_problems(
    text: str, name: str, notes: Mapping[str, str], checks: set[str], known: set[str]
) -> list[str]:
    """What is wrong with the tools a guide lists: no note, no catalogue entry, or a check the rule list selects."""
    problems: list[str] = []
    for tool in listed_tools(text):
        if not notes.get(tool, "").strip():
            problems.append(f"{name}: {tool} has no note in tools.md")
        if tool not in known:
            problems.append(f"{name}: {tool} is no tool of the catalogue")
        if tool in checks:
            problems.append(f"{name}: {tool} is a check the rule list selects, so the guide does not list it")
    return problems


def rendered_fragments(
    root: Path, guides: Mapping[str, Mapping[str, str]], stage_names: tuple[str, ...]
) -> dict[str, str]:
    """The text each guide reference of the given stages renders, by `stage/role`: the section under its anchor, ending
    at the next heading of the same or a higher level, or the whole file without an anchor (research R15)."""
    fragments: dict[str, str] = {}
    for name in stage_names:
        for role, reference in guides[name].items():
            path, _, anchor = reference.partition("#")
            text = (root / path).read_text(encoding="utf-8")
            fragments[f"{name}/{role}"] = (section(text, anchor) or "") if anchor else text
    return fragments


def fragment_tool_problems(
    fragments: Mapping[str, str], notes: Mapping[str, str], checks: set[str], known: set[str]
) -> list[str]:
    """What is wrong with the tools each fragment lists: it lists none, or `tool_problems`."""
    problems: list[str] = []
    for name, text in fragments.items():
        if not listed_tools(text):
            problems.append(f"{name}: the fragment lists no tools")
        problems += tool_problems(text, name, notes, checks, known)
    return problems


def test_every_rendered_fragment_lists_tools_with_notes_and_none_is_a_rule_list_check(
    shipped_guides: dict[str, dict[str, str]], catalogue_tools: set[str]
) -> None:
    notes = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))
    fragments = rendered_fragments(SHIPPED, shipped_guides, COVERED)
    assert "concept/cad-concept-designer" in fragments
    problems = fragment_tool_problems(fragments, notes, unlisted_checks(), catalogue_tools)
    assert problems == []


def test_the_open_project_guide_lists_tools_with_notes(catalogue_tools: set[str]) -> None:
    notes = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))
    text = OPEN_PROJECT.read_text(encoding="utf-8")
    assert listed_tools(text) != []
    assert tool_problems(text, "open-project", notes, unlisted_checks(), catalogue_tools) == []


def test_the_variant_unit_lists_its_own_tools_and_none_of_the_lead_s(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """The concept and preview tools are no v8 tools (bhn-sixqf): the variant unit reads the record, and the lead's
    list holds the flow's moves and the decision write."""
    unit = rendered_fragments(SHIPPED, shipped_guides, ("concept",))["concept/cad-concept-designer"]
    assert listed_tools(unit) == ["record.read"]
    lead = rendered_fragments(SHIPPED, shipped_guides, ("concept",))["concept/lead"]
    assert {"flow.advance", "flow.loop_back", "record.write_decision"} <= set(listed_tools(lead))
    assert not {"layout.from_concept", "preview.serve", "preview.stop"} & set(listed_tools(lead))


def test_the_concept_guide_opens_an_exploration_as_brainstorming_starts_and_adds_a_round_per_change(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """M6.10b (bhn-bn3w.9.28): the lead opens an exploration before the first variants, records them as a round,
    and adds a round each time the set of concepts changes."""
    text = lead_prose(shipped_guides, "concept")
    opened = text.index(
        "Open an exploration with `record.write_exploration` and `create` as brainstorming starts"
    )
    first = text.index("Record them as a round with `add_round`")
    changed = text.index(
        "Each time the set of concepts changes, by a merge, a drop or an added variant, add a round"
    )
    assert opened < first < changed
    lead = rendered_fragments(SHIPPED, shipped_guides, ("concept",))["concept/lead"]
    assert "record.write_exploration" in listed_tools(lead)


def test_a_fragment_without_its_own_tools_list_fails(
    tmp_path: Path, shipped_guides: dict[str, dict[str, str]], catalogue_tools: set[str]
) -> None:
    """A file-wide read finds the trailing list for the variant unit too; the fragment read does not."""
    copy = tmp_path / "flow"
    shutil.copytree(SHIPPED / "guides", copy / "guides")
    concept = copy / "guides" / "concept.md"
    text = concept.read_text(encoding="utf-8")
    unit_tools = "\n### Tools\n\n- `record.read`\n"
    assert unit_tools in text
    concept.write_text(text.replace(unit_tools, ""), encoding="utf-8")
    notes = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))
    fragments = rendered_fragments(copy, shipped_guides, ("concept",))
    problems = fragment_tool_problems(fragments, notes, selectable_checks(), catalogue_tools)
    assert problems == ["concept/cad-concept-designer: the fragment lists no tools"]


def test_the_tool_notes_are_catalogue_tools_with_text(catalogue_tools: set[str]) -> None:
    notes = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))
    assert notes != {}
    assert sorted(set(notes) - catalogue_tools) == []
    assert [name for name, note in notes.items() if not note.strip()] == []


def test_the_tool_notes_name_each_tool_once() -> None:
    names = [
        heading.text for heading in headings(TOOL_NOTES.read_text(encoding="utf-8")) if heading.level == 2
    ]
    assert len(names) == len(set(names))


def test_the_rule_list_selects_checks_by_their_catalogue_names(catalogue_tools: set[str]) -> None:
    assert {"record.validate", "fits.stackup", "recheck.stamp"} <= selectable_checks()
    assert "validate" not in selectable_checks()
    # A check id names its catalogue entry, a dropped one too: the evidence checks name evidence.assess, which v8
    # dropped (M5.7b), until the rule list itself goes (M5.7e).
    named = {tool["name"] for tool in load_catalogue(CATALOGUE).tools}
    assert set(CATALOGUE_NAME_OF_CHECK.values()) <= named
    assert set(CATALOGUE_NAME_OF_CHECK.values()) - catalogue_tools == {"evidence.assess"}
    assert "layout" not in selectable_checks()
    assert "cad-analyst" not in selectable_checks()


def test_a_guide_that_lists_the_validate_check_under_its_catalogue_name_fails(
    catalogue_tools: set[str],
) -> None:
    guide = "# Probe\n\n## Tools\n\n- `record.validate`\n"
    notes = {"record.validate": "Use it after you change the record."}
    assert tool_problems(guide, "probe", notes, selectable_checks(), catalogue_tools) == [
        "probe: record.validate is a check the rule list selects, so the guide does not list it"
    ]


def test_the_tool_checks_can_fail() -> None:
    notes = {"record.read": "Use it to read the record."}
    guide = "# Probe\n\n## Tools\n\n- `record.read`\n- `record.add_part`\n- `fits.stackup`\n"
    problems = tool_problems(guide, "probe", notes, {"fits.stackup"}, {"record.read", "fits.stackup"})
    assert problems == [
        "probe: record.add_part has no note in tools.md",
        "probe: record.add_part is no tool of the catalogue",
        "probe: fits.stackup has no note in tools.md",
        "probe: fits.stackup is a check the rule list selects, so the guide does not list it",
    ]


def test_the_no_project_guide_opens_with_the_project_open_call() -> None:
    text = OPEN_PROJECT.read_text(encoding="utf-8")
    assert first_paragraph(text).startswith("Goal: ")
    steps = numbered(section(text, "steps") or "")
    assert steps != []
    assert "`project.open`" in steps[0][1]
    assert "project.open" in listed_tools(text)


def test_the_no_project_guide_gives_the_bind_and_create_steps() -> None:
    """Spec 014 FR-027 and FR-028: an empty call reports the binding, an explicit bind needs an absolute folder, and
    a folder with no project gets the create action or the statement that creating is not available."""
    text = one_line(OPEN_PROJECT.read_text(encoding="utf-8"))
    assert re.search(r"no arguments\. It reports the project", text)
    steps = [
        one_line(step)
        for _, step in numbered(section(OPEN_PROJECT.read_text(encoding="utf-8"), "steps") or "")
    ]
    bind = next(index for index, step in enumerate(steps) if "the folder for a new one" in step)
    assert "Call `project.open` again with that path" in steps[bind]
    # The create fallback comes only after an explicit bind of the intended folder was refused.
    create = next(
        index for index, step in enumerate(steps) if "creating a project is not available yet" in step
    )
    assert create > bind
    assert re.search(
        r"Follow the create action when that refusal offers one\. Only when it offers none", steps[create]
    )
    assert "no arguments. It reports the project" in text


def test_the_flow_notes_name_the_advisory_moves_and_the_proposed_decision() -> None:
    """design-v8.7 §5 Flow graph [C-29]: flow.advance moves whatever the conditions say, flow.loop_back records its
    reason as a proposed decision, and only the user's approval accepts a decision."""
    notes = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))
    assert "flow.transition" not in notes and "flow.gate_packet" not in notes
    assert "It moves the stage whatever the conditions say" in one_line(notes["flow.advance"])
    assert "It writes the reason as a proposed decision with the stage change" in one_line(
        notes["flow.loop_back"]
    )
    write_decision = one_line(notes["record.write_decision"])
    assert "design decision" in write_decision
    assert (
        "only the user's approval, through `record.approve_decision`, accepts or rejects it" in write_decision
    )


def test_no_guide_names_a_retired_flow_tool(stage: str, shipped_guides: dict[str, dict[str, str]]) -> None:
    """design-v8.7 §14 M3.8, Guides [C-29]: the guides name the v8 flow tools, not flow.transition or
    flow.gate_packet."""
    text = guide_text(shipped_guides, stage)
    assert "flow.transition" not in text and "flow.gate_packet" not in text


_TOOLS_HEADING = re.compile(r"^#{2,3} Tools\n\n((?:- `[^`]+`\n?)+)", re.MULTILINE)


def test_every_tools_list_of_a_guide_names_only_tools_a_v8_session_offers(
    stage: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    """design-v8.7 §14 M3.8, Guides [C-29], and bhn-sixqf: each Tools list of a stage guide, the lead's and each
    unit's, names only tools in the generated registry's v8 view, so an agent never calls one a v8 session lacks
    (PR #1180 review r1, P2). The view is read from the installed registry, never a copy."""
    from benchhand_core.middleware.registry import v8_tool_names

    text = guide_text(shipped_guides, stage)
    lists = _TOOLS_HEADING.findall(text)
    listed = [name for block in lists for name in re.findall(r"^- `([^`]+)`$", block, re.MULTILINE)]

    assert lists and listed, stage
    assert [name for name in listed if name not in v8_tool_names()] == []


# --- the gate order of the analysis, critique, reconcile, design-freeze and release guides ---------------------------

# Flow contract, "Gate decisions": flow.transition records the gate decision itself, and flow.yaml's requirements need
# the gate's inputs before it: the version's fast checks for a provisional step, the full check and the user's answer
# for the layout, parts, detail and analysis gates (and, for the parts gate, both light reviews), the reconciled
# bill of materials for the edge out of bom, the dispositions for the edge out of reconcile, the newest build's outputs_present for the design freeze, and the
# user's own approval of the whole gate view for the release (design-v8.7 §5 Release).
NEW_GUIDES = (
    "layout",
    "parts",
    "detail",
    "bom",
    "analysis",
    "critique",
    "reconcile",
    "design_freeze",
    "release",
)


def lead_prose(guides: Mapping[str, Mapping[str, str]], stage_name: str) -> str:
    """One line of the prose of the stage's `lead` fragment, as the loaded flow resolves it and without its Tools
    list, so that a tool named in a step is the first mention."""
    fragment = rendered_fragments(SHIPPED, guides, (stage_name,))[f"{stage_name}/lead"]
    return one_line(fragment).partition(" Tools - ")[0]


@pytest.mark.parametrize("stage_name", NEW_GUIDES)
def test_a_new_guide_leaves_the_gate_decision_to_the_transition(
    stage_name: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    text = lead_prose(shipped_guides, stage_name)
    assert "record the confirmation and the approval decision" not in text
    assert "After the decision is recorded" not in text
    assert "record the gate decision yourself" not in text


def test_the_analysis_guide_saves_builds_reads_each_result_and_asks_before_it_moves_on(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """v8 has no full check, verification row or motion plan: the analysis is the joint sweep and the `fea.*` checks
    of one build, read from the version's build, credited to a requirement only through its `verified_by`."""
    text = lead_prose(shipped_guides, "analysis")
    assert_in_order(
        text,
        (
            "Save the version with `version.save`",
            "call `flow.guide` to see what the move out of this stage still needs",
            "Build the same version with `model.build`",
            "`attach.outcome`",
            "Read the checks of the version's build with `release.prepare`",
            "ask whether the analysis is right",
            "Otherwise call `flow.advance` to move on",
        ),
    )
    assert "its own `status` credits nothing" in text
    assert "A result that is missing or `unknown` stays unknown, and never passes" in text
    assert "`fea.strength_regional`" in text and "`fea.not_converged`" in text


def test_the_critique_guide_moves_on_only_when_both_verdicts_are_in(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    text = lead_prose(shipped_guides, "critique")
    assert text.index("When both verdicts are in, call `flow.advance`") > text.index(
        "Write each reviewer's verdict, findings and evidence as a proposed decision with `record.write_decision`"
    )


def test_the_reconcile_guide_records_the_dispositions_before_it_moves_on(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """v8 has no recheck stamp and no producer bundle: each disposition is a decision, and the move follows."""
    text = lead_prose(shipped_guides, "reconcile")
    dispositions = text.index(
        "Record a disposition for each finding as a decision with `record.write_decision`"
    )
    transition = text.index("call `flow.advance` to move to the design freeze")
    assert dispositions < transition
    assert "recheck.verify" not in text and "recheck stamp" not in text
    assert "bundle" not in text and "manifest_sha256" not in text
    assert text.index("ask the user first, and record the decision with the user's words only after") > 0


def test_the_reconcile_guide_never_waives_a_fail_and_gives_each_unknown_to_the_release_waiver(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """tests/release/test_release.py: only `release.approve` waives, one waiver for each pair in `waivable`, and a
    pair that fails gives `waiver.on_fail`. A guide that names `accepted_waiver` or `accepted_not_verified` names a
    disposition no tool takes."""
    text = lead_prose(shipped_guides, "reconcile")
    assert "accepted_waiver" not in text and "accepted_not_verified" not in text
    assert "A pair that reads `fail` is never waivable" in text
    assert "`release.prepare` lists each such (check, subject) pair in `waivable`" in text
    assert "A result that reads `unknown` stays unknown, with its own reason" in text
    assert "Do not write a disposition that turns a `fail` or an `unknown` into a pass" in text


def test_the_reconcile_guide_has_a_decision_recorded_when_both_reviews_are_clean(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    text = lead_prose(shipped_guides, "reconcile")
    assert "When both reviews returned no findings, write one decision that says so" in text
    assert text.index("write one decision that says so") < text.index(
        "call `flow.advance` to move to the design freeze"
    )


def _served(stage_name: str) -> dict[str, object]:
    """What `flow.guide` serves for a stage as reference guidance: its steps and its tools with their notes."""
    from .test_guide_service import call, stage_state

    payload = call(stage_state(Stage.concept), stage=stage_name).payload
    assert payload["stage"] == stage_name
    return payload


def _served_prose(payload: Mapping[str, object]) -> str:
    """The served steps and what follows them, up to the Tools list."""
    steps = str(payload["steps"]).partition("\n## Steps\n")[2]
    return one_line(steps.partition("\n## Tools")[0])


def _named_tools(prose: str) -> list[str]:
    """The tools the served prose names, in the order of their first mention."""
    from benchhand_core.middleware.registry import v8_tool_names

    names = re.findall(r"`([a-z_]+\.[a-z_]+)`", prose)
    return list(dict.fromkeys(name for name in names if name in v8_tool_names()))


def _assert_served_tools(payload: Mapping[str, object]) -> None:
    """Every tool the served steps name is a v8 tool the payload serves, each with a note."""
    served = {tool["tool"]: tool["note"] for tool in payload["tools"]}  # type: ignore[attr-defined]
    named = set(_named_tools(_served_prose(payload))) - {"flow.guide"} - unlisted_checks()
    assert named <= served.keys(), sorted(named - served.keys())
    assert [tool for tool, note in served.items() if not note.strip()] == []


def _approval_holds(prose: str) -> bool:
    """The served prose tells the agent that an approval holds only while both statuses read `accepted` and the
    stored digest matches the one `record.read` returns, as the raw text alone still says `accepted` after an edit
    (tests/project/test_decision_approve.py, the hand-edit case)."""
    return all(marker in prose for marker in ("`status`", "`approval.status`", "`approval.decision_sha256`"))


# The words of the v3 flow that bhn-8riz8 removed from every served guide: gate modes and policy entries, the seal,
# freeze and revision, the full check and its sweep intervals, verification rows, light-review verdict bundles, and the
# tools that `tools/list` of a v8 session doesn't offer (PR #1689 review r1, "Known gaps").
RETIRED_TERMS = (
    "gate policy",
    "checks.run",
    "release.package",
    "docset.build",
    "frozen version",
    "revision letter",
    "full check",
    "unproved interval",
    "verification row",
    "motion plan",
    "service class",
    "accepted_waiver",
    "accepted_not_verified",
    "assembly.yaml",
    "bom-row",
    "gate decision",
)


@pytest.mark.parametrize("stage_name", COVERED)
def test_every_served_guide_is_free_of_the_v3_flow_and_names_only_tools_a_v8_session_offers(
    stage_name: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    """What `flow.guide` serves for each stage: its steps, its tools and their notes name no retired term and no tool
    outside the v8 registry's view (the live `tools/list` of `benchhand mcp`, bhn-8riz8), and a tool its steps name
    is served with a note."""
    from benchhand_core.middleware.registry import v8_tool_names

    for role in shipped_guides[stage_name]:
        from .test_guide_service import call, stage_state

        payload = call(stage_state(Stage.concept), stage=stage_name, role=role).payload
        text = (
            one_line(str(payload["steps"])) + " " + " ".join(str(tool["note"]) for tool in payload["tools"])
        )  # type: ignore[attr-defined]
        assert [term for term in RETIRED_TERMS if term in text] == [], (stage_name, role)
        named = set(re.findall(r"`([a-z_]+\.[a-z_]+)`", str(payload["steps"])))
        named = {name for name in named if not name.endswith((".py", ".toml", ".md"))}
        prefixes = (
            "record.", "version.", "model.", "flow.", "release.", "jobs.", "machine.", "serve.", "env.", "check.",
            "fea.", "part.", "process.", "save.", "write.", "waiver.", "restore.", "envelope.", "parameters.",
        )  # fmt: skip
        check_ids = {"fea.stiffness", "fea.strength", "fea.*"}
        tools = {name for name in named if name.startswith(prefixes)} - check_ids
        codes = {name for name in tools if name not in v8_tool_names()}
        # A refusal code or a reason, such as `release.stale` or `fea.strength_regional`, is no tool; a tool the v8
        # view lacks is neither, so every name that is no tool of the view must be a code of the core.
        from benchhand_core.codes import CODES

        assert codes <= CODES.keys(), (stage_name, role, sorted(codes - CODES.keys()))
        served = {tool["tool"] for tool in payload["tools"]}  # type: ignore[attr-defined]
        assert served <= v8_tool_names(), sorted(served - v8_tool_names())


def test_the_tool_notes_hold_a_note_only_for_a_tool_a_v8_session_offers() -> None:
    """bhn-8riz8: tools.md held a note for each of 27 tools that `tools/list` doesn't offer (`checks.run`,
    `release.package`, `docset.build`, `concept.*`, `motion.*`, `fea.case_from_requirement`, `work.*`, `record.add_*`
    and the rest). A note recommends the tool, so none stays."""
    from benchhand_core.middleware.registry import v8_tool_names

    notes = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))
    assert sorted(set(notes) - v8_tool_names()) == []


@pytest.mark.parametrize(
    "stage_name", ("layout", "parts", "detail", "bom", "analysis", "reconcile", "design_freeze")
)
def test_a_stage_that_builds_reads_the_attachment_only_from_attach_outcome(stage_name: str) -> None:
    """The review r1 of the docs PRs: a build is attached only when `attach.outcome` says `attached`; `kept` leaves the
    version's earlier build in place and discards this attempt's checks (tests/kernel/test_attach.py)."""
    prose = _served_prose(_served(stage_name))
    assert "`attach.outcome`" in prose
    assert "`attached`" in prose and "`kept`" in prose
    assert "attached` or `kept`" not in prose
    assert (
        "a job that finished, is not enough" in prose
        or "only `attached` means" in prose
        or "`attached` makes" in prose
    )


@pytest.mark.parametrize("stage_name", ("layout", "parts", "detail", "analysis"))
def test_a_stage_that_reads_checks_keeps_each_unknown_with_its_own_reason_and_is_no_pass(
    stage_name: str,
) -> None:
    """tests/checks/test_matching.py: an `unknown` result carries its own reason, such as `check.not_built`,
    `fea.strength_regional` or `machine.missing`, and never counts as a pass."""
    prose = _served_prose(_served(stage_name))
    assert "`unknown`" in prose and "`reason`" in prose
    assert "no pass" in prose or "not a pass" in prose or "never passes" in prose


def test_the_specify_guide_asks_eight_questions_with_no_gate_policy_and_says_where_each_answer_goes() -> None:
    """The eighth prototype question was the gate policy entry (specify.md before bhn-8riz8); v8 has neither gate mode
    nor policy (docs/phases/m2-13.md), `project.questions` and `project.record_profile` are no v8 tools, so each answer
    goes to a file or a tool a session has."""
    payload = _served("specify")
    prose = _served_prose(payload)
    assert (
        "gate policy" not in prose and "project.record_profile" not in prose and "flow profile" not in prose
    )
    assert "No tool stores the answers as a profile, so each answer goes where the work needs it" in prose
    for destination in ("`[[load_case]]`", "`machine.new`", "`[hints.fdm]`", "`record.write_decision`"):
        assert destination in prose, destination
    assert {"machine.new", "record.edit", "record.approve_decision"} <= {
        tool["tool"]
        for tool in payload["tools"]  # type: ignore[attr-defined]
    }


def test_the_served_specify_example_is_a_requirement_a_check_can_credit() -> None:
    payload = _served("specify")
    examples = {fence.info.rpartition("/")[2]: fence for fence in fences(str(payload["steps"]))}
    assert set(examples) == {"requirements.schema.json", "interfaces.schema.json"}
    requirement = tomllib.loads(examples["requirements.schema.json"].body)["REQ-004"]
    assert requirement["verified_by"] == [{"check": "fea.stiffness", "subject": "LMP-0003/reach"}]
    assert requirement["limit"] == {"max": 2, "unit": "mm"}


def test_the_reconcile_and_release_guides_never_waive_a_fail() -> None:
    """tests/release/test_release.py: a waiver naming a pair that fails is `waiver.on_fail`."""
    assert "never waivable" in _served_prose(_served("reconcile"))
    assert "Never waive a pair in `failed`" in _served_prose(_served("release"))


def test_the_served_design_freeze_saves_builds_and_records_the_user_s_answer_before_it_moves() -> None:
    """v8 has no seal, freeze or gate decision (design-v8.7 §5 Flow graph): the served freeze saves and builds the
    version, judges the attempt by `attach.outcome`, reads the build the version keeps from `release.prepare`, writes
    the freeze as a proposed decision, records the user's answer with `record.approve_decision`, and only then moves.
    Its example is the arguments `record.write_decision` takes, and it doesn't claim the user's answer."""
    payload = _served("design_freeze")
    prose = _served_prose(payload)
    named = _named_tools(prose)
    order = [
        "version.save",
        "model.build",
        "jobs.result",
        "release.prepare",
        "record.write_decision",
        "record.approve_decision",
    ]
    assert [name for name in named if name in order] == order
    assert named.index("record.approve_decision") < named.index("flow.advance")
    assert "`attach.outcome`" in prose and "`not_applicable`" in prose and "`op_id`" in prose
    assert "seal" not in prose and "evidence.digest" not in prose
    assert _approval_holds(prose)
    _assert_served_tools(payload)
    (fence,) = fences(str(payload["steps"]))
    assert fence.info == "yaml https://benchhand.dev/contracts/record/write-decision.schema.json"
    assert fence_problems(fence, "design_freeze") == []
    assert "agreed" not in str(parse_yaml(fence.body)["body"])


def test_the_served_release_prepares_approves_composes_and_verifies_with_every_release_tool() -> None:
    """design-v8.7 §5 Release: prepare, approve, compose, then verify. The served release serves every release tool
    the v8 registry has, names only refusal codes the core defines, and its example validates as `release.approve`'s
    arguments with a waiver for each pair it names."""
    from benchhand_core.codes import CODES
    from benchhand_core.middleware.registry import v8_tool_names

    payload = _served("release")
    prose = _served_prose(payload)
    named = _named_tools(prose)
    order = ["release.prepare", "result.retrieve", "release.approve", "release.compose", "version.verify"]
    assert [name for name in named if name in order] == order
    served = {tool["tool"] for tool in payload["tools"]}  # type: ignore[attr-defined]
    assert {name for name in v8_tool_names() if name.startswith("release.")} <= served
    codes = set(re.findall(r"`((?:release|waiver)\.[a-z_]+)`", prose)) - v8_tool_names()
    assert codes and codes <= CODES.keys(), sorted(codes - CODES.keys())
    assert "checks.run" not in prose and "revision" not in prose and "seal" not in prose
    _assert_served_tools(payload)
    (fence,) = fences(str(payload["steps"]))
    assert fence.info == "json https://benchhand.dev/contracts/release/approve.schema.json"
    assert fence_problems(fence, "release") == []
    assert json.loads(fence.body)["waivers"] != []


def test_the_served_release_states_what_the_view_covers_and_what_a_stopped_compose_issued() -> None:
    """PR #1689 review r1: the freeze holds only while its approval binds; `waivable` holds `missing` pairs too
    (tests/release/test_release_checks.py), and an approval that leaves one out is `release.blocked`
    (tests/release/test_release.py); the zip holds `manifest.json` and `okh.toml` beside the payload
    (tests/release/test_release_compose.py); and a stopped compose may have issued the release, so the agent reads
    each `publication` value (tests/release/test_release_faults.py)."""
    from benchhand_contracts.models.release.compose_schema import ReleaseComposePublication

    prose = _served_prose(_served("release"))
    assert _approval_holds(prose)
    assert "`warn`, `unknown` or `missing`" in prose and "Never waive a pair in `failed`" in prose
    assert "`manifest.json` and `okh.toml`" in prose and "aren't in `payload`" in prose
    assert "`publication`" in prose
    assert all(f"`{each.value}`:" in prose for each in ReleaseComposePublication)
    assert "tags nothing when it stops" not in prose


@pytest.mark.parametrize(
    ("stage", "next_actions"),
    [
        pytest.param(Stage.design_freeze, [("flow.advance", {"to": "release"})], id="freeze-advice-met"),
        pytest.param(Stage.release, [("record.read", {})], id="release-no-edge-out"),
    ],
)
def test_the_live_freeze_and_release_serve_the_build_note_with_no_advice_naming_it(
    stage: Stage, next_actions: list[tuple[str, dict[str, str]]]
) -> None:
    """PR #1689 review r1 (P2): `model.build` reaches the live payload from the engine's advice only while the
    freeze edge's `outputs_present` is unmet, and the release has no edge out, so both guides list it: a freeze whose
    advice is met and a release whose `release.prepare` says `release.not_built` still serve its note."""
    from .test_guide_service import action, call, note_of, stage_state

    state = stage_state(stage, checks=[], next_actions=[action(tool, args) for tool, args in next_actions])
    payload = call(state).payload

    assert (payload["stage"], payload.get("reference", False)) == (stage.value, False)
    served = {tool["tool"]: tool["note"] for tool in payload["tools"]}
    assert served.get("model.build") == note_of("model.build")


def test_the_release_guide_lists_no_tool_the_rule_list_selects(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """The release iteration selects build_guide and release.seal (checks-by-iteration.celpolicy), the catalogue's
    docset.build and release.package, once the release gate is approved. `checks.run` runs them."""
    release = rendered_fragments(SHIPPED, shipped_guides, ("release",))["release/lead"]
    assert {"docset.build", "release.package"} <= selectable_checks()
    assert set(listed_tools(release)) & {"docset.build", "release.package"} == set()


# --- the gate order of the layout, parts, detail and bom guides ------------------------------------------------------


def assert_in_order(text: str, markers: tuple[str, ...]) -> None:
    """Every marker is in `text`, and each comes after the one before it."""
    missing = [marker for marker in markers if marker not in text]
    assert missing == [], missing
    positions = [text.index(marker) for marker in markers]
    assert positions == sorted(positions), dict(zip(markers, positions, strict=True))
    assert len(set(positions)) == len(positions)


PART_NUMBER = re.compile(r"[A-Z]{2,5}-[0-9]{4}")  # the pn scalar of contracts/record/common.tsp


def example_values(node: object) -> list[str]:
    """Every string value of a parsed example."""
    if isinstance(node, str):
        return [node]
    children = node.values() if isinstance(node, dict) else node if isinstance(node, list) else []
    return [value for child in children for value in example_values(child)]


def foreign_part_numbers(text: str) -> list[str]:
    """The part numbers of the parsed examples of `text` that are not lamp-arm part numbers (LMP-)."""
    values = [value for fence in fences(text) for value in example_values(parse_example(fence))]
    return sorted(
        {value for value in values if PART_NUMBER.fullmatch(value) and not value.startswith("LMP-")}
    )


def test_examples_use_lamp_arm_part_numbers_only(
    stage: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    """The examples name parts of the lamp-arm example product, whose part numbers start with LMP."""
    assert foreign_part_numbers(guide_text(shipped_guides, stage)) == []


def test_the_part_number_check_sees_every_valid_prefix_length() -> None:
    """The pn scalar allows two to five capital letters, so `AB-0001` and `WIDGT-0001` are part numbers too."""
    for pn in ("AB-0001", "WIDGT-0001", "ABC-0001"):
        assert foreign_part_numbers(
            f"```yaml https://x.test/y.json\nPN: {pn}\nparts: [LMP-0001, {pn}]\n```\n"
        ) == [pn]
    assert foreign_part_numbers("```yaml https://x.test/y.json\nPN: LMP-0001\n```\n") == []


def test_the_order_check_can_fail() -> None:
    assert_in_order("one two three", ("one", "two", "three"))
    with pytest.raises(AssertionError):
        assert_in_order("one two three", ("one", "three", "two"))
    with pytest.raises(AssertionError):
        assert_in_order("one two", ("one", "four"))


def test_the_layout_guide_records_saves_and_builds_the_layout_and_asks_before_it_moves_on(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """The layout is recorded in the files, saved with its save checks and built with its build checks, whose
    `attach.outcome` the guide reads, and the user agrees to it before the move. The save never blocks, so the guide
    reads each result and keeps an `unknown` as its own reason (`version.save`'s descriptor)."""
    text = lead_prose(shipped_guides, "layout")
    assert_in_order(
        text,
        (
            "Create a file that doesn't exist yet with your own editor",
            "List every assumption you made, and every value you changed",
            "Save one version with `version.save`, which runs its save checks",
            "call `flow.guide` to see what each condition of the move out of this stage says",
            "Build the same version with `model.build`",
            "`attach.outcome`",
            "Read the checks of the version's build with `release.prepare`",
            "ask whether the layout is right",
            "Otherwise call `flow.advance` to move on",
        ),
    )
    assert "The user accepts or edits each assumption before the layout is agreed" in text
    assert "The save records them and never blocks" in text
    assert "an `unknown` keeps its own `reason`" in text and "is not a pass" in text
    assert "layout.from_concept" not in text and "skeleton of the bill of materials" not in text


def test_the_layout_guide_declares_fits_and_clearances_and_names_no_margin_rule(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """The prototype's clearance margin (interface margin, project margin, 0.1 mm) has no v8 field or check
    (contracts/project/interfaces.tsp holds `clearance_mm` and `fit` only; checks/fits.py draws them), and a fit is
    declared, never assessed by a save check (design-v8.7 §2, C-20)."""
    text = lead_prose(shipped_guides, "layout")
    assert "margin" not in text and "0.1 mm" not in text
    assert "A fit and a clearance are declared and no save check assesses them" in text
    assert "write a minimum clearance that matters as a requirement" in text


def test_the_parts_guide_dispatches_accepts_saves_and_waits_for_the_attach_before_the_review(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    text = lead_prose(shipped_guides, "parts")
    assert_in_order(
        text,
        (
            "Dispatch the units",
            "Wait for the final report of each unit",
            "Accept a part delivery only when its scratch build passed",
            "Merge only the accepted deliveries",
            "save one integrated version with `version.save`, which runs its save checks",
            "Read `attach.outcome` in the payload",
            "Read the checks of the version's build with `release.prepare`",
            "call `flow.guide` to see what each condition of the move out of this stage says",
            "Start the light review on the same version",
            "Dispatch a `cad-mech-reviewer` and a `cad-dfm-reviewer`, read-only and in parallel",
            "prepare the summary for the user",
            "ask whether the parts are right",
            "Otherwise call `flow.advance` to move on",
        ),
    )
    assert "The version counts as checked only after both reviews have returned" in text
    assert "A report that says background work is still running is partial" in text
    assert "`attached` makes this build the version's build" in text
    assert (
        "`kept` means the version had a whole build already, so this attempt and its checks are discarded"
        in text
    )
    assert "an `unknown` keeps its own `reason` and is no pass" in text
    assert "attached` or `kept`" not in text and "unproved" not in text


def test_the_parts_guide_waits_for_both_light_reviews_and_loops_back_for_an_earlier_change(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """The version counts as checked once both light reviews returned, and a change of an earlier stage goes back
    with `flow.loop_back`; no gate stays pending, since the conditions only warn (design-v8.7 §5 Flow graph)."""
    text = lead_prose(shipped_guides, "parts")
    assert "The version counts as checked only after both reviews have returned" in text
    moving = text[text.index("Show the user the summary before you move on") :]
    assert "When the work of an earlier stage has to change, call `flow.loop_back`" in moving
    assert "stays pending" not in text and "The parts gate runs in three steps" not in text


def test_the_parts_guide_keeps_the_light_review_to_its_scope_and_gives_both_reviewers_one_fragment(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    fragments = rendered_fragments(SHIPPED, shipped_guides, ("parts",))
    assert fragments["parts/cad-mech-reviewer"] == fragments["parts/cad-dfm-reviewer"]
    review = one_line(fragments["parts/cad-mech-reviewer"])
    assert "every torque path and every axial retainer, the anchorage of covers and mounts" in review
    assert "Report every other check as untested" in review
    assert "The final critique reviews them all" in review
    assert "You are read-only: you edit, run and delegate nothing" in review
    lead = lead_prose(shipped_guides, "parts")
    assert "It is not the final critique" in lead


def test_the_detail_guide_records_the_fits_then_saves_and_builds_before_it_asks(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    text = lead_prose(shipped_guides, "detail")
    assert_in_order(
        text,
        (
            "Dispatch one unit for each group",
            "Wait for the final report of each unit",
            "Accept a part delivery only when its scratch build passed",
            "Merge only the accepted deliveries",
            "Record each fit on its interface in `interfaces.toml` with `record.edit`",
            "save one integrated version with `version.save`, which runs its save checks",
            "call `flow.guide` to see what each condition of the move out of this stage says",
            "Build the same version with `model.build`, which runs its build checks",
            "only `attached` means this build is now the version's build",
            "Read the checks of the version's build with `release.prepare`",
            "ask whether the detail is right",
            "Otherwise call `flow.advance` to move on",
        ),
    )
    assert "at most three made parts" in text


def test_the_bom_stage_checks_the_derived_bill_of_materials_and_moves_on_without_asking(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """v8 derives the bill of materials (site concepts/record/layout.md): the guide writes no row and no BOM file, and
    the move out of bom has no condition (flow.toml), so the guide asks the user for nothing."""
    text = lead_prose(shipped_guides, "bom")
    assert_in_order(
        text,
        (
            "Read the record with `record.read`",
            "Check each row against its part record",
            "Change what is wrong with `record.edit`",
            "Save the version with `version.save` and build it with `model.build`",
            "only `attached` means this build is now the version's build",
            "Call `flow.advance` to move to the analysis",
        ),
    )
    assert "Nobody writes a bill of materials" in text and "`report/bom.csv`" in text
    assert "approval" in text and "needs no approval from the user" in text
    assert "assembly.yaml" not in text and "Write each row that changed" not in text
    assert "a supplier alone doesn't make a part orderable" in text
    assert "flow.gate_packet" not in listed_tools(
        rendered_fragments(SHIPPED, shipped_guides, ("bom",))["bom/lead"]
    )


def test_the_layout_and_parts_guides_keep_the_interfaces_open_until_the_user_agrees_to_the_layout(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """v8 has no provisional gate (design-v8.7 §5 Flow graph): the interfaces stay open until the user agrees to
    the layout, and neither guide says a gate lets the parts stage start."""
    layout = lead_prose(shipped_guides, "layout")
    assert "Do not start the parts stage before the layout freezes its interfaces" not in layout
    assert "The interfaces stay open until the user agrees to the layout" in layout
    parts = lead_prose(shipped_guides, "parts")
    assert "frozen layout" not in parts and "frozen interfaces" not in parts
    assert "Its inputs, the interfaces, stay open until the user agrees to the layout" in parts
    assert "provisional" not in layout and "provisional" not in parts


def test_the_bom_guide_changes_a_quantity_through_the_occurrences_and_never_writes_a_row(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """The v3 validator's quantity rule (rules/bom.py, `assembly.yaml`) has no v8 file to apply to: the quantity of a
    part follows from its occurrences and kit lines, so the guide says to change those."""
    text = one_line(lead_prose(shipped_guides, "bom"))
    assert (
        "The quantity of a part follows from its occurrences and from the `kit` lines of the assembly files"
        in text
    )
    assert "change a quantity by changing them, never by writing a row" in text
    assert "Multiply the quantity of each row" not in text and "BOM_ROLES" not in text


@pytest.mark.parametrize("stage_name", ("parts", "detail"))
def test_a_part_unit_reads_the_result_of_a_long_build_with_the_job_result_tool(
    stage_name: str, shipped_guides: dict[str, dict[str, str]]
) -> None:
    """spec 004 FR-049: `jobs.result` returns a finished job's kept result."""
    fragment = rendered_fragments(SHIPPED, shipped_guides, (stage_name,))[f"{stage_name}/cad-part-designer"]
    steps = one_line(fragment).partition(" Tools - ")[0]
    assert "Run a long build as a job, and read its result with `jobs.result` when it ends" in steps
    assert "jobs.result" in listed_tools(fragment)
    assert "jobs.result" in tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))


def test_the_clerk_copies_and_tabulates_and_never_judges(shipped_guides: dict[str, dict[str, str]]) -> None:
    clerk = one_line(rendered_fragments(SHIPPED, shipped_guides, ("bom",))["bom/cad-clerk"])
    assert "You copy, tabulate and summarise, and you do not judge" in clerk
    assert "Never issue a verdict, an approval, a pass or fail call, a finding or a severity" in clerk
    assert "Never change a file of the record" in clerk
    assert "so that the lead cites the evidence and not your summary" in clerk


# A unit changes no shared workflow state and makes no gate decision (the prototype's agent rules). The tools that do
# that are the lead's: a transition, a write of the shared record, a seal and the layout skeleton.
LEAD_ONLY_TOOLS = {
    "flow.transition",
    "layout.from_concept",
    "version.seal",
    "record.add_requirement",
    "record.add_part",
    "record.add_interface",
    "record.add_evidence",
    "record.add_bom_row",
    "record.write_decision",
    "record.edit",
}


def test_no_unit_lists_a_tool_that_writes_the_shared_record_or_moves_the_flow(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    fragments = rendered_fragments(SHIPPED, shipped_guides, COVERED)
    units = {name: text for name, text in fragments.items() if not name.endswith("/lead")}
    assert {"parts/cad-part-designer", "detail/cad-part-designer", "bom/cad-clerk"} <= set(units)
    offenders = {name: sorted(set(listed_tools(text)) & LEAD_ONLY_TOOLS) for name, text in units.items()}
    assert {name: tools for name, tools in offenders.items() if tools} == {}


def test_a_part_unit_edits_its_own_parts_builds_and_hands_back_only_after_the_build(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """`work.init` and `work.deliver` are no v8 tools (bhn-sixqf): a part unit edits only its own part numbers, builds
    with `model.build`, and hands its files back only after the build passed."""
    fragments = rendered_fragments(SHIPPED, shipped_guides, ("parts", "detail"))
    for name in ("parts/cad-part-designer", "detail/cad-part-designer"):
        text = one_line(fragments[name]).partition(" Tools - ")[0]
        assert_in_order(
            text,
            (
                "Edit the source files of your part numbers only",
                "Build the version the brief names with `model.build`",
                "Hand your files back only after the build passed",
                "Send your final report",
            ),
        )
        assert {"work.init", "work.deliver"} & set(listed_tools(fragments[name])) == set()


REGISTRY_FILE = Path(benchhand_contracts.__file__).parent / "tools" / "registry.json"


def served_tools() -> set[str]:
    """The tools a v8 project's MCP server can list: each registry tool that isn't admin and works on the v8 layout."""
    registry = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
    return {
        entry["descriptor"]["name"]
        for entry in registry["tools"]
        if entry["descriptor"]["access"] != "admin" and entry["descriptor"].get("v8_layout") is True
    }


def test_the_ground_steps_start_from_what_the_server_offers(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """bhn-ph5oq F6, F7: the ground guide told the agent to start a warm-up no MCP tool starts, and to read the record
    with a tool that reads one named file. Its warm-up step now says the open starts it and names the tool that
    reports it, its reading step says how to find the files, and each tool its steps name is one the server offers."""
    text = lead_prose(shipped_guides, "ground")
    steps = text.partition("Do not assume")[0]
    named = {
        name for name in re.findall(r"`([a-z]+\.[a-z_]+)`", steps) if not name.endswith((".toml", ".md"))
    }
    assert named and named <= served_tools(), sorted(named - served_tools())
    assert "Start the warm-up" not in text
    assert_in_order(text, ("starts by itself when `project.open` opens the project", "call `env.doctor`"))
    assert_in_order(
        text, ("List the project folder with your own tools", "`record.read`", "`benchhand.toml` first")
    )


def test_the_ground_guide_keeps_the_record_to_the_product_and_its_interfaces(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """bhn-ph5oq F8: in GROUND an agent asked the owner to design-detail the shelf a wall bracket carries. The guide
    says the record covers the product and its interfaces, and gives the use-case questions as a short list."""
    fragment = rendered_fragments(SHIPPED, shipped_guides, ("ground",))["ground/lead"]
    questions = fragment.partition("## Use-case questions")[2].partition("\n## ")[0]
    asked = [line for line in questions.splitlines() if line.startswith("- ")]
    assert 0 < len(asked) <= 8, asked
    assert "The record covers the product being designed and its interfaces" in questions
    assert "never ask the user to design or detail a part they don't want designed." in questions


@pytest.mark.parametrize("tool", ["selection.assess", "flow.impact"])
def test_the_tool_notes_give_no_note_to_a_tool_no_surface_offers(tool: str) -> None:
    """bhn-ygz0f: selection.assess and flow.impact have descriptors but no body, so the registry hides them, and
    tools.md doesn't tell an agent when to use a tool it can't call."""
    assert tool not in tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))


def test_the_record_read_note_says_how_to_read_the_whole_record() -> None:
    """bhn-ph5oq F7: `record.read` takes one path, and no tool reads the whole record, so its note says how."""
    note = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))["record.read"]
    assert "It reads one file at a time" in note
    assert "so list the folder with your own tools first" in note


def test_the_ground_guide_offers_record_list_to_a_host_with_no_tool_to_list_the_folder(
    shipped_guides: dict[str, dict[str, str]],
) -> None:
    """bhn-gwdn1: `record.list` names every file of the record with its sha256, so the ground guide and the
    `record.read` note send an MCP-only host to it before `record.read`."""
    text = lead_prose(shipped_guides, "ground")
    assert_in_order(
        text, ("or call `record.list` when you have none", "`record.read`", "`benchhand.toml` first")
    )
    lead = rendered_fragments(SHIPPED, shipped_guides, ("ground",))["ground/lead"]
    assert "record.list" in listed_tools(lead)
    notes = tool_notes(TOOL_NOTES.read_text(encoding="utf-8"))
    assert (
        "names every file a `version.save` would keep now, in path order, each with the `sha256` of its bytes"
        in notes["record.list"]
    )
    assert "`complete` is then false" in notes["record.list"]
    assert "or with `record.list`" in notes["record.read"]
