# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provenance rule of a stable tag (tools/release/release_gate/provenance.py), and the workflows it looks up."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
import yaml
from release_gate import provenance
from release_gate.provenance import CANDIDATE_WORKFLOWS, check_stable

ROOT = Path(__file__).resolve().parents[1]
REPO = "benchhand/benchhand"
STABLE_SHA, RC1_SHA, RC2_SHA = "a" * 40, "b" * 40, "c" * 40
RUN_ID = 101
PYPI_PASSED = [{"name": "build", "conclusion": "success"}, {"name": "pypi", "conclusion": "success"}]


def passed_run(tag: str, sha: str, **changes: object) -> dict:
    run = {
        "id": RUN_ID,
        "conclusion": "success",
        "status": "completed",
        "event": "push",
        "head_sha": sha,
        "head_branch": tag,
        "path": CANDIDATE_WORKFLOWS[0],
    }
    return run | changes


class Repo:
    """git and gh answers for a stable tag v0.3.0 and two candidates of it. `jobs` answers a run's jobs by its id:
    a list, a raw text, or a RuntimeError to raise; every page gets the same answer. `one_page_of_runs` answers the
    runs list on its first page only."""

    def __init__(
        self,
        *,
        rc2_tree: str = "tree-stable",
        runs: dict[str, list[dict]] | None = None,
        jobs: dict[int, object] | None = None,
        one_page_of_runs: bool = False,
    ) -> None:
        self.refs = {
            "refs/tags/v0.3.0^{commit}": STABLE_SHA,
            "refs/tags/v0.3.0^{tree}": "tree-stable",
            "refs/tags/rc/v0.3.0-rc.1^{commit}": RC1_SHA,
            "refs/tags/rc/v0.3.0-rc.1^{tree}": "tree-old",
            "refs/tags/rc/v0.3.0-rc.2^{commit}": RC2_SHA,
            "refs/tags/rc/v0.3.0-rc.2^{tree}": rc2_tree,
        }
        self.tags = ["rc/v0.3.0-rc.1", "rc/v0.3.0-rc.2", "rc/v0.3.0-rc.x"]
        self.runs = runs if runs is not None else {RC2_SHA: [passed_run("rc/v0.3.0-rc.2", RC2_SHA)]}
        self.jobs = jobs if jobs is not None else {RUN_ID: PYPI_PASSED}
        self.one_page_of_runs = one_page_of_runs
        self.asked: list[str] = []

    def __call__(self, argv: Sequence[str]) -> str:
        if argv[:2] == ["git", "rev-parse"]:
            return self.refs[argv[-1]] + "\n"
        if argv[:2] == ["git", "tag"]:
            return "\n".join(self.tags) + "\n"
        if argv[:2] == ["gh", "api"]:
            url = argv[2]
            self.asked.append(url)
            if "/jobs?" in url:
                return self.answer_jobs(url)
            # The repository's runs, not one workflow file's: release-candidate.yml no longer exists.
            assert url.startswith(f"repos/{REPO}/actions/runs?"), url
            assert "&event=push&status=completed&" in url, url
            sha = url.split("head_sha=")[1].split("&")[0]
            if self.one_page_of_runs and not url.endswith("&page=1"):
                return json.dumps({"workflow_runs": []})
            return json.dumps({"workflow_runs": self.runs.get(sha, [])})
        raise AssertionError(argv)

    def answer_jobs(self, url: str) -> str:
        # The latest attempt's jobs of one run.
        assert url.startswith(f"repos/{REPO}/actions/runs/"), url
        assert "/jobs?filter=latest&per_page=" in url, url
        answer = self.jobs[int(url.split("/runs/")[1].split("/")[0])]
        if isinstance(answer, RuntimeError):
            raise answer
        return answer if isinstance(answer, str) else json.dumps({"jobs": answer})

    def jobs_asked(self) -> list[str]:
        return [url for url in self.asked if "/jobs?" in url]


def test_a_stable_tag_is_proved_by_a_passed_candidate_with_its_tree() -> None:
    assert check_stable("v0.3.0", REPO, STABLE_SHA, Repo()) == "rc/v0.3.0-rc.2"


