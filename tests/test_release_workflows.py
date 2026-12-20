# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Properties of the release workflows that no unit test can run (docs/release/candidates.md).

Each test reads the workflow YAML, or runs one of its scripts, and checks one rule the release depends on:
- a stable tag creates no release (stable publication is bead bhn-bn3w.1);
- every asset goes on the draft once and is never replaced after publication;
- every job works on the push event's commit, which the tag must point at when validate runs and still point at
  when the release is created and published;
- the release is looked up by its tag once, to adopt release-please's draft (a tag with none fails the job; the job
  never creates a release), then filled and published by its id;
- it is published as a prerelease only while its assets are the uploaded bytes, and checked again after;
- each token reaches only the steps that need it.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
SHA = "${{ needs.validate.outputs.sha }}"
RELEASE_ID = "${{ steps.draft.outputs.id }}"


def workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def steps(job: dict) -> list[dict]:
    return job.get("steps", [])


def checkouts(job: dict) -> list[dict]:
    return [step for step in steps(job) if str(step.get("uses", "")).startswith("actions/checkout@")]


def script(job: dict) -> str:
    return "\n".join(str(step.get("run", "")) for step in steps(job))


def step(job: dict, step_id: str) -> dict:
    return next(s for s in steps(job) if s.get("id") == step_id)


def lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()]


