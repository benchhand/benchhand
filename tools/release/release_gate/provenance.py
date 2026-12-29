# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provenance rule of a stable tag (docs/release/candidates.md, "Stable releases").

A stable ``vX.Y.Z`` is released only when a candidate ``rc/vX.Y.Z-rc.N`` exists whose tree equals the stable
tag's tree, and a push run of a candidate workflow for that candidate tag, at that commit, finished with success.
A squash merge keeps a tree, so a candidate cut from a release branch's head proves the merged commit too.

The candidate workflows are release.yml, which builds candidates from rc.10 on, and release-candidate.yml, which
built rc.1 to rc.9 and no longer exists. The runs are listed for the repository, not by workflow file, and then
kept by path, so this checker still finds release-candidate.yml's runs. A stable tag on an older candidate's tree
runs that tree's own checker, though, which asks the file-scoped endpoint; whether that endpoint still answers once
the file is gone is not verified, and if it doesn't, the promotion is refused, never wrongly allowed.

A release.yml run proves its candidate only when its ``pypi`` job succeeded too: the run's other jobs can all
pass while that one is skipped, still waits for the owner's approval of its deployment, or was rejected, and a
candidate that never reached PyPI proves nothing. A release-candidate.yml run had no such job, so its own
conclusion is the proof.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence

from .tags import RC_TAG, STABLE, parse_tag

RELEASE_WORKFLOW = ".github/workflows/release.yml"
CANDIDATE_WORKFLOWS = (RELEASE_WORKFLOW, ".github/workflows/release-candidate.yml")
"""The workflow files whose push runs on a candidate tag prove it: release.yml now, release-candidate.yml for the
candidates it built before release.yml took candidate tags over."""
PYPI_JOB = "pypi"
"""The name the jobs API gives release.yml's PyPI upload job: its id, as it sets no `name:`
(tests/test_release_provenance.py reads release.yml to check it)."""
PER_PAGE = 100
MAX_PAGES = 10

Runner = Callable[[Sequence[str]], str]


def run_command(argv: Sequence[str]) -> str:
    """Run `argv` and return its output; a non-zero exit raises RuntimeError."""
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=120)
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(argv)} failed: {done.stderr.strip()}")
    return done.stdout


def _run_proves(run: dict, candidate: str, sha: str, repo: str, runner: Runner) -> bool:
    """A run proves a candidate only when it is a candidate workflow's push run of that tag at that commit. release.yml
    runs on stable tags too, so the run's ref must be a candidate tag: a stable tag's run never proves. A release.yml
    run also needs its pypi job to have succeeded (_pypi_succeeded)."""
    passed = (
        run.get("conclusion") == "success"
        and run.get("status") == "completed"
        and run.get("event") == "push"
        and run.get("head_sha") == sha
        and run.get("head_branch") == candidate
        and RC_TAG.fullmatch(str(run.get("head_branch"))) is not None
        and run.get("path") in CANDIDATE_WORKFLOWS
    )
    if not passed or run.get("path") != RELEASE_WORKFLOW:
        return passed
    return _pypi_succeeded(repo, run, runner)


def _pages(url: str, key: str, runner: Runner, what: str) -> list[dict]:
    """Every item of the `key` list of a paginated `url`, which must end with `&page=`. Raises ValueError when there
    are more pages than it reads or a page isn't what the API returns."""
    items: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        paged = f"{url}{page}"
        try:
            data = json.loads(runner(["gh", "api", paged]))
        except json.JSONDecodeError as err:
            raise ValueError(f"{paged}: output is not JSON ({err.msg})") from err
        batch = data.get(key) if isinstance(data, dict) else None
        if not isinstance(batch, list) or not all(isinstance(item, dict) for item in batch):
            raise ValueError(f"{paged}: no {key} list")
        items += batch
        if len(batch) < PER_PAGE:
            return items
    raise ValueError(f"more than {MAX_PAGES * PER_PAGE} {what}; refusing to guess")


def candidate_runs(repo: str, sha: str, runner: Runner) -> list[dict]:
    """Every completed push run at `sha`, of any workflow, page by page; _run_proves keeps the candidate workflows'.
    Raises ValueError when there are more pages than it reads or a page isn't what the API returns."""
    url = f"repos/{repo}/actions/runs?head_sha={sha}&event=push&status=completed&per_page={PER_PAGE}&page="
    return _pages(url, "workflow_runs", runner, f"candidate runs at {sha}")


def _pypi_succeeded(repo: str, run: dict, runner: Runner) -> bool:
    """Whether the latest attempt of `run` has exactly one job named PYPI_JOB and it succeeded. Raises ValueError
    when the run has no id, the jobs can't be read, a job has no name, or more than one job has that name."""
    run_id = run.get("id")
    if not isinstance(run_id, int) or isinstance(run_id, bool):
        raise ValueError(f"a {RELEASE_WORKFLOW} run of {run.get('head_branch')} has no run id: {run_id!r}")
    url = f"repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page={PER_PAGE}&page="
    jobs = _pages(url, "jobs", runner, f"jobs in run {run_id}")
    # A job without a string name could be a second pypi job, so uniqueness can't be established past it.
    unnamed = [job for job in jobs if not isinstance(job.get("name"), str)]
    if unnamed:
        raise ValueError(f"run {run_id} has a job with no name; refusing to guess")
    named = [job for job in jobs if job["name"] == PYPI_JOB]
    if len(named) > 1:
        raise ValueError(f"run {run_id} has more than one {PYPI_JOB} job; refusing to guess")
    return len(named) == 1 and named[0].get("conclusion") == "success"