def test_a_candidate_with_another_tree_proves_nothing() -> None:
    with pytest.raises(ValueError) as refused:
        check_stable("v0.3.0", REPO, STABLE_SHA, Repo(rc2_tree="tree-other"))
    assert str(refused.value) == (
        "no passed candidate has the stable tag's tree: rc/v0.3.0-rc.2: its tree differs from v0.3.0; "
        "rc/v0.3.0-rc.1: its tree differs from v0.3.0"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"conclusion": "failure"},
        {"status": "in_progress"},
        {"event": "workflow_dispatch"},
        {"head_branch": "main"},
        {"head_sha": RC1_SHA},
        {"path": ".github/workflows/ci.yml"},
    ],
)
def test_only_the_candidate_workflows_passed_push_run_of_that_tag_counts(change: dict) -> None:
    runs = {RC2_SHA: [passed_run("rc/v0.3.0-rc.2", RC2_SHA, **change)]}
    with pytest.raises(
        ValueError, match="rc/v0.3.0-rc.2: no successful release.yml or release-candidate.yml push run"
    ):
        check_stable("v0.3.0", REPO, STABLE_SHA, Repo(runs=runs))


def test_a_tag_moved_after_the_event_is_refused() -> None:
    with pytest.raises(ValueError, match="points at a+, not the workflow commit d+"):
        check_stable("v0.3.0", REPO, "d" * 40, Repo())


def test_a_stable_tag_without_a_candidate_is_refused() -> None:
    repo = Repo()
    repo.tags = []
    with pytest.raises(ValueError, match=r"no candidate tag rc/v0.3.0-rc.N exists"):
        check_stable("v0.3.0", REPO, STABLE_SHA, repo)


def test_a_candidate_tag_is_not_promoted() -> None:
    with pytest.raises(ValueError, match="not a stable tag"):
        check_stable("rc/v0.3.0-rc.2", REPO, RC2_SHA, Repo())


def test_more_runs_than_it_reads_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provenance, "PER_PAGE", 1)
    monkeypatch.setattr(provenance, "MAX_PAGES", 2)
    runs = {RC2_SHA: [passed_run("rc/v0.3.0-rc.2", RC2_SHA, conclusion="failure")]}
    with pytest.raises(ValueError, match="more than 2 candidate runs"):
        check_stable("v0.3.0", REPO, STABLE_SHA, Repo(runs=runs))


def test_the_candidate_workflow_runs_on_the_tags_the_rule_looks_up() -> None:
    # release.yml builds the candidates now; release-candidate.yml, which built rc.1 to rc.9, is gone, and the rule
    # still accepts its runs.
    workflow = yaml.safe_load((ROOT / CANDIDATE_WORKFLOWS[0]).read_text(encoding="utf-8"))
    # PyYAML reads the `on:` key as True.
    assert "rc/v[0-9]*" in workflow[True]["push"]["tags"]
    assert not (ROOT / CANDIDATE_WORKFLOWS[1]).exists()


# --- the tag at publication ---

TAG_OBJECT = "e" * 40