def run_step(run: str, env: dict[str, str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run a step's script with bash, as the runner does, from the repository root."""
    output = tmp_path / "github-output"
    output.touch()
    return subprocess.run(
        ["bash", "-c", run],
        cwd=ROOT,
        env={**os.environ, **env, "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        check=False,
    )


CANDIDATE = workflow("release-candidate.yml")
JOBS = CANDIDATE["jobs"]
RELEASE = JOBS["release"]
TAG_TARGET = 'python3 -m release_gate check-tag-target "${TAG}" --repo "${GH_REPO}" --sha "${SHA}"'
BY_ID = '"repos/${GH_REPO}/releases/${RELEASE_ID}"'


# --- a stable tag creates no release ---


def parse_tag(event: str, tag: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    parse = step(JOBS["validate"], "tag")
    env = {"EVENT": event, "PUSHED": tag, "GIVEN": tag, "PYTHONPATH": parse["env"]["PYTHONPATH"]}
    return run_step(parse["run"], env, tmp_path)


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_validate_refuses_a_stable_tag_and_names_the_bead_that_tracks_it(event: str, tmp_path: Path) -> None:
    done = parse_tag(event, "v0.3.0", tmp_path)
    assert done.returncode != 0
    assert "bhn-bn3w.1" in done.stdout + done.stderr
    # No output, so no later job sees a kind, a version or a publish flag.
    assert (tmp_path / "github-output").read_text(encoding="utf-8") == ""


def test_validate_passes_a_candidate_tag(tmp_path: Path) -> None:
    done = parse_tag("push", "rc/v0.3.0-rc.1", tmp_path)
    assert done.returncode == 0, done.stderr
    outputs = (tmp_path / "github-output").read_text(encoding="utf-8").split()
    assert {"kind=rc", "version=0.3.0rc1", "prerelease=true", "publish=true"} <= set(outputs)


def test_no_release_step_can_run_for_a_stable_tag() -> None:
    # Only the release job touches a release, and it needs validate's kind to be a candidate's.
    touching = {
        name for name, job in JOBS.items() if "gh release" in script(job) or "/releases" in script(job)
    }
    assert touching == {"release"}
    assert "validate" in RELEASE["needs"]
    assert RELEASE["if"] == "needs.validate.outputs.publish == 'true' && needs.validate.outputs.kind == 'rc'"
    # No job is left that runs for a stable tag.
    text = (WORKFLOWS / "release-candidate.yml").read_text(encoding="utf-8")
    assert "'stable'" not in text
    assert "provenance" not in JOBS


def test_the_release_job_checks_the_tag_is_a_candidates_before_its_first_lookup() -> None:
    draft = lines(step(RELEASE, "draft")["run"])
    kind = next(i for i, line in enumerate(draft) if "python3 -m release_gate tag" in line)
    first_lookup = next(i for i, line in enumerate(draft) if "check-tag-target" in line or "gh " in line)
    assert kind < first_lookup
    assert 'if [ "${kind}" != rc ]; then' in draft


def test_no_workflow_publishes_a_stable_draft() -> None:
    assert not (WORKFLOWS / "release-publish.yml").exists()
    publishing = {p.name for p in WORKFLOWS.glob("*.yml") if "draft=false" in p.read_text(encoding="utf-8")}
    assert publishing == {"release-candidate.yml"}
    # release-docs.yml runs on a release event and a tag push only; nothing calls it.
    assert "workflow_call" not in workflow("release-docs.yml")[True]


# --- every asset goes on the draft, once ---


def test_no_release_workflow_writes_a_release_by_its_tag_or_replaces_an_asset() -> None:
    for path in WORKFLOWS.glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "--clobber" not in text, path.name
        for command in ("gh release create", "gh release edit", "gh release upload", "gh release delete"):
            assert command not in text, f"{path.name}: {command}"


def test_the_release_docs_workflow_only_reads_the_release() -> None:
    docs = workflow("release-docs.yml")["jobs"]
    for name, job in docs.items():
        permissions = job.get("permissions", {})
        assert permissions.get("contents", "read") == "read", name
    assert "gh release download" in script(docs["schemas"])
    assert "sha256sum --check SCHEMAS-SHA256SUMS" in script(docs["schemas"])


def test_the_draft_carries_the_schemas_under_their_own_checksum_manifest() -> None:
    build, release = script(JOBS["build"]), script(RELEASE)
    assert "> SCHEMAS-SHA256SUMS" in build and "benchhand-schemas-v${VERSION}.tar.gz" in build
    # SHA256SUMS lists the wheels and sdists only; the schema manifest is written once, by the build.
    assert "(cd dist && sha256sum -- * > SHA256SUMS" in release
    assert "> SCHEMAS-SHA256SUMS" not in release
    assert "for file in dist/* release-schemas/*; do" in step(RELEASE, "assets")["run"]
    downloads = [s["with"]["name"] for s in steps(RELEASE) if "download-artifact" in s.get("uses", "")]
    assert downloads == ["release-dist", "release-schemas"]


def test_the_release_is_created_filled_checked_and_published_in_that_order() -> None:
    ids = [s.get("id") for s in steps(RELEASE) if s.get("id")]
    assert ids == ["draft", "assets", "rulesets", "publish"]
    # The publish step compares the release's assets with the files it uploaded.
    publish = step(RELEASE, "publish")["run"]
    assert '"repos/${GH_REPO}/releases/${RELEASE_ID}/assets"' in publish
    assert publish.index("/assets") < publish.index("-X PATCH")


# --- the validated commit ---


def test_validate_outputs_the_events_commit_for_the_release_jobs_api_calls() -> None:
    assert JOBS["validate"]["outputs"]["sha"] == "${{ github.sha }}"


def test_validate_asks_the_api_that_the_tag_points_at_the_events_commit() -> None:
    validate = steps(JOBS["validate"])
    tag = next(i for i, s in enumerate(validate) if s.get("id") == "tag")
    target = next(i for i, s in enumerate(validate) if "check-tag-target" in str(s.get("run", "")))
    found = validate[target]
    assert tag < target
    assert found["if"] == "github.event_name == 'push'"
    assert found["run"] == TAG_TARGET.replace('"${SHA}"', '"${GITHUB_SHA}"')
    assert found["env"]["TAG"] == "${{ steps.tag.outputs.tag }}"
    assert found["env"]["GH_TOKEN"] == "${{ github.token }}"
    main = next(s for s in validate if "merge-base --is-ancestor" in str(s.get("run", "")))
    assert 'git merge-base --is-ancestor "${GITHUB_SHA}" refs/remotes/origin/main' in main["run"]


def test_the_on_main_check_runs_before_any_checked_out_code_or_token() -> None:
    validate = steps(JOBS["validate"])
    main = next(i for i, s in enumerate(validate) if "merge-base --is-ancestor" in str(s.get("run", "")))
    assert validate[main]["if"] == "github.event_name == 'push'"
    for i, step in enumerate(validate):
        if "python3 -m release_gate" in str(step.get("run", "")):
            assert main < i, step.get("name")
        if "GH_TOKEN" in step.get("env", {}):
            assert main < i, step.get("name")


# The tagged-commit check in a scratch repository: refs/remotes/origin/main and an unrelated branch, each one commit
# on top of a shared root.
def on_main_repo(tmp_path: Path, with_origin_main: bool = True) -> dict[str, str]:
    def git(*args: str) -> str:
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        done = subprocess.run(
            ["git", "-C", str(tmp_path), *args], env=env, capture_output=True, text=True, check=True
        )
        return done.stdout.strip()

    git("init", "-q", "-b", "root")
    commit = ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m")
    git(*commit, "root")
    shas = {}
    for branch in ("main", "other"):
        git("checkout", "-q", "-b", branch, "root")
        git(*commit, branch)
        shas[branch] = git("rev-parse", "HEAD")
    if with_origin_main:
        git("update-ref", "refs/remotes/origin/main", shas["main"])
    return shas


def tag_in(tmp_path: Path, name: str, sha: str) -> None:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "-C", str(tmp_path), "tag", name, sha], env=env, check=True)


def on_main(tmp_path: Path, sha: str) -> subprocess.CompletedProcess[str]:
    check = next(s for s in steps(JOBS["validate"]) if "merge-base --is-ancestor" in str(s.get("run", "")))
    return subprocess.run(
        ["bash", "-c", check["run"]],
        cwd=tmp_path,
        env={**os.environ, "GITHUB_SHA": sha},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_on_main_check_accepts_main_and_refuses_a_commit_off_it(tmp_path: Path) -> None:
    shas = on_main_repo(tmp_path)
    assert on_main(tmp_path, shas["main"]).returncode == 0
    refused = on_main(tmp_path, shas["other"])
    assert refused.returncode == 1
    assert "is not on main" in refused.stdout


def test_the_on_main_check_refuses_when_origin_main_is_absent(tmp_path: Path) -> None:
    shas = on_main_repo(tmp_path, with_origin_main=False)
    assert on_main(tmp_path, shas["main"]).returncode != 0


def test_the_on_main_check_reads_the_remote_branch_not_a_tag_named_origin_main(tmp_path: Path) -> None:
    # `origin/main` resolves to a tag of that name before a remote-tracking branch; the check must not.
    shas = on_main_repo(tmp_path)
    tag_in(tmp_path, "origin/main", shas["other"])
    assert on_main(tmp_path, shas["other"]).returncode == 1
    assert on_main(tmp_path, shas["main"]).returncode == 0


# The workflows a candidate run checks out code in: release-candidate.yml and the two it calls.
CANDIDATE_RUN = ["release-candidate.yml", "ci.yml", "release-gate.yml"]


@pytest.mark.parametrize("name", CANDIDATE_RUN)
def test_no_checkout_takes_its_commit_from_an_input_or_a_job_output(name: str) -> None:
    # CodeQL counts a ref from an input or an output as untrusted; the default ref is the event's github.sha.
    for job_name, job in workflow(name)["jobs"].items():
        for checkout in checkouts(job):
            assert "ref" not in checkout.get("with", {}), f"{name} {job_name}"
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    for line in lines(text):
        if line.startswith("ref:"):
            assert "inputs." not in line and "outputs." not in line, f"{name}: {line}"


@pytest.mark.parametrize("name", ["ci.yml", "release-gate.yml"])
def test_a_called_workflow_takes_no_commit_input(name: str) -> None:
    # PyYAML reads the `on:` key as True.
    call = workflow(name)[True]["workflow_call"] or {}
    assert "sha" not in call.get("inputs", {})


def test_the_ci_call_grants_every_permission_a_job_of_ci_asks_for() -> None:
    # GitHub checks a called workflow's grants before any job starts, so a job that never runs on a tag push (the
    # nightly check, a selector's merge-queue read) still needs its scopes on the call.
    granted = JOBS["ci"]["permissions"]
    enough = {"read": ("read", "write"), "write": ("write",)}
    for name, job in workflow("ci.yml")["jobs"].items():
        for scope, level in (job.get("permissions") or {}).items():
            assert granted.get(scope) in enough[level], f"{name}: {scope}"


def test_ci_is_called_with_no_inputs() -> None:
    assert workflow("ci.yml")[True]["workflow_call"] is None
    assert "with" not in JOBS["ci"]
    assert JOBS["release-gate"]["with"] == {"tag": "${{ needs.validate.outputs.tag }}"}


BUILDING_JOBS = [
    ("release-candidate.yml", "validate"),
    ("release-candidate.yml", "build"),
    ("release-candidate.yml", "smoke"),
    ("release-candidate.yml", "release"),
    ("release-gate.yml", "release-gate"),
]


@pytest.mark.parametrize(("name", "job_name"), BUILDING_JOBS)
def test_each_building_job_first_checks_its_checkout_is_the_events_commit(name: str, job_name: str) -> None:
    job_steps = steps(workflow(name)["jobs"][job_name])
    first = next(i for i, s in enumerate(job_steps) if str(s.get("uses", "")).startswith("actions/checkout@"))
    path = job_steps[first].get("with", {}).get("path")
    git = f"git -C {path}" if path else "git"
    assert job_steps[first + 1]["run"] == f'test "$({git} rev-parse HEAD)" = "${{GITHUB_SHA}}"'


def test_the_provenance_workflow_checks_out_the_commit_it_is_given() -> None:
    called = workflow("release-provenance.yml")
    assert "sha" in called[True]["workflow_call"]["inputs"]
    for job_name, job in called["jobs"].items():
        for checkout in checkouts(job):
            assert checkout["with"].get("ref") == "${{ inputs.sha }}", job_name


def test_the_release_is_adopted_on_and_published_from_the_validated_commit() -> None:
    assert RELEASE["env"]["SHA"] == SHA
    draft, publish = lines(step(RELEASE, "draft")["run"]), lines(step(RELEASE, "publish")["run"])
    target = draft.index(TAG_TARGET)
    lookup = next(i for i, line in enumerate(draft) if '"repos/${GH_REPO}/releases"' in line)
    adopt = next(i for i, line in enumerate(draft) if "-X PATCH" in line)
    # The tag is asked of the API before the lookup by tag and the adoption, and first thing before the publication.
    assert target < lookup < adopt
    assert 'if [ "${draft}" != true ] || [ "${target}" != "${SHA}" ]; then' in draft
    assert publish[1] == TAG_TARGET
    # The API calls use validate's output; GITHUB_SHA appears only in the checkout check.
    assert "GITHUB_SHA" not in step(RELEASE, "draft")["run"] + step(RELEASE, "publish")["run"]


# --- the release is bound to its id ---


def test_the_draft_step_never_creates_a_release_and_records_the_adopted_id() -> None:
    draft = step(RELEASE, "draft")["run"]
    assert "-X POST" not in draft and "POST" not in draft
    assert 'echo "id=${id}" >> "${GITHUB_OUTPUT}"' in lines(draft)


@pytest.mark.parametrize("step_id", ["assets", "publish"])
def test_the_assets_and_the_publication_go_to_the_adopted_release_by_id(step_id: str) -> None:
    found = step(RELEASE, step_id)
    assert found["env"]["RELEASE_ID"] == RELEASE_ID
    assert "/releases/${RELEASE_ID}" in found["run"]


def test_the_publication_patches_the_release_by_id_after_checking_it_by_id() -> None:
    publish = lines(step(RELEASE, "publish")["run"])
    get = next(i for i, line in enumerate(publish) if line.startswith("read -r tag target draft"))
    patch = next(i for i, line in enumerate(publish) if "-X PATCH" in line)
    assert BY_ID in publish[get] and "-X" not in publish[get]
    assert get < patch
    assert f"gh api -X PATCH {BY_ID}" in publish[patch] and "-F draft=false" in publish[patch]
    check = 'if [ "${tag}" != "${TAG}" ] || [ "${target}" != "${SHA}" ] || [ "${draft}" != true ]; then'
    assert check in publish[get:patch]


# --- each token reaches only the steps that need it ---


def test_no_job_hands_a_token_to_every_step() -> None:
    for name, job in JOBS.items():
        env = " ".join(str(value) for value in job.get("env", {}).values())
        assert "secrets." not in env and "github.token" not in env, name


def test_the_ruleset_check_reads_with_the_jobs_token_and_no_secret() -> None:
    # Reading a ruleset needs only Metadata read, which every GITHUB_TOKEN carries; CI does not verify bypass
    # actors (owner decision 2026-12-04), so no secret is left in the workflow.
    text = (WORKFLOWS / "release-candidate.yml").read_text(encoding="utf-8")
    assert "secrets." not in text
    rulesets = step(RELEASE, "rulesets")
    assert rulesets["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert lines(rulesets["run"])[-1] == 'python3 -m release_gate check-rulesets --repo "${GH_REPO}"'
    with_token = [s.get("id") for s in steps(RELEASE) if "GH_TOKEN" in s.get("env", {})]
    assert with_token == ["draft", "assets", "rulesets", "publish"]


# --- the publication is bound to the uploaded bytes ---


RUN_TAG, RUN_SHA, RUN_ID, RUN_REPO = "rc/v0.3.0-rc.1", "a" * 40, "42", "o/r"
BOT = "benchhand-release[bot]"

# A stand-in for `gh api`: it answers each call from state.json, applies --jq with the real jq, logs every call,
# and once a PATCH has run answers from the "after" routes, so a test can change the release under the job. A route
# of {"sequence": [...]} answers each call with the next item, and "fail" names a call that exits 1.
FAKE_GH = """\
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
state = json.loads((here / "state.json").read_text())
args, method, jq, url = sys.argv[2:], "GET", None, None
while args:
    arg = args.pop(0)
    if arg == "-X":
        method = args.pop(0)
    elif arg == "--jq":
        jq = args.pop(0)
    elif arg in ("-f", "-F", "-H", "--input"):
        args.pop(0)
    elif not arg.startswith("-"):
        url = arg
with (here / "calls").open("a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
key = f"{method} {url}"
if state.get("fail") == key:
    sys.exit(f"fake gh: {key} failed")
if method == "PATCH":
    state["patched"] = True
    (here / "state.json").write_text(json.dumps(state))
routes = state["after"] if state["patched"] and key in state["after"] else state["routes"]
if key not in routes:
    sys.exit(f"fake gh: no answer for {key}")
answer = routes[key]
if isinstance(answer, dict) and "sequence" in answer:
    # Each call of this route gets the next answer, and the last one repeats.
    count = state.setdefault("count", {}).get(key, 0)
    state["count"][key] = count + 1
    (here / "state.json").write_text(json.dumps(state))
    answer = answer["sequence"][min(count, len(answer["sequence"]) - 1)]
body = json.dumps(answer)
if jq is None:
    print(body)
else:
    sys.exit(subprocess.run(["jq", "-r", jq], input=body, text=True, check=False).returncode)
"""


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


# What the release job has in dist/ and release-schemas/ when it publishes.
JOB_FILES = {
    "dist/benchhand-0.3.0rc1-py3-none-any.whl": b"wheel",
    "dist/SHA256SUMS": b"sums",
    "release-schemas/benchhand-schemas-v0.3.0rc1.tar.gz": b"schemas",
    "release-schemas/SCHEMAS-SHA256SUMS": b"schema sums",
}
BY_RUN_ID = f"repos/{RUN_REPO}/releases/{RUN_ID}"


def uploaded() -> list[dict]:
    """The assets as the API lists them once each of JOB_FILES is uploaded, with the digest GitHub computed."""
    return [
        {"id": n, "name": path.rsplit("/", 1)[1], "state": "uploaded", "digest": sha256(data)}
        for n, (path, data) in enumerate(JOB_FILES.items())
    ]


def release(draft: bool, prerelease: bool = True) -> dict:
    return {
        "tag_name": RUN_TAG,
        "target_commitish": RUN_SHA,
        "draft": draft,
        "prerelease": prerelease,
        "author": {"login": BOT},
    }


def install_fake_gh(tmp_path: Path, state: dict) -> Path:
    """Put the fake `gh`, and a `sleep` that only logs its delay, first on a PATH; return that directory."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (bin_dir / "gh").write_text(f"#!{sys.executable}\n{FAKE_GH}", encoding="utf-8")
    (bin_dir / "sleep").write_text(f'#!/bin/sh\necho "$1" >> "{bin_dir / "sleeps"}"\n', encoding="utf-8")
    for name in ("gh", "sleep"):
        (bin_dir / name).chmod(0o755)
    return bin_dir


def logged_calls(bin_dir: Path) -> list[list[str]]:
    log = bin_dir / "calls"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def publish_with(
    tmp_path: Path, assets: list[dict] | None = None, after: dict | None = None
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run the publish step against the fake API, from a directory holding the job's files."""
    for path, data in JOB_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
    listed = uploaded() if assets is None else assets
    state = {
        "patched": False,
        "routes": {
            f"GET repos/{RUN_REPO}/git/ref/tags/{RUN_TAG}": {
                "ref": f"refs/tags/{RUN_TAG}",
                "object": {"type": "commit", "sha": RUN_SHA},
            },
            f"GET {BY_RUN_ID}": release(draft=True),
            f"GET {BY_RUN_ID}/assets": listed,
            f"PATCH {BY_RUN_ID}": release(draft=False),
        },
        "after": {f"GET {BY_RUN_ID}": release(draft=False), f"GET {BY_RUN_ID}/assets": listed}
        | (after or {}),
    }
    bin_dir = install_fake_gh(tmp_path, state)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "PYTHONPATH": str(ROOT / "tools" / "release"),
        "TAG": RUN_TAG,
        "SHA": RUN_SHA,
        "GH_REPO": RUN_REPO,
        "RELEASE_ID": RUN_ID,
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }
    done = subprocess.run(
        ["bash", "-c", step(RELEASE, "publish")["run"]],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return done, logged_calls(bin_dir)


def patches(calls: list[list[str]]) -> list[list[str]]:
    return [call for call in calls if "PATCH" in call]


START, END = "<!-- benchhand:install-notes -->", "<!-- /benchhand:install-notes -->"
NOTES = f"{START}\nbenchhand 0.3.0rc1, built from the commit.\n{END}\n"
CHANGELOG = "## Features\n\n* a feat"
LIST = f"GET repos/{RUN_REPO}/releases"


def listed(*releases: dict) -> list[dict]:
    """The releases list: each given release of RUN_TAG, and a release of another tag the lookup must skip."""
    other = {"id": 7, "tag_name": "rc/v0.2.0-rc.1", "target_commitish": "b" * 40, "draft": True}
    return [other, *releases]


def draft_with(
    tmp_path: Path,
    listings: list[list[dict]],
    fail_list: bool = False,
    body: str = CHANGELOG,
    bot: str = BOT,
) -> tuple[subprocess.CompletedProcess[str], list[list[str]], Path]:
    """Run the draft step against the fake API, which answers each list call with the next of ``listings``."""
    (tmp_path / "notes.md").write_text(NOTES, encoding="utf-8")
    adopted = release(draft=True) | {"id": int(RUN_ID), "body": body}
    state = {
        "patched": False,
        "fail": LIST if fail_list else None,
        "routes": {
            f"GET repos/{RUN_REPO}/git/ref/tags/{RUN_TAG}": {
                "ref": f"refs/tags/{RUN_TAG}",
                "object": {"type": "commit", "sha": RUN_SHA},
            },
            LIST: {"sequence": listings},
            f"GET {BY_RUN_ID}": adopted,
            f"PATCH {BY_RUN_ID}": adopted,
        },
        "after": {},
    }
    bin_dir = install_fake_gh(tmp_path, state)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "PYTHONPATH": str(ROOT / "tools" / "release"),
        "TAG": RUN_TAG,
        "SHA": RUN_SHA,
        "GH_REPO": RUN_REPO,
        "RELEASE_BOT": bot,
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
    }
    done = subprocess.run(
        ["bash", "-c", step(RELEASE, "draft")["run"]],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return done, logged_calls(bin_dir), bin_dir


def output(tmp_path: Path) -> str:
    path = tmp_path / "github-output"
    return path.read_text(encoding="utf-8") if path.exists() else ""


needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq, which every runner has")


# --- the draft release-please made is adopted; the job never creates a release ---


def lookups(calls: list[list[str]]) -> list[list[str]]:
    return [call for call in calls if "--paginate" in call and f"repos/{RUN_REPO}/releases" in call]


def writes(calls: list[list[str]]) -> list[list[str]]:
    return [call for call in calls if "-X" in call]


@needs_jq
def test_the_draft_step_adopts_release_pleases_draft_and_appends_the_install_pointer(tmp_path: Path) -> None:
    done, calls, bin_dir = draft_with(tmp_path, [listed(release(draft=True) | {"id": int(RUN_ID)})])
    assert done.returncode == 0, done.stdout + done.stderr
    assert output(tmp_path) == f"id={RUN_ID}\n"
    [patch] = writes(calls)
    assert BY_RUN_ID in patch and "PATCH" in patch and "body=@body.md" in patch
    assert f"tag_name={RUN_TAG}" in patch  # a PATCH of a draft without its tag name loses the tag
    assert (tmp_path / "body.md").read_text(encoding="utf-8") == f"{CHANGELOG}\n\n{NOTES}"
    assert not (bin_dir / "sleeps").exists()


@needs_jq
def test_the_draft_step_adopts_a_draft_that_appears_after_the_first_lookups(tmp_path: Path) -> None:
    late = release(draft=True) | {"id": int(RUN_ID)}
    done, calls, bin_dir = draft_with(tmp_path, [listed(), listed(), listed(late)])
    assert done.returncode == 0, done.stdout + done.stderr
    assert output(tmp_path) == f"id={RUN_ID}\n"
    assert (bin_dir / "sleeps").read_text(encoding="utf-8").split() == ["2", "4"]
    assert len(lookups(calls)) == 3
    [patch] = writes(calls)
    assert "PATCH" in patch and BY_RUN_ID in patch


@needs_jq
def test_the_draft_step_creates_no_release_when_the_tag_never_gets_a_draft(tmp_path: Path) -> None:
    done, calls, bin_dir = draft_with(tmp_path, [listed()])
    assert done.returncode == 1
    assert f"no release-please draft for {RUN_TAG}; cut candidates by merging the release PR" in done.stdout
    assert output(tmp_path) == ""
    assert (bin_dir / "sleeps").read_text(encoding="utf-8").split() == ["2", "4", "8", "16"]
    assert len(lookups(calls)) == 5
    assert writes(calls) == []


@needs_jq
def test_a_failed_list_request_makes_no_write_and_no_adoption(tmp_path: Path) -> None:
    done, calls, _ = draft_with(tmp_path, [listed(release(draft=True) | {"id": 42})], fail_list=True)
    assert done.returncode != 0
    assert output(tmp_path) == ""
    assert len(lookups(calls)) == 1
    assert writes(calls) == []


@needs_jq
@pytest.mark.parametrize(
    ("releases", "message"),
    [
        ([release(draft=True) | {"id": 42}, release(draft=True) | {"id": 44}], "has more than one release"),
        ([release(draft=False) | {"id": 42}], "not a draft at"),
        ([release(draft=True) | {"id": 42, "target_commitish": "c" * 40}], "not a draft at"),
    ],
)
def test_the_draft_step_adopts_nothing_unless_the_tag_has_exactly_one_draft_on_the_commit(
    releases: list[dict], message: str, tmp_path: Path
) -> None:
    done, calls, _ = draft_with(tmp_path, [listed(*releases)])
    assert done.returncode == 1
    assert message in done.stdout
    assert output(tmp_path) == ""
    assert writes(calls) == []


@needs_jq
def test_a_matching_draft_by_another_author_is_not_adopted_and_nothing_is_written(tmp_path: Path) -> None:
    foreign = release(draft=True) | {"id": int(RUN_ID), "author": {"login": "someone"}}
    done, calls, _ = draft_with(tmp_path, [listed(foreign)])
    assert done.returncode == 1
    assert f"release {RUN_ID} of {RUN_TAG} was made by someone, not by {BOT}; adopt none" in done.stdout
    assert output(tmp_path) == ""
    assert writes(calls) == []


@needs_jq
def test_a_draft_with_no_author_is_not_adopted(tmp_path: Path) -> None:
    anonymous = release(draft=True) | {"id": int(RUN_ID), "author": None}
    done, calls, _ = draft_with(tmp_path, [listed(anonymous)])
    assert done.returncode == 1
    assert "was made by none" in done.stdout
    assert writes(calls) == []


@needs_jq
def test_the_draft_step_fails_before_any_call_when_the_bot_login_variable_is_unset(tmp_path: Path) -> None:
    done, calls, _ = draft_with(tmp_path, [listed(release(draft=True) | {"id": int(RUN_ID)})], bot="")
    assert done.returncode == 1
    assert "RELEASE_APP_BOT_LOGIN is not set" in done.stdout
    assert calls == []
    assert step(RELEASE, "draft")["env"]["RELEASE_BOT"] == "${{ vars.RELEASE_APP_BOT_LOGIN }}"


@needs_jq
def test_a_rerun_replaces_the_install_notes_instead_of_appending_them_again(tmp_path: Path) -> None:
    draft = [listed(release(draft=True) | {"id": int(RUN_ID)})]
    (tmp_path / "first").mkdir()
    (tmp_path / "second").mkdir()
    first, _, _ = draft_with(tmp_path / "first", draft)
    assert first.returncode == 0, first.stdout + first.stderr
    after_first = (tmp_path / "first" / "body.md").read_text(encoding="utf-8")
    # The first run failed after the notes PATCH, so the rerun finds the body it wrote.
    second, _, _ = draft_with(tmp_path / "second", draft, body=after_first)
    assert second.returncode == 0, second.stdout + second.stderr
    after_second = (tmp_path / "second" / "body.md").read_text(encoding="utf-8")
    assert after_second == after_first == f"{CHANGELOG}\n\n{NOTES}"
    assert after_second.count(START) == 1


@needs_jq
def test_a_rerun_replaces_an_older_notes_block_and_keeps_the_changelog_around_it(tmp_path: Path) -> None:
    old = f"{CHANGELOG}\n\n{START}\nbenchhand 0.3.0rc1, built from an older commit.\n{END}\n"
    done, _, _ = draft_with(tmp_path, [listed(release(draft=True) | {"id": int(RUN_ID)})], body=old)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "body.md").read_text(encoding="utf-8") == f"{CHANGELOG}\n\n{NOTES}"


@needs_jq
def test_a_notes_block_with_no_end_marker_fails_and_leaves_the_changelog_unwritten(tmp_path: Path) -> None:
    broken = f"{START}\nbenchhand 0.3.0rc1, built from an older commit.\n{CHANGELOG}\n"
    done, calls, _ = draft_with(tmp_path, [listed(release(draft=True) | {"id": int(RUN_ID)})], body=broken)
    assert done.returncode != 0
    assert "broken install-notes block" in done.stdout
    assert not any("PATCH" in call for call in calls)


@needs_jq
def test_reversed_notes_markers_fail_and_leave_the_changelog_unwritten(tmp_path: Path) -> None:
    reversed_block = f"{END}\n{START}\n{CHANGELOG}\n"
    done, calls, _ = draft_with(
        tmp_path, [listed(release(draft=True) | {"id": int(RUN_ID)})], body=reversed_block
    )
    assert done.returncode != 0
    assert "reverse order" in done.stdout
    assert not any("PATCH" in call for call in calls)


def test_the_notes_step_wraps_the_install_notes_in_the_markers_the_draft_step_replaces(
    tmp_path: Path,
) -> None:
    notes = next(s for s in steps(RELEASE) if s.get("name") == "Checksums and the release notes")
    for path, data in JOB_FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
    for folder, manifest in (("dist", "SHA256SUMS"), ("release-schemas", "SCHEMAS-SHA256SUMS")):
        (tmp_path / folder / manifest).unlink()
    schemas = tmp_path / "release-schemas"
    (schemas / "SCHEMAS-SHA256SUMS").write_text(
        f"{hashlib.sha256(b'schemas').hexdigest()}  benchhand-schemas-v0.3.0rc1.tar.gz\n", encoding="utf-8"
    )
    env = {**os.environ, "VERSION": "0.3.0rc1", "SHA": RUN_SHA, "GH_REPO": RUN_REPO}
    done = subprocess.run(
        ["bash", "-c", notes["run"]], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    written = (tmp_path / "notes.md").read_text(encoding="utf-8").splitlines()
    assert written[0] == START and written[-1] == END
    assert written.count(START) == written.count(END) == 1
    assert f"sed '/^{START}$/,/^{END.replace('/', chr(92) + '/')}$/d'" in step(RELEASE, "draft")["run"]


def test_the_patch_sets_prerelease_true_beside_draft_false() -> None:
    publish = step(RELEASE, "publish")["run"]
    patch = next(line for line in lines(publish) if "-X PATCH" in line)
    assert '-f tag_name="${TAG}" -F draft=false -F prerelease=true' in patch
    assert 'if [ "${published}" != "${TAG} false true" ]; then' in lines(publish)


@needs_jq
def test_the_publication_publishes_a_prerelease_when_every_digest_matches(tmp_path: Path) -> None:
    done, calls = publish_with(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    [patch] = patches(calls)
    assert {"draft=false", "prerelease=true", f"tag_name={RUN_TAG}"} <= set(patch)
    # After the PATCH the release and its assets are read by id again.
    read_after = {
        next(a for a in call[1:] if a.startswith("repos/")) for call in calls[calls.index(patch) + 1 :]
    }
    assert read_after == {BY_RUN_ID, f"{BY_RUN_ID}/assets"}


def wrong_digest() -> list[dict]:
    assets = uploaded()
    assets[0]["digest"] = sha256(b"other bytes under the same name")
    return assets


def no_digest() -> list[dict]:
    assets = uploaded()
    del assets[1]["digest"]
    return assets


def extra() -> list[dict]:
    return [*uploaded(), {"id": 9, "name": "extra.whl", "state": "uploaded", "digest": sha256(b"x")}]


def missing() -> list[dict]:
    return uploaded()[1:]


def not_uploaded() -> list[dict]:
    assets = uploaded()
    assets[2]["state"] = "starter"
    return assets


@needs_jq
@pytest.mark.parametrize("assets", [wrong_digest, no_digest, extra, missing, not_uploaded])
def test_nothing_publishes_unless_the_assets_are_exactly_the_uploaded_bytes(
    assets: Callable[[], list[dict]], tmp_path: Path
) -> None:
    done, calls = publish_with(tmp_path, assets())
    assert done.returncode == 1
    assert "doesn't carry exactly the built assets with their sha256 digests" in done.stdout
    assert patches(calls) == []


@needs_jq
@pytest.mark.parametrize(
    "after",
    [
        {f"GET {BY_RUN_ID}": release(draft=False, prerelease=False)},
        {f"GET {BY_RUN_ID}": release(draft=True)},
        {f"GET {BY_RUN_ID}": release(draft=False) | {"tag_name": "rc/v0.3.0-rc.2"}},
        {f"GET {BY_RUN_ID}/assets": wrong_digest()},
        {f"GET {BY_RUN_ID}/assets": extra()},
    ],
)
def test_a_release_changed_around_the_publication_fails_the_job_and_deletes_nothing(
    after: dict, tmp_path: Path
) -> None:
    done, calls = publish_with(tmp_path, after=after)
    assert done.returncode == 1
    assert "after publication" in done.stdout
    assert len(patches(calls)) == 1
    assert not any("DELETE" in call for call in calls)