def candidate_workflow_names() -> str:
    """The candidate workflows' file names, as a message names them."""
    return " or ".join(path.rsplit("/", 1)[1] for path in CANDIDATE_WORKFLOWS)


def _rev(runner: Runner, ref: str) -> str:
    return runner(["git", "rev-parse", "--verify", "--quiet", ref]).strip()


def check_stable(tag: str, repo: str, event_sha: str, runner: Runner = run_command) -> str:
    """The candidate tag that proves `tag`, or raise ValueError naming each candidate's miss.

    `event_sha` is the commit the workflow runs on. The tag must still point at it, so a tag moved after the
    event can't borrow this check.
    """
    release = parse_tag(tag)
    if release.kind != STABLE:
        raise ValueError(f"not a stable tag (expected vX.Y.Z): {tag}")
    stable_commit = _rev(runner, f"refs/tags/{tag}^{{commit}}")
    if stable_commit != event_sha:
        raise ValueError(f"{tag} points at {stable_commit}, not the workflow commit {event_sha}")
    stable_tree = _rev(runner, f"refs/tags/{tag}^{{tree}}")
    listed = runner(["git", "tag", "--list", f"rc/v{release.base}-rc.*"]).split()
    found = [name for name in listed if RC_TAG.fullmatch(name)]
    if not found:
        raise ValueError(f"no candidate tag rc/v{release.base}-rc.N exists")
    # Newest first, so the message leads with the closest miss.
    found.sort(key=lambda name: parse_tag(name).candidate or 0, reverse=True)
    problems: list[str] = []
    for candidate in found:
        if _rev(runner, f"refs/tags/{candidate}^{{tree}}") != stable_tree:
            problems.append(f"{candidate}: its tree differs from {tag}")
            continue
        sha = _rev(runner, f"refs/tags/{candidate}^{{commit}}")
        if any(_run_proves(run, candidate, sha, repo, runner) for run in candidate_runs(repo, sha, runner)):
            return candidate
        problems.append(
            f"{candidate}: no successful {candidate_workflow_names()} push run of that tag at {sha}"
            f" (a {RELEASE_WORKFLOW.rsplit('/', 1)[1]} run also needs its {PYPI_JOB} job to have succeeded)"
        )
    raise ValueError("no passed candidate has the stable tag's tree: " + "; ".join(problems))


# --- the tag at publication --------------------------------------------------------------------------------

# An annotated tag may point at another tag object; past this many the answer is refused, not followed.
MAX_TAG_DEPTH = 5


def _api_object(url: str, runner: Runner) -> dict:
    try:
        data = json.loads(runner(["gh", "api", url]))
    except json.JSONDecodeError as err:
        raise ValueError(f"{url}: output is not JSON ({err.msg})") from err
    if not isinstance(data, dict):
        raise ValueError(f"{url}: expected a JSON object")
    return data


def _target(data: dict, url: str) -> tuple[str, str]:
    """The type and sha of the object a ref or a tag object points at."""
    target = data.get("object")
    if not isinstance(target, dict) or not isinstance(target.get("sha"), str) or not target["sha"]:
        raise ValueError(f"{url}: no object sha")
    return str(target.get("type")), target["sha"]


def tag_commit(tag: str, repo: str, runner: Runner = run_command) -> str:
    """The commit `tag` points at now, as the API reports it, an annotated tag followed to its commit.

    Asked of the API rather than a checkout, so a tag moved after the checkout is seen. Raises ValueError when
    the tag is not a release tag or the answer is not that tag's ref, and RuntimeError when `gh` fails.
    """
    parse_tag(tag)
    url = f"repos/{repo}/git/ref/tags/{tag}"
    data = _api_object(url, runner)
    if data.get("ref") != f"refs/tags/{tag}":
        raise ValueError(f"{url}: not the ref refs/tags/{tag}")
    for _ in range(MAX_TAG_DEPTH):
        kind, sha = _target(data, url)
        if kind == "commit":
            return sha
        if kind != "tag":
            raise ValueError(f"{tag} points at a {kind}, not a commit")
        url = f"repos/{repo}/git/tags/{sha}"
        data = _api_object(url, runner)
    raise ValueError(f"{tag}: more than {MAX_TAG_DEPTH} nested tag objects; refusing to guess")


def check_tag_target(tag: str, repo: str, sha: str, runner: Runner = run_command) -> None:
    """Raise ValueError unless `tag` still points at `sha`, the commit the release run validated and built."""
    now = tag_commit(tag, repo, runner)
    if now != sha:
        raise ValueError(f"{tag} now points at {now}, not the validated commit {sha}; nothing is published")