class Api:
    """`gh api` answers for the git refs and tag objects; an unknown url fails as gh does."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.asked: list[str] = []

    def __call__(self, argv: Sequence[str]) -> str:
        assert argv[:2] == ["gh", "api"]
        self.asked.append(argv[2])
        if argv[2] not in self.answers:
            raise RuntimeError(f"gh api {argv[2]} failed: HTTP 404")
        answer = self.answers[argv[2]]
        return answer if isinstance(answer, str) else json.dumps(answer)


def ref(tag: str, kind: str, sha: str) -> dict:
    return {"ref": f"refs/tags/{tag}", "object": {"type": kind, "sha": sha}}


REF = f"repos/{REPO}/git/ref/tags/rc/v0.3.0-rc.2"


def test_a_lightweight_tag_resolves_to_its_commit() -> None:
    api = Api({REF: ref("rc/v0.3.0-rc.2", "commit", RC2_SHA)})
    assert provenance.tag_commit("rc/v0.3.0-rc.2", REPO, api) == RC2_SHA
    provenance.check_tag_target("rc/v0.3.0-rc.2", REPO, RC2_SHA, api)


def test_an_annotated_tag_is_followed_to_its_commit() -> None:
    api = Api(
        {
            REF: ref("rc/v0.3.0-rc.2", "tag", TAG_OBJECT),
            f"repos/{REPO}/git/tags/{TAG_OBJECT}": {"object": {"type": "commit", "sha": RC2_SHA}},
        }
    )
    assert provenance.tag_commit("rc/v0.3.0-rc.2", REPO, api) == RC2_SHA


def test_a_tag_moved_after_validation_is_refused() -> None:
    api = Api({REF: ref("rc/v0.3.0-rc.2", "commit", RC1_SHA)})
    with pytest.raises(ValueError, match=f"now points at {RC1_SHA}, not the validated commit {RC2_SHA}"):
        provenance.check_tag_target("rc/v0.3.0-rc.2", REPO, RC2_SHA, api)


@pytest.mark.parametrize(
    ("answers", "error", "reason"),
    [
        ({}, RuntimeError, "HTTP 404"),
        ({REF: ""}, ValueError, "not JSON"),
        ({REF: []}, ValueError, "expected a JSON object"),
        (
            {REF: ref("rc/v0.3.0-rc.2x", "commit", RC2_SHA)},
            ValueError,
            "not the ref refs/tags/rc/v0.3.0-rc.2",
        ),
        ({REF: {"ref": "refs/tags/rc/v0.3.0-rc.2"}}, ValueError, "no object sha"),
        ({REF: ref("rc/v0.3.0-rc.2", "tree", RC2_SHA)}, ValueError, "points at a tree, not a commit"),
        (
            {
                REF: ref("rc/v0.3.0-rc.2", "tag", TAG_OBJECT),
                f"repos/{REPO}/git/tags/{TAG_OBJECT}": {"object": {"type": "tag", "sha": TAG_OBJECT}},
            },
            ValueError,
            "nested tag objects",
        ),
    ],
)
def test_an_answer_that_is_not_the_tags_commit_is_refused(
    answers: dict[str, object], error: type[Exception], reason: str
) -> None:
    with pytest.raises(error, match=reason):
        provenance.check_tag_target("rc/v0.3.0-rc.2", REPO, RC2_SHA, Api(answers))


def test_only_a_release_tag_is_looked_up() -> None:
    api = Api({})
    with pytest.raises(ValueError, match="neither"):
        provenance.tag_commit("rc/v0.3.0-rc.2/../../x", REPO, api)
    assert api.asked == []


# --- which runs prove a candidate: release.yml's from rc.10 on, release-candidate.yml's before ---


def candidate_run(path: str, **changes: object) -> dict:
    return passed_run("rc/v0.3.0-rc.2", RC2_SHA, path=path) | changes


@pytest.mark.parametrize(
    "path",
    [".github/workflows/release-candidate.yml", ".github/workflows/release.yml"],
    ids=["rc1-9", "rc10-on"],
)
def test_a_passed_candidate_push_run_of_either_release_workflow_proves_the_stable_tag(path: str) -> None:
    runs = {RC2_SHA: [candidate_run(path)]}
    assert check_stable("v0.3.0", REPO, STABLE_SHA, Repo(runs=runs)) == "rc/v0.3.0-rc.2"


@pytest.mark.parametrize(
    "run",
    [
        candidate_run(".github/workflows/release.yml", head_branch="v0.3.0"),
        candidate_run(".github/workflows/codspeed.yml"),
        candidate_run(".github/workflows/release.yml", conclusion="failure"),
        candidate_run(".github/workflows/release-candidate.yml", conclusion="failure"),
        candidate_run(".github/workflows/release.yml", status="in_progress", conclusion=None),
    ],
    ids=["stable-tag-run", "other-workflow", "failed", "failed-rc1-9", "incomplete"],
)
def test_a_stable_tag_run_another_workflow_or_a_run_that_did_not_pass_proves_nothing(run: dict) -> None:
    with pytest.raises(ValueError, match=r"rc/v0.3.0-rc.2: no successful .* push run of that tag"):
        check_stable("v0.3.0", REPO, STABLE_SHA, Repo(runs={RC2_SHA: [run]}))


# --- a release.yml run proves only when its pypi job succeeded ---


def release_yml_run(**changes: object) -> dict:
    return candidate_run(".github/workflows/release.yml", **changes)


def test_a_release_yml_candidate_run_proves_when_its_pypi_job_succeeded() -> None:
    repo = Repo(runs={RC2_SHA: [release_yml_run()]}, jobs={RUN_ID: PYPI_PASSED})
    assert check_stable("v0.3.0", REPO, STABLE_SHA, repo) == "rc/v0.3.0-rc.2"
    assert repo.jobs_asked() == [f"repos/{REPO}/actions/runs/{RUN_ID}/jobs?filter=latest&per_page=100&page=1"]


@pytest.mark.parametrize(
    "pypi",
    [
        [{"name": "pypi", "conclusion": "skipped"}],
        [{"name": "pypi", "conclusion": "failure"}],
        [{"name": "pypi", "conclusion": None}],
        [{"name": "build", "conclusion": "success"}],
    ],
    ids=["skipped", "failed", "not-finished", "absent"],
)
def test_a_green_release_yml_run_whose_pypi_job_did_not_succeed_proves_nothing(pypi: list[dict]) -> None:
    # A pending, rejected or timed-out PyPI deployment, or a run that skipped every job, never promotes.
    repo = Repo(runs={RC2_SHA: [release_yml_run()]}, jobs={RUN_ID: pypi})
    with pytest.raises(ValueError, match="rc/v0.3.0-rc.2: no successful .* push run of that tag"):
        check_stable("v0.3.0", REPO, STABLE_SHA, repo)


@pytest.mark.parametrize(
    ("answer", "error", "reason"),
    [
        (RuntimeError("gh api failed: HTTP 502"), RuntimeError, "HTTP 502"),
        ("{", ValueError, "not JSON"),
        ('{"total_count": 1}', ValueError, "no jobs list"),
        (
            [{"name": "pypi", "conclusion": "success"}, {"name": "pypi", "conclusion": "success"}],
            ValueError,
            "more than one pypi job",
        ),
        (
            [{"name": "pypi", "conclusion": "success"}, {"conclusion": "success"}],
            ValueError,
            "a job with no name",
        ),
        ([{"name": "pypi", "conclusion": "success"}, {"name": 7}], ValueError, "a job with no name"),
    ],
    ids=[
        "request-failed",
        "not-json",
        "no-jobs-list",
        "two-pypi-jobs",
        "a-job-without-a-name",
        "a-non-string-name",
    ],
)
def test_an_unreadable_jobs_answer_is_refused(answer: object, error: type[Exception], reason: str) -> None:
    repo = Repo(runs={RC2_SHA: [release_yml_run()]}, jobs={RUN_ID: answer})
    with pytest.raises(error, match=reason):
        check_stable("v0.3.0", REPO, STABLE_SHA, repo)


def test_a_release_yml_run_without_an_id_is_refused() -> None:
    repo = Repo(runs={RC2_SHA: [release_yml_run(id=None)]})
    with pytest.raises(ValueError, match="no run id"):
        check_stable("v0.3.0", REPO, STABLE_SHA, repo)


def test_more_jobs_than_it_reads_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provenance, "PER_PAGE", 1)
    monkeypatch.setattr(provenance, "MAX_PAGES", 2)
    repo = Repo(
        runs={RC2_SHA: [release_yml_run()]},
        jobs={RUN_ID: [{"name": "build", "conclusion": "success"}]},
        one_page_of_runs=True,
    )
    with pytest.raises(ValueError, match="more than 2 jobs in run 101"):
        check_stable("v0.3.0", REPO, STABLE_SHA, repo)


def test_a_historic_release_candidate_yml_run_proves_without_a_jobs_lookup() -> None:
    repo = Repo(runs={RC2_SHA: [candidate_run(".github/workflows/release-candidate.yml")]}, jobs={})
    assert check_stable("v0.3.0", REPO, STABLE_SHA, repo) == "rc/v0.3.0-rc.2"
    assert repo.jobs_asked() == []


def test_the_pypi_job_the_rule_reads_is_the_release_workflows_upload_job() -> None:
    # The jobs API names a job by its `name:`, or by its id when it sets none.
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    named = {job.get("name", job_id): job for job_id, job in workflow["jobs"].items()}
    upload = named[provenance.PYPI_JOB]
    assert any("pypa/gh-action-pypi-publish" in str(item.get("uses", "")) for item in upload["steps"])
