# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Properties of the release workflow, release.yml, that no unit test can run (docs/release/candidates.md).

Each test reads the workflow YAML, or runs one of its scripts, and checks one rule the release depends on. What no
workflow may contain anywhere is an ast-grep rule of rules/ (`task lint-ast`), not a test: no `gh release` write or
`--clobber` (release-no-release-write), the PyPI upload and `draft=false` only in release.yml
(release-only-release-yml-uploads-to-pypi, release-only-release-yml-publishes), no checkout `ref` from an input or an
output (release-checkout-takes-the-events-commit), and no secret but GITHUB_TOKEN (ci-no-secret-but-github-token).
The rules of the file:
- one workflow takes both tag kinds; each job runs for its kind, and a kind that is neither publishes nothing;
- a candidate tag creates only a prerelease, a stable tag a full release, and each goes to PyPI only after the one
  release job of its kind published it;
- every asset goes on the draft once and is never replaced after publication;
- every job works on the push event's commit, which the tag must point at when validate runs and still point at
  when the release is created and published;
- the release is looked up by its tag once, to adopt release-please's draft (a tag with none fails the job; the job
  never creates a release), then filled and published by its id;
- it is published as a prerelease only while its assets are the uploaded bytes, and checked again after;
- each token reaches only the steps that need it;
- a stable release is published only once a passed candidate proves its tree, and either kind is uploaded to PyPI
  only after its GitHub release is published, with that release's bytes.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from _pypi_tree import WORKSPACE, project_files, put, release_files, write_tree
from release_gate.published import SOURCE_DATE_EPOCH
from release_gate.pypi import WHEEL_PLATFORM_ENV, WHEEL_PLATFORMS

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


def run_step(
    run: str, env: dict[str, str], tmp_path: Path, cwd: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    """Run a step's script with bash, as the runner does, from the repository root (or `cwd`)."""
    output = tmp_path / "github-output"
    output.touch()
    return subprocess.run(
        ["bash", "-c", run],
        cwd=cwd,
        env={**os.environ, **env, "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        check=False,
    )


RUN_TAG, RUN_SHA, RUN_ID, RUN_REPO = "rc/v0.3.0-rc.1", "a" * 40, "42", "o/r"
BOT = "benchhand-release[bot]"


WORKFLOW = workflow("release.yml")
JOBS = WORKFLOW["jobs"]
RC_RELEASE = JOBS["release-rc"]
STABLE_RELEASE = JOBS["release"]
PYPI = JOBS["pypi"]


# --- one workflow for both tag kinds; a candidate creates only a prerelease ---


def parse_tag(event: str, tag: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    parse = step(JOBS["validate"], "tag")
    env = {"EVENT": event, "PUSHED": tag, "GIVEN": tag, "PYTHONPATH": parse["env"]["PYTHONPATH"]}
    return run_step(parse["run"], env, tmp_path)


def test_release_yml_runs_on_a_tag_of_either_kind_and_a_dispatch_only() -> None:
    # One workflow file, so each PyPI project has one trusted publisher; release-candidate.yml is gone.
    assert WORKFLOW[True]["push"] == {"tags": ["v[0-9]*", "rc/v[0-9]*"]}
    assert set(WORKFLOW[True]) == {"push", "workflow_dispatch"}
    assert set(WORKFLOW[True]["workflow_dispatch"]["inputs"]) == {"tag"}
    assert WORKFLOW["permissions"] == {}
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is False
    # ADR-0027's amendment: release-candidate.yml, which built rc.1 to rc.9, is gone, and nothing takes its place.
    # The provenance checker still counts its old runs (tools/release/release_gate/provenance.py), and a file at
    # that path would satisfy a stable tag's provenance with no PyPI upload behind it.
    assert not (WORKFLOWS / "release-candidate.yml").exists()


# What GitHub puts where an expression names a context, for a step's env or a concurrency group. A context a test
# does not list raises KeyError, so a workflow that starts to read another one fails the test that expands it.
def fill(text: str, context: dict[str, str]) -> str:
    filled = re.sub(r"\$\{\{\s*([\w.\-]+)\s*\}\}", lambda found: context[found.group(1)], text)
    # A compound expression (`a || b`, a function call) is not a context; GitHub would evaluate it, this would not.
    assert "${{" not in filled, f"an expression this test cannot evaluate: {text}"
    return filled


def test_each_tag_gets_a_concurrency_group_of_its_own_and_a_run_does_not_cancel_one_in_progress() -> None:
    # A pushed tag runs with github.ref a tag ref and no input; a dispatch runs on a branch with the tag as input.
    group = WORKFLOW["concurrency"]["group"]
    runs = [(f"refs/tags/{tag}", "") for tag in ("rc/v0.3.0-rc.1", "rc/v0.3.0-rc.2", "v0.3.0")]
    runs += [("refs/heads/main", tag) for tag in ("rc/v0.3.0-rc.1", "rc/v0.3.0-rc.2", "v0.3.0")]
    keys = [fill(group, {"github.ref": ref, "inputs.tag": tag}) for ref, tag in runs]
    assert len(set(keys)) == len(keys), keys
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is False


TAG_KINDS = {
    "rc": ("rc/v0.3.0-rc.1", {"kind=rc", "version=0.3.0rc1", "prerelease=true"}),
    "stable": ("v0.3.0", {"kind=stable", "version=0.3.0", "prerelease=false"}),
}


@pytest.mark.parametrize("kind", TAG_KINDS)
@pytest.mark.parametrize(("event", "publish"), [("push", "true"), ("workflow_dispatch", "false")])
def test_validate_outputs_the_tags_kind_and_only_a_pushed_tag_publishes(
    kind: str, event: str, publish: str, tmp_path: Path
) -> None:
    tag, outputs = TAG_KINDS[kind]
    done = parse_tag(event, tag, tmp_path)
    assert done.returncode == 0, done.stderr
    found = set((tmp_path / "github-output").read_text(encoding="utf-8").split())
    assert outputs | {f"tag={tag}", f"publish={publish}"} <= found


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
@pytest.mark.parametrize("tag", ["v0.3", "main", "rc/v0.3.0-rc.0", "rc/v0.3.0"])
def test_validate_refuses_any_text_but_a_release_tag_and_outputs_nothing(
    event: str, tag: str, tmp_path: Path
) -> None:
    done = parse_tag(event, tag, tmp_path)
    assert done.returncode != 0
    # No output, so no later job sees a kind, a version or a publish flag.
    assert (tmp_path / "github-output").read_text(encoding="utf-8") == ""


FAKE_PARSE = """\
import sys
if sys.argv[1:3] != ["-m", "release_gate"]:
    sys.exit(f"fake python3: {sys.argv[1:]}")
print("tag=" + sys.argv[4])
print(__KIND__)
print("version=0.3.0")
"""


@pytest.mark.parametrize(
    "kind_line",
    ["kind=beta", "kind=", "kind=RC", "kind=rc\nkind=stable", "kind=rc\nkind=", "kind=\nkind=rc", ""],
)
def test_validate_fails_unless_the_parsed_kind_is_exactly_rc_or_stable(
    kind_line: str, tmp_path: Path
) -> None:
    # release_gate tag emits rc or stable today; the step still fails the run on anything else, so a run that built
    # nothing never ends green.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = FAKE_PARSE.replace("__KIND__", repr(kind_line))
    (bin_dir / "python3").write_text(f"#!{sys.executable}\n{fake}", encoding="utf-8")
    (bin_dir / "python3").chmod(0o755)
    parse = step(JOBS["validate"], "tag")
    env = {
        "EVENT": "push",
        "PUSHED": "v0.3.0",
        "GIVEN": "",
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
    }
    done = run_step(parse["run"], env, tmp_path)
    assert done.returncode != 0, done.stdout
    assert "neither rc nor stable" in done.stdout
    assert (tmp_path / "github-output").read_text(encoding="utf-8") == ""


# The outputs each kind-gated job reads from validate, and the tag step's output each one comes from.
VALIDATE_OUTPUTS = ("tag", "kind", "version", "prerelease", "publish")


def test_validate_hands_on_the_tag_steps_outputs_and_every_job_that_reads_them_needs_it() -> None:
    outputs = JOBS["validate"]["outputs"]
    for key in VALIDATE_OUTPUTS:
        assert outputs[key] == f"${{{{ steps.tag.outputs.{key} }}}}", key
    readers = {name for name, job in JOBS.items() if "needs.validate." in json.dumps(job)}
    assert readers == set(JOBS) - {"validate"}
    for name in readers:
        assert "validate" in job_needs(JOBS[name]), name


def test_only_the_release_jobs_and_pypi_touch_a_release_each_for_its_kind() -> None:
    touching = {
        name for name, job in JOBS.items() if "gh release" in script(job) or "/releases" in script(job)
    }
    assert touching == {"release-rc", "release", "pypi"}
    assert RC_RELEASE["needs"] == ["validate", "smoke"]
    assert (
        RC_RELEASE["if"] == "needs.validate.outputs.publish == 'true' && needs.validate.outputs.kind == 'rc'"
    )
    assert STABLE_RELEASE["if"] == PUBLISH_IF


def test_release_docs_is_not_a_workflow_anything_calls() -> None:
    # release-docs.yml runs on a release event and a tag push only; a caller would run it on a tag it never saw.
    assert "workflow_call" not in workflow("release-docs.yml")[True]


# --- every asset goes on the draft, once ---


def test_the_release_docs_workflow_never_writes_to_the_repository() -> None:
    # The permissions of every job, workflow default included: a job with none would take the repository's default.
    docs = workflow("release-docs.yml")
    for name, job in docs["jobs"].items():
        permissions = job.get("permissions", docs.get("permissions"))
        assert isinstance(permissions, dict), f"{name}: permissions are not a mapping"
        assert permissions.get("contents", "none") in {"read", "none"}, name


def schemas_check(
    tmp_path: Path, assets: dict[str, bytes]
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run release-docs.yml's schemas step in ``tmp_path``, with a `gh release download` that copies ``assets``."""
    job = workflow("release-docs.yml")["jobs"]["schemas"]
    [check] = steps(job)
    offered = tmp_path / "offered"
    offered.mkdir()
    for name, data in assets.items():
        (offered / name).write_bytes(data)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = f"""#!{sys.executable}
import fnmatch, json, os, pathlib, shutil, sys
args = sys.argv[1:]
pathlib.Path({str(tmp_path / "args")!r}).write_text(json.dumps(args))
# This fake models only GH_REPO; -R and --repo would name another repository, so they fail.
if any(a in ("-R", "--repo") or a.startswith(("-R=", "--repo=")) for a in args):
    sys.exit("the repository flags are not modelled")
# Like `gh release download`: the assets are those of the release in GH_REPO, and only the files that match a
# --pattern come down; a download that matches nothing fails.
if os.environ.get("GH_REPO") != {RUN_REPO!r}:
    sys.exit("release not found in " + os.environ.get("GH_REPO", "the current directory's repository"))
patterns = [args[i + 1] for i, arg in enumerate(args) if arg == "--pattern"]
wanted = [f for f in sorted(pathlib.Path({str(offered)!r}).iterdir()) if any(fnmatch.fnmatchcase(f.name, p) for p in patterns)]
if not wanted:
    sys.exit("no assets match the file pattern")
target = pathlib.Path(args[args.index("--dir") + 1])
target.mkdir()
for file in wanted:
    shutil.copy(file, target)
"""
    (bin_dir / "gh").write_text(fake, encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    context = {
        "github.event.release.tag_name": "v0.3.0",
        "github.token": "token",
        "github.repository": RUN_REPO,
    }
    # The step's env wins over the job's, as on GitHub: that is the repository `gh` uses.
    env = {k: fill(v, context) for k, v in (job.get("env", {}) | check.get("env", {})).items()} | {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    }
    done = subprocess.run(
        ["bash", "-c", check["run"]],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return done, json.loads((tmp_path / "args").read_text(encoding="utf-8"))


def schema_archive() -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        member = tarfile.TarInfo("schemas/a.schema.json")
        member.size = 2
        archive.addfile(member, io.BytesIO(b"{}"))
    return stream.getvalue()


ARCHIVE = "benchhand-schemas-v0.3.0.tar.gz"
SUMS = "SCHEMAS-SHA256SUMS"


@pytest.mark.skipif(shutil.which("sha256sum") is None, reason="needs GNU sha256sum, which every runner has")
@pytest.mark.parametrize(
    ("manifest", "passes"),
    [
        ("good", True),
        ("another archive's checksum", False),
        ("absent", False),
    ],
)
def test_the_release_docs_workflow_passes_only_an_archive_that_matches_its_checksum(
    manifest: str, passes: bool, tmp_path: Path
) -> None:
    archive = schema_archive()
    digests = {"good": archive, "another archive's checksum": archive + b"x"}
    assets = {ARCHIVE: archive}
    if manifest != "absent":
        assets[SUMS] = f"{hashlib.sha256(digests[manifest]).hexdigest()}  {ARCHIVE}\n".encode()
    done, args = schemas_check(tmp_path, assets)
    assert args[:3] == ["release", "download", "v0.3.0"]
    assert (done.returncode == 0) == passes, done.stdout + done.stderr
    if passes:
        assert done.stdout.split()[-1] == "1", "the archive's one member is listed and counted"


@pytest.mark.parametrize("job_name", ["release-rc", "release"])
def test_the_draft_carries_the_schemas_under_their_own_checksum_manifest(job_name: str) -> None:
    job = JOBS[job_name]
    build, release = script(JOBS["build"]), script(job)
    assert "> SCHEMAS-SHA256SUMS" in build and "benchhand-schemas-v${VERSION}.tar.gz" in build
    # SHA256SUMS lists the wheels and sdists only; the schema manifest is written once, by the build.
    assert "(cd dist && sha256sum -- * > SHA256SUMS" in release
    assert "> SCHEMAS-SHA256SUMS" not in release
    assert "for file in dist/* release-schemas/*; do" in step(job, "assets")["run"]
    downloads = [s["with"]["name"] for s in steps(job) if "download-artifact" in s.get("uses", "")]
    assert downloads == ["release-dist", "release-schemas"]


def test_the_candidates_release_is_adopted_filled_checked_and_published_in_that_order() -> None:
    ids = [s.get("id") for s in steps(RC_RELEASE) if s.get("id")]
    assert ids == ["draft", "assets", "rulesets", "publish"]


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
    command = shlex.split(found["run"])
    assert command[:4] == ["python3", "-m", "release_gate", "check-tag-target"]
    assert command[command.index("--sha") + 1] == "${GITHUB_SHA}"
    assert found["env"]["TAG"] == "${{ steps.tag.outputs.tag }}"
    assert found["env"]["GH_TOKEN"] == "${{ github.token }}"


@pytest.mark.parametrize(
    ("tag_now_at", "passes"), [(RUN_SHA, True), ("b" * 40, False)], ids=["unmoved", "moved"]
)
def test_the_tag_target_check_asks_the_api_for_the_pushed_tag_of_this_repository(
    tag_now_at: str, passes: bool, tmp_path: Path
) -> None:
    [found] = [s for s in steps(JOBS["validate"]) if "check-tag-target" in str(s.get("run", ""))]
    route = f"GET repos/{RUN_REPO}/git/ref/tags/{RUN_TAG}"
    answer = {"ref": f"refs/tags/{RUN_TAG}", "object": {"type": "commit", "sha": tag_now_at}}
    bin_dir = install_fake_gh(tmp_path, {"patched": False, "routes": {route: answer}, "after": {}})
    # The step's own env, with each expression filled as the runner fills it for a push of RUN_TAG to RUN_REPO.
    context = {"steps.tag.outputs.tag": RUN_TAG, "github.repository": RUN_REPO, "github.token": "token"}
    env = {k: fill(v, context) for k, v in found["env"].items()}
    env |= {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "GITHUB_SHA": RUN_SHA}
    done = run_step(found["run"], env, tmp_path)
    assert (done.returncode == 0) == passes, done.stdout + done.stderr
    assert logged_calls(bin_dir) == [["api", f"repos/{RUN_REPO}/git/ref/tags/{RUN_TAG}"]]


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


BUILDING_JOBS = [
    ("release.yml", "validate"),
    ("release.yml", "build"),
    ("release.yml", "smoke"),
    ("release.yml", "release-rc"),
    ("release.yml", "release"),
    ("release.yml", "pypi"),
    ("release-gate.yml", "release-gate"),
]


GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def commit_in(folder: Path) -> str:
    """A repository of one commit in ``folder``; its sha."""
    folder.mkdir(parents=True, exist_ok=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    env = {**os.environ, **GIT_ENV}
    subprocess.run([*git, "init", "-q"], cwd=folder, env=env, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "c"], cwd=folder, env=env, check=True)
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=folder, env=env, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.mark.parametrize(("name", "job_name"), BUILDING_JOBS)
def test_each_building_job_first_checks_its_checkout_is_the_events_commit(
    name: str, job_name: str, tmp_path: Path
) -> None:
    job_steps = steps(workflow(name)["jobs"][job_name])
    first = next(i for i, s in enumerate(job_steps) if str(s.get("uses", "")).startswith("actions/checkout@"))
    check = job_steps[first + 1]["run"]
    head = commit_in(tmp_path / job_steps[first].get("with", {}).get("path", ""))
    env = {**os.environ, **GIT_ENV}
    for sha, returncode in ((head, 0), ("0" * 40, 1)):
        done = subprocess.run(
            ["bash", "-c", check],
            cwd=tmp_path,
            env={**env, "GITHUB_SHA": sha},
            capture_output=True,
            text=True,
        )
        assert done.returncode == returncode, (sha, done.stdout, done.stderr)


def test_the_provenance_workflow_checks_out_the_commit_it_is_given() -> None:
    called = workflow("release-provenance.yml")
    assert "sha" in called[True]["workflow_call"]["inputs"]
    for job_name, job in called["jobs"].items():
        for checkout in checkouts(job):
            assert checkout["with"].get("ref") == "${{ inputs.sha }}", job_name


# --- each token reaches only the steps that need it ---


def test_no_job_hands_a_token_to_every_step() -> None:
    for name, job in JOBS.items():
        env = " ".join(str(value) for value in job.get("env", {}).values())
        assert "secrets." not in env and "github.token" not in env, name


@pytest.mark.parametrize(
    ("job_name", "with_token"),
    [
        ("release-rc", ["draft", "assets", "rulesets", "publish"]),
        ("release", ["lookup", "draft", "assets", "rulesets", "publish"]),
    ],
)
def test_the_ruleset_check_reads_with_the_jobs_token_and_no_secret(
    job_name: str, with_token: list[str]
) -> None:
    # Reading a ruleset needs only Metadata read, which every GITHUB_TOKEN carries; CI does not verify bypass
    # actors (owner decision 2026-12-04), so no secret is left in the workflow (ci-no-secret-but-github-token).
    job = JOBS[job_name]
    rulesets = step(job, "rulesets")
    assert rulesets["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert shlex.split(lines(rulesets["run"])[-1])[:4] == ["python3", "-m", "release_gate", "check-rulesets"]
    assert [s.get("id") for s in steps(job) if "GH_TOKEN" in s.get("env", {})] == with_token


# --- the publication is bound to the uploaded bytes ---


# A stand-in for `gh api`: it answers each call from state.json, applies --jq with the real jq, logs every call,
# and once a PATCH has run answers from the "after" routes, so a test can change the release under the job. A route
# of {"sequence": [...]} answers each call with the next item, and a route of {"fail": true} exits 1; one of
# {"lose": true} makes the call take effect, a PATCH included, and then exits 1, as a lost response does. A route
# whose key ends in "*" answers every call whose key starts with the rest.
FAKE_GH = """\
import json, pathlib, subprocess, sys, urllib.parse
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
if method == "PATCH":
    state["patched"] = True
    (here / "state.json").write_text(json.dumps(state))
routes = state["after"] if state["patched"] and key in state["after"] else state["routes"]
if key not in routes:
    key = next((k for k in routes if k.endswith("*") and key.startswith(k[:-1])), key)
if key not in routes:
    sys.exit(f"fake gh: no answer for {key}")
answer = routes[key]
if isinstance(answer, dict) and answer.get("fail"):
    sys.exit(f"fake gh: {key} failed")
if isinstance(answer, dict) and answer.get("lose"):
    sys.exit(f"fake gh: {key} took effect, and its response was lost")
if isinstance(answer, dict) and "sequence" in answer:
    # Each call of this route gets the next answer, and the last one repeats.
    count = state.setdefault("count", {}).get(key, 0)
    state["count"][key] = count + 1
    (here / "state.json").write_text(json.dumps(state))
    answer = answer["sequence"][min(count, len(answer["sequence"]) - 1)]
query = urllib.parse.parse_qs(urllib.parse.urlsplit(url or "").query)
if isinstance(answer, dict) and "by_event" in answer:
    # One answer per value of the query's `event`.
    answer = answer["by_event"][query["event"][0]]
if isinstance(answer, dict) and "workflow_runs_listed" in answer:
    # A workflow's runs list: the API keeps the runs that match the query's event, head_sha and status (a conclusion
    # such as success) and counts them, unless the answer says it ignores the filters, as an API change could.
    runs = answer["workflow_runs_listed"]
    if answer.get("filters", True):
        for field, name in (("event", "event"), ("head_sha", "head_sha"), ("conclusion", "status")):
            if name in query:
                runs = [run for run in runs if run.get(field) == query[name][0]]
    answer = {"total_count": len(runs), "workflow_runs": runs[: int(query.get("per_page", ["30"])[0])]}
# `raw` is the body as it comes, a blank or broken one included; anything else is answered as JSON.
body = answer["raw"] if isinstance(answer, dict) and "raw" in answer else json.dumps(answer) + "\\n"
if jq is None:
    sys.stdout.write(body)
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
    tmp_path: Path,
    assets: list[dict] | None = None,
    after: dict | None = None,
    tag_sha: str = RUN_SHA,
    record: dict | None = None,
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
                "object": {"type": "commit", "sha": tag_sha},
            },
            f"GET {BY_RUN_ID}": release(draft=True) if record is None else record,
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
        ["bash", "-c", step(RC_RELEASE, "publish")["run"]],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return done, logged_calls(bin_dir)


def patches(calls: list[list[str]]) -> list[list[str]]:
    return [call for call in calls if "PATCH" in call]


def sent_flags(call: list[str]) -> dict[str, list[str]]:
    """Every ``draft=`` and ``prerelease=`` field a call sends, as a list per name: a call that sends the right
    flag and the opposite one too (the API takes the last) is a call that sends two."""
    sent: dict[str, list[str]] = {"draft": [], "prerelease": []}
    for arg in call:
        name, _, value = arg.partition("=")
        if name in sent:
            sent[name].append(value)
    return sent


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
    routes: dict | None = None,
    body: str = CHANGELOG,
    bot: str = BOT,
) -> tuple[subprocess.CompletedProcess[str], list[list[str]], Path]:
    """Run the draft step against the fake API, which answers each list call with the next of ``listings``."""
    (tmp_path / "notes.md").write_text(NOTES, encoding="utf-8")
    adopted = release(draft=True) | {"id": int(RUN_ID), "body": body}
    state = {
        "patched": False,
        "routes": {
            f"GET repos/{RUN_REPO}/git/ref/tags/{RUN_TAG}": {
                "ref": f"refs/tags/{RUN_TAG}",
                "object": {"type": "commit", "sha": RUN_SHA},
            },
            LIST: {"sequence": listings},
            f"GET {BY_RUN_ID}": adopted,
            f"PATCH {BY_RUN_ID}": adopted,
        }
        | (routes or {}),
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
        ["bash", "-c", step(RC_RELEASE, "draft")["run"]],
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


# The CI evidence validate requires, run against the fake API. ci.yml has no push trigger, and main's commits are the
# merge queue's merge-group commits. The queue is HEADGREEN: a commit that landed ahead of a group's head entry can have
# no merge_group run of its own, so a candidate counts a merge_group run or a dispatch run at its exact commit, and
# needs the dispatch run anyway, as the merge queue leaves out the heavy tier. A stable tag runs no CI lookup: its
# candidate's provenance proves its tree. Each case runs with an API that applies the query's filters and with one
# that ignores them, so each step has to judge the runs itself.
CI_RUNS = f"GET repos/{RUN_REPO}/actions/workflows/ci.yml/runs*"


def ci_run(event: str, conclusion: str, sha: str = RUN_SHA, status: str = "completed") -> dict:
    return {"event": event, "status": status, "conclusion": conclusion, "head_sha": sha}


def runs_on(event: str, kind: str, condition: str | None) -> bool:
    """Whether a validate step with this `if:` runs for a tag of `kind` pushed (or dispatched, `event`). A condition
    other than `&&`-joined comparisons of the event and the tag's kind fails the test, so a new one is read, not
    guessed."""
    if condition is None:
        return True
    context = {"github.event_name": event, "steps.tag.outputs.kind": kind}
    for term in condition.split("&&"):
        found = re.fullmatch(r"\s*([\w.]+) == '([^']*)'\s*", term)
        assert found, f"a condition this test cannot evaluate: {condition}"
        if context[found.group(1)] != found.group(2):
            return False
    return True


CI_STEP, HEAVY_STEP = "The candidate's commit passed CI", "The candidate's commit passed the heavy tier"


def ci_evidence(
    tmp_path: Path, kind: str, tag: str, answer: dict
) -> tuple[dict[str, subprocess.CompletedProcess[str]], list[list[str]]]:
    """Run each validate step that reads ci.yml's runs and runs for a pushed tag of `kind`, each on its own; return
    each one's result by its name, and every API call they made."""
    bin_dir = install_fake_gh(tmp_path, {"patched": False, "routes": {CI_RUNS: answer}, "after": {}})
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_SHA": RUN_SHA,
        "GH_REPO": RUN_REPO,
        "GH_TOKEN": "token",
        "TAG": tag,
    }
    outcomes = {
        step["name"]: run_step(step["run"], env, tmp_path)
        for step in steps(JOBS["validate"])
        if "actions/workflows/ci.yml/runs" in step.get("run", "") and runs_on("push", kind, step.get("if"))
    }
    return outcomes, logged_calls(bin_dir)


def candidate_outcomes(tmp_path: Path, answer: dict) -> dict[str, subprocess.CompletedProcess[str]]:
    """The CI step and the heavy-tier step of a candidate, each run against `answer`."""
    outcomes, _ = ci_evidence(tmp_path, "rc", RUN_TAG, answer)
    assert set(outcomes) == {CI_STEP, HEAVY_STEP}, (
        "validate's CI lookups for a candidate are not the two expected"
    )
    return outcomes


def assert_refusals_name_the_fix(outcomes: dict[str, subprocess.CompletedProcess[str]]) -> None:
    for name, done in outcomes.items():
        if done.returncode != 0:
            assert "::error::" in done.stdout, (name, done.stdout + done.stderr)
            assert (
                f"dispatch ci.yml on {RUN_TAG} and re-run" in done.stdout or "re-run this run" in done.stdout
            ), (
                name,
                done.stdout,
            )


@needs_jq
@pytest.mark.parametrize("filters", [True, False], ids=["api-filters", "api-ignores-filters"])
@pytest.mark.parametrize(
    ("runs", "ci_passes", "heavy_passes"),
    [
        # A commit that landed ahead of its group's head entry: its merge_group run was cancelled, or never ran.
        ([ci_run("workflow_dispatch", "success")], True, True),
        ([ci_run("merge_group", "cancelled"), ci_run("workflow_dispatch", "success")], True, True),
        ([ci_run("merge_group", "success"), ci_run("workflow_dispatch", "success")], True, True),
        # A merge_group run is CI evidence, but the merge queue leaves out the heavy tier.
        ([ci_run("merge_group", "success")], True, False),
        ([ci_run("merge_group", "success"), ci_run("workflow_dispatch", "failure")], True, False),
        # A nightly run of an unchanged main succeeds without the heavy tier, and is no evidence either.
        ([ci_run("merge_group", "success"), ci_run("schedule", "success")], True, False),
        ([ci_run("schedule", "success")], False, False),
        ([], False, False),
        (
            [ci_run("merge_group", "success", "b" * 40), ci_run("workflow_dispatch", "success", "b" * 40)],
            False,
            False,
        ),
        ([ci_run("merge_group", "cancelled"), ci_run("workflow_dispatch", "failure")], False, False),
        ([ci_run("merge_group", "failure"), ci_run("workflow_dispatch", "cancelled")], False, False),
        # A record that claims success while it still runs contradicts itself, and proves nothing.
        (
            [
                ci_run("merge_group", "success", status="in_progress"),
                ci_run("workflow_dispatch", "success", status="in_progress"),
            ],
            False,
            False,
        ),
    ],
    ids=[
        "dispatch-only",
        "merge-group-cancelled-dispatch-green",
        "both",
        "merge-group-only",
        "dispatch-failed",
        "merge-group-and-nightly",
        "nightly-only",
        "neither",
        "both-on-another-sha",
        "cancelled-and-failed",
        "failed-and-cancelled",
        "in-progress-with-a-success-conclusion",
    ],
)
def test_a_candidate_needs_a_green_dispatch_run_of_ci_at_the_tagged_commit_and_no_merge_group_run_of_its_own(
    runs: list[dict], ci_passes: bool, heavy_passes: bool, filters: bool, tmp_path: Path
) -> None:
    outcomes = candidate_outcomes(tmp_path, {"workflow_runs_listed": runs, "filters": filters})
    assert (outcomes[CI_STEP].returncode == 0) == ci_passes, (
        outcomes[CI_STEP].stdout + outcomes[CI_STEP].stderr
    )
    assert (outcomes[HEAVY_STEP].returncode == 0) == heavy_passes, (
        outcomes[HEAVY_STEP].stdout + outcomes[HEAVY_STEP].stderr
    )
    assert_refusals_name_the_fix(outcomes)


GREEN_DISPATCH = {"workflow_runs_listed": [ci_run("workflow_dispatch", "success")]}
GREEN_MERGE_GROUP = {"workflow_runs_listed": [ci_run("merge_group", "success")]}
BLANK, BROKEN, NOT_A_LIST = {"raw": ""}, {"raw": '{"workflow_runs": ['}, {"raw": "{}\n"}


@needs_jq
@pytest.mark.parametrize(
    ("merge_group", "dispatch"),
    [
        (BLANK, GREEN_DISPATCH),
        (GREEN_MERGE_GROUP, BLANK),
        (BROKEN, GREEN_DISPATCH),
        (GREEN_MERGE_GROUP, BROKEN),
        (NOT_A_LIST, GREEN_DISPATCH),
        (GREEN_MERGE_GROUP, NOT_A_LIST),
        ({"raw": '{"workflow_runs": []}\n{"workflow_runs": []}\n'}, GREEN_DISPATCH),
    ],
    ids=[
        "blank-then-green",
        "green-then-blank",
        "broken-then-green",
        "green-then-broken",
        "no-list-then-green",
        "green-then-no-list",
        "two-documents-then-green",
    ],
)
def test_the_ci_step_stops_on_a_runs_answer_it_cant_read_even_when_the_other_event_is_green(
    merge_group: dict, dispatch: dict, tmp_path: Path
) -> None:
    outcomes = candidate_outcomes(
        tmp_path, {"by_event": {"merge_group": merge_group, "workflow_dispatch": dispatch}}
    )
    assert outcomes[CI_STEP].returncode != 0, outcomes[CI_STEP].stdout + outcomes[CI_STEP].stderr
    assert "re-run this run" in outcomes[CI_STEP].stdout, outcomes[CI_STEP].stdout


@needs_jq
def test_an_empty_runs_list_of_one_event_falls_through_to_the_other(tmp_path: Path) -> None:
    empty = {"raw": '{"total_count": 0, "workflow_runs": []}\n'}
    outcomes = candidate_outcomes(
        tmp_path, {"by_event": {"merge_group": empty, "workflow_dispatch": GREEN_DISPATCH}}
    )
    assert outcomes[CI_STEP].returncode == 0, outcomes[CI_STEP].stdout + outcomes[CI_STEP].stderr
    assert outcomes[HEAVY_STEP].returncode == 0, outcomes[HEAVY_STEP].stdout + outcomes[HEAVY_STEP].stderr


@needs_jq
@pytest.mark.parametrize(
    "answer",
    [
        {"fail": True},
        {"workflow_runs": None},
        {},
        {"raw": ""},
        # jq's `[]` iterates an object's values too, so a green run as a value of an object would count unless the
        # answer's shape is checked first.
        {
            "workflow_runs": {
                "0": ci_run("merge_group", "success"),
                "1": ci_run("workflow_dispatch", "success"),
            }
        },
    ],
    ids=["api-error", "null", "empty-object", "zero-bytes", "object-valued-runs"],
)
def test_a_candidate_is_refused_when_the_runs_cant_be_read(answer: dict, tmp_path: Path) -> None:
    outcomes = candidate_outcomes(tmp_path, answer)
    assert all(done.returncode != 0 for done in outcomes.values()), {
        name: done.stdout + done.stderr for name, done in outcomes.items()
    }


def candidate_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """A checkout with a candidate rc/v0.3.0-rc.1 and, on a later commit of the same tree, the stable tag v0.3.0, as
    a squash merge of the release branch leaves them. Returns it, the candidate's commit and the stable one."""
    repo = tmp_path / "checkout"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    git("init", "-q")
    (repo / "pyproject.toml").write_text("[project]\nname = 'benchhand'\n", encoding="utf-8")
    git("add", "pyproject.toml")
    git("commit", "-q", "-m", "candidate")
    git("tag", "rc/v0.3.0-rc.1")
    candidate = git("rev-parse", "HEAD")
    git("commit", "-q", "--allow-empty", "-m", "stable")
    git("tag", "v0.3.0")
    return repo, candidate, git("rev-parse", "HEAD")


def provenance_check(tmp_path: Path, candidate_pypi: str) -> subprocess.CompletedProcess[str]:
    """Run release-provenance.yml's check for v0.3.0 against the fake API, where the candidate's release.yml push run
    passed and its pypi job ended with `candidate_pypi`."""
    repo, candidate, stable = candidate_repo(tmp_path)
    run = {
        "id": 5,
        "event": "push",
        "status": "completed",
        "conclusion": "success",
        "head_sha": candidate,
        "head_branch": "rc/v0.3.0-rc.1",
        "path": ".github/workflows/release.yml",
    }
    routes = {
        f"GET repos/{RUN_REPO}/actions/runs?*": {"workflow_runs": [run]},
        f"GET repos/{RUN_REPO}/actions/runs/5/jobs*": {
            "jobs": [{"name": "pypi", "conclusion": candidate_pypi}]
        },
    }
    bin_dir = install_fake_gh(tmp_path, {"patched": False, "routes": routes, "after": {}})
    (check,) = [
        s
        for s in steps(workflow("release-provenance.yml")["jobs"]["provenance"])
        if "check-stable" in s.get("run", "")
    ]
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TAG": "v0.3.0",
        "SHA": stable,
        "GH_TOKEN": "token",
        "GITHUB_REPOSITORY": RUN_REPO,
        "PYTHONPATH": str(ROOT / "tools" / "release"),
    }
    return run_step(check["run"], env, tmp_path, cwd=repo)


@needs_jq
@pytest.mark.parametrize(("candidate_pypi", "passes"), [("success", True), ("failure", False)])
def test_a_stable_tag_needs_no_merge_group_run_as_its_candidates_provenance_gates_the_release(
    candidate_pypi: str, passes: bool, tmp_path: Path
) -> None:
    # No ci.yml run at all at the stable tag's commit: validate asks for none.
    (tmp_path / "validate").mkdir()
    (tmp_path / "provenance").mkdir()
    outcomes, calls = ci_evidence(tmp_path / "validate", "stable", "v0.3.0", {"workflow_runs_listed": []})
    assert outcomes == {}
    assert calls == []
    # The provenance check stands in for it: a candidate of the same tree that reached PyPI passes, a broken one refuses.
    done = provenance_check(tmp_path / "provenance", candidate_pypi)
    assert (done.returncode == 0) == passes, done.stdout + done.stderr
    # The release job needs provenance, and its `if:` reads no status function, so it runs only once provenance
    # succeeded; the PyPI upload needs the release job, and
    # test_pypi_starts_only_after_the_one_release_job_of_its_kind_passed_and_the_other_was_skipped checks its `if:`.
    assert "provenance" in STABLE_RELEASE["needs"]
    assert not re.search(r"\b(always|cancelled|failure|success)\(", STABLE_RELEASE["if"])
    assert "release" in PYPI["needs"]


# --- the draft release-please made is adopted; the job never creates a release ---


def lookups(calls: list[list[str]]) -> list[list[str]]:
    return [call for call in calls if "--paginate" in call and f"repos/{RUN_REPO}/releases" in call]


def writes(calls: list[list[str]]) -> list[list[str]]:
    return [call for call in calls if "-X" in call]


@needs_jq
def test_the_release_job_refuses_a_stable_tag_before_any_lookup(tmp_path: Path) -> None:
    bin_dir = install_fake_gh(tmp_path, {"patched": False, "routes": {}, "after": {}})
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "PYTHONPATH": str(ROOT / "tools" / "release"),
        "TAG": "v0.3.0",
        "SHA": RUN_SHA,
        "GH_REPO": RUN_REPO,
        "RELEASE_BOT": BOT,
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
    }
    done = subprocess.run(
        ["bash", "-c", step(RC_RELEASE, "draft")["run"]],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert "v0.3.0 is not a candidate tag" in done.stdout
    assert logged_calls(bin_dir) == []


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
def test_the_draft_step_adopts_nothing_when_the_tag_no_longer_points_at_the_validated_commit(
    tmp_path: Path,
) -> None:
    moved = {"ref": f"refs/tags/{RUN_TAG}", "object": {"type": "commit", "sha": "b" * 40}}
    routes = {f"GET repos/{RUN_REPO}/git/ref/tags/{RUN_TAG}": moved}
    done, calls, _ = draft_with(tmp_path, [listed(release(draft=True) | {"id": int(RUN_ID)})], routes=routes)
    assert done.returncode != 0
    assert output(tmp_path) == ""
    assert lookups(calls) == []
    assert writes(calls) == []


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
    done, calls, _ = draft_with(
        tmp_path, [listed(release(draft=True) | {"id": 42})], routes={LIST: {"fail": True}}
    )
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
    assert step(RC_RELEASE, "draft")["env"]["RELEASE_BOT"] == "${{ vars.RELEASE_APP_BOT_LOGIN }}"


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
    notes = next(s for s in steps(RC_RELEASE) if s.get("name") == "Checksums and the release notes")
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
    assert f"sed '/^{START}$/,/^{END.replace('/', chr(92) + '/')}$/d'" in step(RC_RELEASE, "draft")["run"]


@needs_jq
def test_the_publication_publishes_a_prerelease_when_every_digest_matches(tmp_path: Path) -> None:
    done, calls = publish_with(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    [patch] = patches(calls)
    assert f"tag_name={RUN_TAG}" in patch
    assert sent_flags(patch) == {"draft": ["false"], "prerelease": ["true"]}
    # After the PATCH the release and its assets are read by id again.
    read_after = {
        next(a for a in call[1:] if a.startswith("repos/")) for call in calls[calls.index(patch) + 1 :]
    }
    assert read_after == {BY_RUN_ID, f"{BY_RUN_ID}/assets"}


@needs_jq
def test_nothing_publishes_when_the_tag_no_longer_points_at_the_validated_commit(tmp_path: Path) -> None:
    done, calls = publish_with(tmp_path, tag_sha="b" * 40)
    assert done.returncode != 0
    assert patches(calls) == []


@needs_jq
@pytest.mark.parametrize(
    "record",
    [
        release(draft=True) | {"tag_name": "rc/v0.3.0-rc.2"},
        release(draft=True) | {"target_commitish": "b" * 40},
        release(draft=False),
    ],
)
def test_nothing_publishes_when_the_release_is_no_longer_the_draft_of_the_tag_on_the_validated_commit(
    record: dict, tmp_path: Path
) -> None:
    done, calls = publish_with(tmp_path, record=record)
    assert done.returncode == 1
    assert "not the draft of" in done.stdout
    assert patches(calls) == []


def test_the_release_job_is_bound_to_the_validated_commit() -> None:
    assert RC_RELEASE["env"]["SHA"] == SHA


@pytest.mark.parametrize("step_id", ["assets", "publish"])
def test_the_assets_and_the_publication_go_to_the_adopted_release_by_id(step_id: str) -> None:
    found = step(RC_RELEASE, step_id)
    assert found["env"]["RELEASE_ID"] == RELEASE_ID
    assert "/releases/${RELEASE_ID}" in found["run"]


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


# --- a stable release: release.yml ---


STABLE_TAG, STABLE_VERSION = "v0.3.0", "0.3.0"
RC_VERSION = "0.3.0rc1"  # RUN_TAG's
PUBLISH_IF = "needs.validate.outputs.publish == 'true' && needs.validate.outputs.kind == 'stable'"
NOT_RECOVERED = "steps.lookup.outputs.recovered == 'false'"
STABLE_TAG_REF = f"GET repos/{RUN_REPO}/git/ref/tags/{STABLE_TAG}"
CREATE = f"POST repos/{RUN_REPO}/releases"
UPLOADS = f"POST https://uploads.github.com/repos/{RUN_REPO}/releases/{RUN_ID}/assets?name=*"
UNRESERVED = "benchhand-gizmo"  # no PyPI project of benchhand has this name
SAFE_RULESET = {
    "id": 1,
    "name": "release-tags",
    "target": "tag",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~ALL"], "exclude": []}},
    "rules": [{"type": "update"}, {"type": "deletion"}],
}
RULESET_ROUTES = {
    f"GET repos/{RUN_REPO}/rulesets?includes_parents=true&targets=tag&per_page=100": [
        {"id": 1, "target": "tag"}
    ],
    f"GET repos/{RUN_REPO}/rulesets/1?includes_parents=true": SAFE_RULESET,
}


def stable_release(draft: bool, prerelease: bool = False, immutable: bool | None = None) -> dict:
    """The stable release as the API answers it; a published one is immutable unless told otherwise."""
    fixed = not draft if immutable is None else immutable
    return release(draft, prerelease) | {"tag_name": STABLE_TAG, "id": int(RUN_ID), "immutable": fixed}


def without_immutable() -> dict:
    found = stable_release(draft=False)
    del found["immutable"]
    return found


MUTABLE = [
    stable_release(draft=False, immutable=False),
    stable_release(draft=False) | {"immutable": None},
    stable_release(draft=False) | {"immutable": "true"},
    without_immutable(),
]


def tag_at(sha: str) -> dict:
    return {"ref": f"refs/tags/{STABLE_TAG}", "object": {"type": "commit", "sha": sha}}


def stable_env(tmp_path: Path, bin_dir: Path) -> dict[str, str]:
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "PYTHONPATH": str(ROOT / "tools" / "release"),
        "TAG": STABLE_TAG,
        "KIND": "stable",
        "VERSION": STABLE_VERSION,
        "SHA": RUN_SHA,
        "GH_REPO": RUN_REPO,
        "RELEASE_ID": RUN_ID,
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
    }


def run_stable_step(
    tmp_path: Path, run: str, routes: dict, after: dict | None = None, files: dict[str, bytes] | None = None
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run one of release.yml's steps against the fake API, from a directory holding `files`."""
    put(tmp_path, files or {})
    bin_dir = install_fake_gh(tmp_path, {"patched": False, "routes": routes, "after": after or {}})
    done = subprocess.run(
        ["bash", "-c", run],
        cwd=tmp_path,
        env={**os.environ, **stable_env(tmp_path, bin_dir)},
        capture_output=True,
        text=True,
        check=False,
    )
    return done, logged_calls(bin_dir)


@pytest.mark.parametrize("job_name", ["build", "smoke"])
def test_the_build_and_the_smoke_only_read_the_repository(job_name: str) -> None:
    assert JOBS[job_name]["permissions"] == {"contents": "read"}


def test_nothing_is_published_unless_a_passed_candidate_has_the_stable_tags_tree() -> None:
    provenance = JOBS["provenance"]
    assert provenance["uses"] == "./.github/workflows/release-provenance.yml"
    assert provenance["with"] == {
        "tag": "${{ needs.validate.outputs.tag }}",
        "sha": "${{ needs.validate.outputs.sha }}",
    }
    assert provenance["if"] == "github.event_name == 'push' && needs.validate.outputs.kind == 'stable'"
    assert STABLE_RELEASE["needs"] == ["validate", "provenance", "smoke"]
    assert STABLE_RELEASE["if"] == PUBLISH_IF
    assert JOBS["build"]["needs"] == ["validate"]


# The build: the workspace, then each PyPI project of its own from its folder, on a tree with a package of every
# project (tests/_pypi_tree.py). A stand-in `uv` writes the wheel and the sdist each `uv build` would.

FAKE_UV = """\
import io, json, os, pathlib, sys, tarfile, tomllib, zipfile
here = pathlib.Path(__file__).parent
if sys.argv[1:3] == ["python", "find"]:
    print("/fake/python-of-" + (pathlib.Path.cwd().name or "root"))
    sys.exit(0)
with (here / "uv-calls").open("a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
with (here / "uv-epochs").open("a") as log:
    log.write(json.dumps(os.environ.get("SOURCE_DATE_EPOCH")) + "\\n")
args = sys.argv[1:]
out = pathlib.Path(args[args.index("--out-dir") + 1])
out.mkdir(exist_ok=True)
(out / ".gitignore").write_text("*")
if "--all-packages" in args:
    members = tomllib.loads(pathlib.Path("pyproject.toml").read_text())["tool"]["uv"]["workspace"]["members"]
    folders = [pathlib.Path(m) for m in members]
else:
    folders = [pathlib.Path(args[1])]
with (here / "uv-platforms").open("a") as log:
    log.write(json.dumps(os.environ.get("BENCHHAND_WHEEL_PLATFORM")) + "\\n")
platform = os.environ.get("BENCHHAND_WHEEL_PLATFORM")
# The tag the hook gives the platform: WHEEL_PLATFORMS's, from the tree's copy of tools/release (PYTHONPATH).
from release_gate.pypi import WHEEL_PLATFORMS
tags = {key: tag for platforms in WHEEL_PLATFORMS.values() for key, tag in platforms.items()}
tag = tags[platform] if platform else "any"
for folder in folders:
    project = tomllib.loads((folder / "pyproject.toml").read_text())["project"]
    name, version = project["name"], project["version"]
    stem, meta = name.replace("-", "_"), f"Name: {name}\\nVersion: {version}\\n".encode()
    if "--sdist" not in args:
        with zipfile.ZipFile(out / f"{stem}-{version}-py3-none-{tag}.whl", "w") as wheel:
            wheel.writestr(f"{stem}-{version}.dist-info/METADATA", meta)
    if "--wheel" not in args:
        with tarfile.open(out / f"{stem}-{version}.tar.gz", "w:gz") as sdist:
            info = tarfile.TarInfo(f"{stem}-{version}/PKG-INFO")
            info.size = len(meta)
            sdist.addfile(info, io.BytesIO(meta))
"""


# Stands in for `python3` in the build step: records the SOURCE_DATE_EPOCH `release_gate stamp` starts with (it builds
# wheels itself, to hash them) and then runs the real interpreter.
FAKE_PYTHON3 = """\
import json, os, pathlib, sys
if sys.argv[1:4] == ["-m", "release_gate", "stamp"]:
    with (pathlib.Path(__file__).parent / "stamp-epochs").open("a") as log:
        log.write(json.dumps(os.environ.get("SOURCE_DATE_EPOCH")) + "\\n")
os.execv(__REAL__, [__REAL__, *sys.argv[1:]])
"""


def built_tree(tmp_path: Path, without: str | None = None) -> Path:
    """write_tree's tree with a copy of tools/release in it, so every release_gate command of the build step works
    on that tree (its default root) and never on this checkout."""
    tree = write_tree(tmp_path / "tree", without=without)
    shutil.copytree(
        ROOT / "tools" / "release", tree / "tools" / "release", ignore=shutil.ignore_patterns("__pycache__")
    )
    return tree


def run_build(
    tree: Path, tmp_path: Path, version: str = STABLE_VERSION
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Runs the build step at `version` (the stable release's by default) on `tree` with the stand-in `uv`."""
    build = next(s for s in steps(JOBS["build"]) if "uv build --all-packages" in str(s.get("run", "")))
    bin_dir = tmp_path / "uv-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(f"#!{sys.executable}\n{FAKE_UV}", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    fake_python3 = FAKE_PYTHON3.replace("__REAL__", repr(sys.executable))
    (bin_dir / "python3").write_text(f"#!{sys.executable}\n{fake_python3}", encoding="utf-8")
    (bin_dir / "python3").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "VERSION": version}
    env.pop("SOURCE_DATE_EPOCH", None)
    env["PYTHONPATH"] = build["env"]["PYTHONPATH"]
    done = subprocess.run(
        ["bash", "-c", build["run"]], cwd=tree, env=env, capture_output=True, text=True, check=False
    )
    log = bin_dir / "uv-calls"
    calls = (
        [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    )
    return done, calls


def test_the_build_makes_every_pypi_project_the_tree_has_a_package_of(tmp_path: Path) -> None:
    tree = built_tree(tmp_path)
    done, calls = run_build(tree, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert [call[1] for call in calls] == [
        "--all-packages",
        *["tools/celcheck"] * (1 + len(WHEEL_PLATFORMS["benchhand-celcheck"])),
        "providers/flatmat",
        "providers/solver-calculix",
        "providers/topopt-scikit",
        "providers/dynamics-mujoco",
    ]
    built = sorted(p.name for p in (tree / "dist").iterdir())
    assert built == sorted(name.rsplit("/", 1)[1] for name in release_files(STABLE_VERSION))


def test_a_build_without_a_package_of_a_project_passes_and_never_builds_it(tmp_path: Path) -> None:
    # A candidate builds what the tree has; only the stable release needs every project (the inventory step).
    tree = built_tree(tmp_path, without="benchhand-topopt-scikit")
    done, calls = run_build(tree, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "providers/topopt-scikit" not in [call[1] for call in calls]


# The uv the build uses is the one mise.toml pins, the uv the preflight (`mise exec -- uv build`) runs.


def pin_uv(mise_toml: str | None, tmp_path: Path) -> tuple[subprocess.CompletedProcess[str], str]:
    """Runs the build job's uv-pin step in a directory whose mise.toml has the given text (None: no file); returns
    the result and what the step wrote to GITHUB_OUTPUT."""
    work = tmp_path / "pin"
    work.mkdir()
    if mise_toml is not None:
        (work / "mise.toml").write_text(mise_toml, encoding="utf-8")
    done = run_step(step(JOBS["build"], "uv-pin")["run"], {}, tmp_path, cwd=work)
    return done, (tmp_path / "github-output").read_text(encoding="utf-8")


def test_the_uv_pin_step_outputs_the_version_mise_toml_pins(tmp_path: Path) -> None:
    done, output = pin_uv('[tools]\nuv = "0.14.0"\n', tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert output.split() == ["version=0.14.0"]


def test_the_uv_pin_step_outputs_the_version_of_the_repo_mise_toml(tmp_path: Path) -> None:
    expected = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))["tools"]["uv"]
    done = run_step(step(JOBS["build"], "uv-pin")["run"], {}, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "github-output").read_text(encoding="utf-8").split() == [f"version={expected}"]


@pytest.mark.parametrize(
    "mise_toml",
    [
        None,
        '[tools]\npython = "3.13"\n',
        "[settings]\nexperimental = true\n",
        '[tools]\nuv = "latest"\n',
        '[tools]\nuv = ">=0.14"\n',
        '[tools]\nuv = "0.14"\n',
        '[tools]\nuv = "0.14.0-rc.1"\n',
        '[tools]\nuv = ["0.14.0"]\n',
        '[tools]\nuv = { version = "0.14.0" }\n',
        "[tools\n",
    ],
    ids=[
        "no-file",
        "no-key",
        "no-tools",
        "latest",
        "range",
        "short",
        "prerelease",
        "list",
        "table",
        "bad-toml",
    ],
)
def test_the_uv_pin_step_fails_unless_mise_tomls_uv_is_an_exact_version(
    mise_toml: str | None, tmp_path: Path
) -> None:
    done, output = pin_uv(mise_toml, tmp_path)
    assert done.returncode != 0, done.stdout
    assert output == ""


def test_the_build_sets_up_the_uv_the_pin_step_read_and_reads_it_first() -> None:
    build = steps(JOBS["build"])
    setup = next(
        i for i, item in enumerate(build) if str(item.get("uses", "")).startswith("astral-sh/setup-uv@")
    )
    assert build[setup]["with"]["version"] == "${{ steps.uv-pin.outputs.version }}"
    assert [item.get("id") for item in build].index("uv-pin") < setup


def uv_epochs(tmp_path: Path, log_name: str = "uv-epochs") -> list[str | None]:
    """The SOURCE_DATE_EPOCH each `uv build` of run_build saw, in call order (log_name `stamp-epochs`: the one
    `release_gate stamp` started with)."""
    log = tmp_path / "uv-bin" / log_name
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def test_every_uv_build_sees_the_epoch_check_published_builds_with(tmp_path: Path) -> None:
    # Unchanged own projects then build the bytes the preflight (release_gate check-published) compared with PyPI.
    tree = built_tree(tmp_path)
    done, calls = run_build(tree, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(calls) > 1  # the workspace and each own project
    assert uv_epochs(tmp_path) == [SOURCE_DATE_EPOCH] * len(calls)
    # `stamp` builds wheels of its own, so it needs the epoch too.
    assert uv_epochs(tmp_path, "stamp-epochs") == [SOURCE_DATE_EPOCH]


@pytest.mark.parametrize(
    "epoch", ["", "now", "1580601600.5", "-1", "15806 01600", "1580601600\n", "\n", "²"], ids=repr
)
def test_a_build_whose_epoch_is_not_all_digits_fails_before_any_uv_build(epoch: str, tmp_path: Path) -> None:
    tree = built_tree(tmp_path)
    published = tree / "tools" / "release" / "release_gate" / "published.py"
    # The last assignment in the module wins, whatever spelling the constant's own line has.
    published.write_text(
        published.read_text(encoding="utf-8") + f"\nSOURCE_DATE_EPOCH = {epoch!r}\n", encoding="utf-8"
    )
    done, calls = run_build(tree, tmp_path)
    assert done.returncode != 0, done.stdout
    assert calls == []


def test_the_build_logs_the_interpreter_uv_finds_at_the_root_and_in_each_own_folder(tmp_path: Path) -> None:
    # No UV_PYTHON: each project's .python-version decides, as in the preflight, so a difference must show in the log.
    tree = built_tree(tmp_path)
    done, calls = run_build(tree, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    own = list(dict.fromkeys(call[1] for call in calls if call[1] != "--all-packages"))
    found = re.findall(r"/fake/python-of-\S+", done.stdout)
    assert found == ["/fake/python-of-" + tree.name, *("/fake/python-of-" + Path(f).name for f in own)]


@pytest.mark.parametrize("version", [RC_VERSION, STABLE_VERSION], ids=["rc", "stable"])
def test_both_tag_builds_build_celchecks_sdist_and_one_wheel_per_platform(
    version: str, tmp_path: Path
) -> None:
    # The real tools/celcheck/pyproject.toml (bhn-qffyw): every release builds and publishes benchhand-celcheck, its
    # sdist and then one wheel per platform of WHEEL_PLATFORMS, each with BENCHHAND_WHEEL_PLATFORM set to it.
    tree = built_tree(tmp_path)
    shutil.copy(
        ROOT / "tools" / "celcheck" / "pyproject.toml", tree / "tools" / "celcheck" / "pyproject.toml"
    )
    done, calls = run_build(tree, tmp_path, version)
    assert done.returncode == 0, f"{version}: {done.stdout}{done.stderr}"
    platforms = WHEEL_PLATFORMS["benchhand-celcheck"]
    celcheck = [call[2] for call in calls if call[1] == "tools/celcheck"]
    assert celcheck == ["--sdist", *["--wheel"] * len(platforms)]
    seen = [json.loads(line) for line in (tmp_path / "uv-bin" / "uv-platforms").read_text().splitlines()]
    assert [platform for platform in seen if platform is not None] == list(platforms)
    assert sorted(path.name for path in (tree / "dist").glob("benchhand_celcheck-*")) == sorted(
        name.rsplit("/", 1)[1] for name in project_files("benchhand-celcheck", celcheck_version())
    )


def celcheck_version() -> str:
    """The version of the real tools/celcheck/pyproject.toml."""
    document = tomllib.loads((ROOT / "tools" / "celcheck" / "pyproject.toml").read_text(encoding="utf-8"))
    return document["project"]["version"]


def test_the_build_sets_up_the_go_that_mise_pins_with_its_lock_and_no_cache() -> None:
    [go] = [s for s in steps(JOBS["build"]) if str(s.get("uses", "")).startswith("jdx/mise-action@")]
    assert go["with"] == {"version": "2026.12.7", "install_args": "go", "cache": False}
    assert go["env"] == {"MISE_LOCKED": "1"}


def test_the_build_names_the_wheel_platform_variable_of_release_gate_and_the_celcheck_hook() -> None:
    build = next(s for s in steps(JOBS["build"]) if "uv build --all-packages" in str(s.get("run", "")))
    assert f'{WHEEL_PLATFORM_ENV}="${{platform}}" uv build' in build["run"]


def test_the_build_refuses_a_package_with_no_benchhand_pypi_project_before_any_release(
    tmp_path: Path,
) -> None:
    tree = built_tree(tmp_path)
    (tree / "packages" / "benchhand-gizmo").mkdir()
    text = f'[project]\nname = "{UNRESERVED}"\nversion = "0.0.0"\ndependencies = []\n'
    (tree / "packages" / "benchhand-gizmo" / "pyproject.toml").write_text(text, encoding="utf-8")
    (tree / "pyproject.toml").write_text(
        (tree / "pyproject.toml")
        .read_text(encoding="utf-8")
        .replace("members = [", 'members = ["packages/benchhand-gizmo", '),
        encoding="utf-8",
    )
    done, _ = run_build(tree, tmp_path)
    assert done.returncode == 1
    assert f"{UNRESERVED} is not a PyPI project of benchhand" in done.stderr


FAKE_UV_TOOL = """\
import json, os, pathlib, sys
here = pathlib.Path(__file__).parent
(here / "tool-install").write_text(json.dumps(sys.argv[1:]))
bin_dir = pathlib.Path(os.environ["UV_TOOL_BIN_DIR"])
bin_dir.mkdir(parents=True, exist_ok=True)
(bin_dir / "benchhand").write_text(f"#!/bin/sh\\necho {os.environ['VERSION']}\\n")
(bin_dir / "benchhand").chmod(0o755)
"""


def run_smoke_install(
    tmp_path: Path, drop: str | None = None
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """The smoke job's install step from a tree holding the stable release's wheels, with a fake ``uv`` that records
    its arguments, and the run; `drop` names a wheel of the release (a glob of ``dist``) that is left out first."""
    tree = built_tree(tmp_path)
    put(tree, release_files(STABLE_VERSION))
    for wheel in sorted((tree / "dist").glob(drop)) if drop else []:
        wheel.unlink()
    install = next(s for s in steps(JOBS["smoke"]) if "uv tool install" in str(s.get("run", "")))
    bin_dir = tmp_path / "uv-bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(f"#!{sys.executable}\n{FAKE_UV_TOOL}", encoding="utf-8")
    (bin_dir / "uv").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "VERSION": STABLE_VERSION}
    env |= {"PYTHONPATH": install["env"]["PYTHONPATH"], "RUNNER_TEMP": str(tmp_path / "runner")}
    done = subprocess.run(
        ["bash", "-c", install["run"]], cwd=tree, env=env, capture_output=True, text=True, check=False
    )
    return done, bin_dir


def test_the_smoke_install_leaves_out_each_project_built_from_a_folder_of_its_own(tmp_path: Path) -> None:
    # A provider of its own runs in an environment the host builds for it; topopt-scikit needs Python 3.13 and
    # would fail an install on 3.12.
    done, bin_dir = run_smoke_install(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    argv = json.loads((bin_dir / "tool-install").read_text(encoding="utf-8"))
    extras = [argv[i + 1].removeprefix("./") for i, arg in enumerate(argv) if arg == "--with"]
    assert argv[:5] == ["tool", "install", "--python", "3.12", "./benchhand-0.3.0-py3-none-any.whl"]
    # benchhand depends on benchhand-celcheck (bhn-1nxul): the one wheel of it that this runner takes goes in by path.
    assert sorted(wheel.split("-")[0] for wheel in extras) == sorted(
        [*(name.replace("-", "_") for name in WORKSPACE if name != "benchhand"), "benchhand_celcheck"]
    )
    (celcheck,) = [wheel for wheel in extras if wheel.startswith("benchhand_celcheck-")]
    assert "manylinux_2_17_x86_64" in celcheck, celcheck


def test_the_smoke_install_fails_before_uv_without_the_release_wheel_of_the_tool_for_this_runner(
    tmp_path: Path,
) -> None:
    # The other platforms' wheels stay and an index could hold a copy of the tool at its version: uv would take it
    # for the one the release lacks, so the step refuses before it runs uv.
    done, bin_dir = run_smoke_install(tmp_path, drop="benchhand_celcheck-*-manylinux_2_17_x86_64.*.whl")
    assert done.returncode != 0, done.stdout + done.stderr
    assert not (bin_dir / "tool-install").exists()


# The release job, step by step as the runner runs it: each `run` step in turn, skipping one whose `if` reads a
# step output as false, stopping at the first that fails. A `uses` step only records that it would run.


def runs(condition: str | None, outputs: dict[str, dict[str, str]]) -> bool:
    if condition is None:
        return True
    left, op, right = condition.split(" ", 2)
    _, step_id, _, key = left.split(".")
    value = outputs.get(step_id, {}).get(key, "")
    return (value == right.strip("'")) == (op == "==")


def expand(value: str, outputs: dict[str, dict[str, str]], needs: dict[str, str]) -> str:
    for step_id, found in outputs.items():
        for key, item in found.items():
            value = value.replace(f"${{{{ steps.{step_id}.outputs.{key} }}}}", item)
    for key, item in needs.items():
        value = value.replace(f"${{{{ {key} }}}}", item)
    return value.replace("${{ github.token }}", "token")


def run_job(
    job: dict, cwd: Path, bin_dir: Path, needs: dict[str, str] | None = None
) -> tuple[str | None, dict[str, dict[str, str]], list[str]]:
    """The id of the step that failed (None when the job passed), each step's outputs, and the `uses` steps that
    would have run."""
    outputs: dict[str, dict[str, str]] = {}
    used: list[str] = []
    for n, item in enumerate(steps(job)):
        if not runs(item.get("if"), outputs) or item.get("name") == "The checkout is the event's commit":
            continue
        if "uses" in item:
            used.append(item["uses"].split("@")[0])
            continue
        output = cwd / f"output-{n}"
        output.write_text("", encoding="utf-8")
        env = {**os.environ, **stable_env(cwd, bin_dir), "GITHUB_OUTPUT": str(output)}
        env |= {key: expand(str(value), outputs, needs or {}) for key, value in item.get("env", {}).items()}
        env["PYTHONPATH"] = str(ROOT / "tools" / "release")
        done = subprocess.run(
            ["bash", "-c", item["run"]], cwd=cwd, env=env, capture_output=True, text=True, check=False
        )
        (cwd / "log").open("a", encoding="utf-8").write(done.stdout + done.stderr)
        if done.returncode != 0:
            return item.get("id", item.get("name")), outputs, used
        found = dict(
            line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines() if "=" in line
        )
        outputs[item.get("id", str(n))] = found
    return None, outputs, used


def job_output(job: dict, outputs: dict[str, dict[str, str]]) -> str:
    """The job's `id` output: its expression's first step output that is set, as `a || b` reads."""
    expression = job["outputs"]["id"].removeprefix("${{ ").removesuffix(" }}")
    for term in expression.split(" || "):
        _, step_id, _, key = term.split(".")
        if outputs.get(step_id, {}).get(key):
            return outputs[step_id][key]
    return ""


SCHEMAS = {
    "release-schemas/benchhand-schemas-v0.3.0.tar.gz": b"schemas",
    "release-schemas/SCHEMAS-SHA256SUMS": b"",
}


def runner_dir(tmp_path: Path, name: str, without: str | None = None) -> Path:
    """A fresh runner's workspace for the release job: the checkout under src, and the build's two artifacts."""
    cwd = tmp_path / name
    write_tree(cwd / "src")
    schemas = dict(SCHEMAS)
    schemas["release-schemas/SCHEMAS-SHA256SUMS"] = (
        f"{hashlib.sha256(b'schemas').hexdigest()}  benchhand-schemas-v0.3.0.tar.gz\n".encode()
    )
    put(cwd, release_files(STABLE_VERSION, without=without) | schemas)
    return cwd


def job_assets(cwd: Path) -> list[dict]:
    """The assets the release job uploads from `cwd`, SHA256SUMS as its checksum step writes it, with digests."""
    sums = subprocess.run(
        ["bash", "-c", "cd dist && sha256sum -- *"], cwd=cwd, capture_output=True, check=True
    ).stdout
    files = {p.name: p.read_bytes() for d in ("dist", "release-schemas") for p in (cwd / d).iterdir()}
    files["SHA256SUMS"] = sums
    return [
        {"id": n, "name": name, "state": "uploaded", "digest": sha256(data)}
        for n, (name, data) in enumerate(files.items())
    ]


def job_routes(assets: list[dict], patch: dict, published: dict | None = None) -> dict:
    """The API under the release job: no release of the tag until the PATCH, then the published one."""
    after_release = stable_release(draft=False) if published is None else published
    return {
        "patched": False,
        "routes": {
            STABLE_TAG_REF: tag_at(RUN_SHA),
            LIST: listed(),
            CREATE: stable_release(draft=True),
            UPLOADS: {"name": "uploaded"},
            f"GET {BY_RUN_ID}": stable_release(draft=True),
            f"GET {BY_RUN_ID}/assets": assets,
            f"PATCH {BY_RUN_ID}": patch,
        }
        | RULESET_ROUTES,
        "after": {
            LIST: listed(after_release),
            f"GET {BY_RUN_ID}": after_release,
            f"GET {BY_RUN_ID}/assets": assets,
        },
    }


def writes_of(calls: list[list[str]]) -> list[list[str]]:
    return [call for call in calls if "-X" in call]


@needs_jq
def test_a_stable_release_with_every_project_is_published_and_its_id_reaches_pypi(tmp_path: Path) -> None:
    cwd = runner_dir(tmp_path, "run")
    bin_dir = install_fake_gh(tmp_path, job_routes(job_assets(cwd), stable_release(draft=False)))
    failed, outputs, used = run_job(STABLE_RELEASE, cwd, bin_dir)
    assert failed is None, (cwd / "log").read_text(encoding="utf-8")
    assert job_output(STABLE_RELEASE, outputs) == RUN_ID
    assert "actions/attest" in used
    calls = logged_calls(bin_dir)
    assert len([c for c in writes_of(calls) if "POST" in c and f"repos/{RUN_REPO}/releases" in c]) == 1
    assert len(patches(calls)) == 1


@needs_jq
@pytest.mark.parametrize("published", MUTABLE)
def test_a_stable_release_that_is_not_immutable_after_publication_fails_the_job(
    published: dict, tmp_path: Path
) -> None:
    # The assets match, so only `immutable` fails it; the PyPI job, which needs this one, never starts.
    cwd = runner_dir(tmp_path, "run")
    bin_dir = install_fake_gh(tmp_path, job_routes(job_assets(cwd), published, published))
    failed, _, _ = run_job(STABLE_RELEASE, cwd, bin_dir)
    assert failed == "publish"
    log = (cwd / "log").read_text(encoding="utf-8")
    assert "after publication" in log and "not the immutable release v0.3.0" in log
    assert len(patches(logged_calls(bin_dir))) == 1
    assert sleeps_of(bin_dir) == ["2"] * 4
    assert len(release_reads(logged_calls(bin_dir))) == 5


def release_reads(calls: list[list[str]]) -> list[list[str]]:
    """The reads of the release by its id after the PATCH that published it."""
    after = calls[next(n for n, call in enumerate(calls) if "PATCH" in call) + 1 :]
    return [call for call in after if BY_RUN_ID in call and "-X" not in call]


def sleeps_of(bin_dir: Path) -> list[str]:
    log = bin_dir / "sleeps"
    return log.read_text(encoding="utf-8").split() if log.exists() else []


@needs_jq
def test_a_stable_release_that_turns_immutable_on_the_second_read_is_published(tmp_path: Path) -> None:
    # GitHub may set `immutable` a moment after it publishes; the job reads again, 2 s later.
    cwd = runner_dir(tmp_path, "run")
    state = job_routes(job_assets(cwd), stable_release(draft=False))
    state["after"][f"GET {BY_RUN_ID}"] = {
        "sequence": [stable_release(draft=False, immutable=False), stable_release(draft=False)]
    }
    bin_dir = install_fake_gh(tmp_path, state)
    failed, outputs, _ = run_job(STABLE_RELEASE, cwd, bin_dir)
    assert failed is None, (cwd / "log").read_text(encoding="utf-8")
    assert job_output(STABLE_RELEASE, outputs) == RUN_ID
    assert sleeps_of(bin_dir) == ["2"]
    assert len(patches(logged_calls(bin_dir))) == 1


@needs_jq
@pytest.mark.parametrize("missing", ["benchhand-core", "benchhand-celcheck"])
def test_a_stable_release_missing_a_pypi_project_stops_before_the_draft_is_created(
    missing: str, tmp_path: Path
) -> None:
    cwd = runner_dir(tmp_path, "run", without=missing)
    bin_dir = install_fake_gh(tmp_path, job_routes(job_assets(cwd), stable_release(draft=False)))
    failed, _, used = run_job(STABLE_RELEASE, cwd, bin_dir)
    assert failed == "inventory"
    platforms = ", ".join(WHEEL_PLATFORMS.get(missing, {}))
    expected = f"one wheel for each of {platforms}" if platforms else "a wheel"
    assert f"{missing}: expected one sdist and {expected}, found []" in (cwd / "log").read_text(
        encoding="utf-8"
    )
    assert logged_calls(bin_dir) == []
    assert "actions/attest" not in used


@needs_jq
def test_a_publication_whose_response_was_lost_is_taken_back_on_a_rerun_and_reaches_pypi(
    tmp_path: Path,
) -> None:
    first = runner_dir(tmp_path, "attempt-1")
    assets = job_assets(first)
    bin_dir = install_fake_gh(tmp_path, job_routes(assets, {"lose": True}))
    failed, _, _ = run_job(STABLE_RELEASE, first, bin_dir)
    assert failed == "publish"
    assert len(patches(logged_calls(bin_dir))) == 1
    before = len(logged_calls(bin_dir))

    # The rerun: a fresh runner with the same artifacts, against the API the PATCH changed.
    second = runner_dir(tmp_path, "attempt-2")
    failed, outputs, used = run_job(STABLE_RELEASE, second, bin_dir)
    assert failed is None, (second / "log").read_text(encoding="utf-8")
    assert outputs["lookup"] == {"recovered": "true", "id": RUN_ID}
    assert "actions/attest" not in used
    rerun = logged_calls(bin_dir)[before:]
    assert writes_of(rerun) == []
    assert not any("uploads.github.com" in arg for call in rerun for arg in call)

    # The PyPI job gets that id and finds the published release with these files.
    release_id = job_output(STABLE_RELEASE, outputs)
    assert release_id == RUN_ID
    pypi_dir = runner_dir(tmp_path, "pypi")
    shutil.rmtree(pypi_dir / "release-schemas")
    verify = step(PYPI, "verify")
    env = {**os.environ, **stable_env(pypi_dir, bin_dir), "RELEASE_ID": release_id, "GH_TOKEN": "token"}
    done = subprocess.run(
        ["bash", "-c", verify["run"]], cwd=pypi_dir, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert writes_of(logged_calls(bin_dir)[before:]) == []


@needs_jq
@pytest.mark.parametrize(
    ("published", "assets", "says"),
    [
        (
            stable_release(draft=False) | {"target_commitish": "b" * 40},
            None,
            "not the immutable full release",
        ),
        (stable_release(draft=False, immutable=False), None, "not the immutable full release"),
        (stable_release(draft=False, prerelease=True), None, "not the immutable full release"),
        (stable_release(draft=False) | {"immutable": None}, None, "not the immutable full release"),
        (stable_release(draft=False) | {"immutable": "true"}, None, "not the immutable full release"),
        (stable_release(draft=False), "wrong-digest", "doesn't carry exactly this run's assets"),
        (stable_release(draft=False), "missing", "doesn't carry exactly this run's assets"),
    ],
)
def test_a_published_release_that_is_not_exactly_this_runs_is_never_taken_back(
    published: dict, assets: str | None, says: str, tmp_path: Path
) -> None:
    cwd = runner_dir(tmp_path, "rerun")
    listed_assets = job_assets(cwd)
    if assets == "wrong-digest":
        listed_assets[0]["digest"] = sha256(b"other bytes")
    elif assets == "missing":
        listed_assets = listed_assets[1:]
    state = job_routes(listed_assets, stable_release(draft=False), published)
    state["patched"] = True  # an earlier attempt published it
    bin_dir = install_fake_gh(tmp_path, state)
    failed, outputs, _ = run_job(STABLE_RELEASE, cwd, bin_dir)
    assert failed == "lookup"
    assert says in (cwd / "log").read_text(encoding="utf-8")
    assert job_output(STABLE_RELEASE, outputs) == ""
    assert writes_of(logged_calls(bin_dir)) == []


@needs_jq
def test_a_wheel_removed_between_the_last_asset_read_and_the_publication_never_reaches_pypi(
    tmp_path: Path,
) -> None:
    # GitHub has no conditional publish: the readback after the PATCH fails the job, so the PyPI job, which needs
    # it, never starts, and a rerun refuses the incomplete release.
    first = runner_dir(tmp_path, "attempt-1")
    assets = job_assets(first)
    state = job_routes(assets, stable_release(draft=False))
    wheel = next(a["name"] for a in assets if a["name"].endswith(".whl"))
    state["after"][f"GET {BY_RUN_ID}/assets"] = [a for a in assets if a["name"] != wheel]
    bin_dir = install_fake_gh(tmp_path, state)
    failed, _, _ = run_job(STABLE_RELEASE, first, bin_dir)
    assert failed == "publish"
    assert "after publication" in (first / "log").read_text(encoding="utf-8")
    # The PyPI job needs the release job to pass: it starts only when that job succeeded, never after a failed one.
    assert not pypi_starts("stable", "skipped", "failure")
    second = runner_dir(tmp_path, "attempt-2")
    failed, _, _ = run_job(STABLE_RELEASE, second, bin_dir)
    assert failed == "lookup"


@needs_jq
@pytest.mark.parametrize(
    "found",
    [[stable_release(draft=True)], [stable_release(draft=False), stable_release(draft=False) | {"id": 43}]],
)
def test_a_draft_or_two_releases_of_the_tag_are_never_taken_back(found: list[dict], tmp_path: Path) -> None:
    lookup = step(STABLE_RELEASE, "lookup")["run"]
    done, calls = run_stable_step(tmp_path, lookup, {STABLE_TAG_REF: tag_at(RUN_SHA), LIST: listed(*found)})
    assert done.returncode == 1
    assert f"{STABLE_TAG} already has a release this run didn't publish" in done.stdout
    assert "recovered" not in output(tmp_path)
    assert writes_of(calls) == []


@needs_jq
def test_the_lookup_of_a_tag_with_no_release_lets_the_job_create_it(tmp_path: Path) -> None:
    lookup = step(STABLE_RELEASE, "lookup")["run"]
    done, calls = run_stable_step(tmp_path, lookup, {STABLE_TAG_REF: tag_at(RUN_SHA), LIST: listed()})
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "github-output").read_text(encoding="utf-8") == "recovered=false\n"
    assert writes_of(calls) == []


def test_every_tags_pypi_job_shares_one_group_that_never_cancels_a_running_upload() -> None:
    # A project of its own keeps its version across tags of both kinds; one fixed group keeps a second tag's job from
    # planning while the first one uploads, and covers the whole job, the check through the confirmation.
    assert PYPI["concurrency"] == {"group": "pypi-publish", "cancel-in-progress": False}
    assert not any("concurrency" in item for item in steps(PYPI))
    order = [s.get("id") or s.get("uses", "").split("@")[0] for s in steps(PYPI)]
    assert order[order.index("plan") + 1] == "pypa/gh-action-pypi-publish"


def test_pypi_gets_its_upload_only_after_the_github_release_is_published() -> None:
    assert PYPI["needs"] == ["validate", "release-rc", "release"]
    assert STABLE_RELEASE["outputs"] == {"id": "${{ steps.lookup.outputs.id || steps.draft.outputs.id }}"}
    assert RC_RELEASE["outputs"] == {"id": RELEASE_ID}
    order = [s.get("id") or s.get("uses", "").split("@")[0] for s in steps(PYPI)]
    assert order[-6:] == [
        "verify",
        "astral-sh/setup-uv",
        "package-contents",
        "plan",
        "pypa/gh-action-pypi-publish",
        "confirm",
    ]
    # Only the release job of the tag's kind ran, so only its id is set.
    assert (
        step(PYPI, "verify")["env"]["RELEASE_ID"]
        == "${{ needs.release-rc.outputs.id || needs.release.outputs.id }}"
    )
    assert PYPI["env"]["KIND"] == "${{ needs.validate.outputs.kind }}"


def test_the_package_check_is_the_steps_last_command_so_its_failure_fails_the_step_and_the_job() -> None:
    """Reads the step's script and its place in the job instead of running it under bash (a bash subprocess made
    this an integration test). A step's status is its last command's, and `set -e` stops it at any earlier failure,
    so the check's exit code is the step's when the script is `set -euo pipefail` and one plain command: no
    `|| true`, pipe or `;` after it. Nothing after the step runs past its failure unless it names `always()`,
    `failure()` or `cancelled()`."""
    check = step(PYPI, "package-contents")
    commands = [shlex.split(line) for line in check["run"].replace("\\\n", "").splitlines() if line.strip()]

    # The tool's version and date pins are renovate's; this holds the shape of the step.
    assert len(commands) == 2
    assert commands[0] == ["set", "-euo", "pipefail"]
    assert commands[1][:3] == ["uv", "tool", "run"]
    assert commands[1][-4:] == ["python", "-m", "ciwf.package_contents", "dists"]
    assert "continue-on-error" not in check
    assert "if" not in check
    assert "shell" not in check
    after = steps(PYPI)[steps(PYPI).index(check) + 1 :]
    assert [s.get("name") for s in after if "if" in s] == ["Upload to PyPI"]
    assert next(s for s in after if "if" in s)["if"] == "steps.plan.outputs.upload == 'true'"


def test_the_package_check_gets_block_mode_the_dist_directory_and_no_pythonpath() -> None:
    # The job's own PYTHONPATH points at tools/release; the step's env block replaces it with an empty one.
    assert PYPI["env"]["PYTHONPATH"]
    assert step(PYPI, "package-contents")["env"] == {
        "PYTHONPATH": "",
        "CIWF_MODE": "block",
        "CIWF_DIST_DIR": "${{ github.workspace }}/dist",
    }


def test_the_pypi_job_uses_the_trusted_publishers_environment_and_oidc_with_no_token() -> None:
    # PyPI's pending publisher names benchhand/benchhand, release.yml and the environment pypi. The action's pin is
    # pinact's (`task lint-workflows`), and no secret in release.yml is ci-no-secret-but-github-token's.
    assert PYPI["environment"]["name"] == "pypi"
    assert PYPI["permissions"] == {"contents": "read", "id-token": "write"}
    upload = next(s for s in steps(PYPI) if "pypa/gh-action-pypi-publish" in s.get("uses", ""))
    # The upload sends the plan's files only, and never skips a file it finds there unchecked.
    assert upload["if"] == "steps.plan.outputs.upload == 'true'"
    assert upload["with"]["packages-dir"] == "upload/"
    assert "skip-existing" not in upload["with"]
    assert "password" not in upload["with"]
    signing = {name for name, job in JOBS.items() if (job.get("permissions") or {}).get("id-token")}
    assert signing == {"release-rc", "release", "pypi"}  # each release job signs its attestation


def test_the_stable_release_is_checked_created_filled_and_published_in_that_order() -> None:
    assert [s.get("id") for s in steps(STABLE_RELEASE) if s.get("id")] == [
        "inventory",
        "lookup",
        "draft",
        "assets",
        "rulesets",
        "publish",
    ]
    attest = next(s for s in steps(STABLE_RELEASE) if "actions/attest" in s.get("uses", ""))
    for item in (
        attest,
        step(STABLE_RELEASE, "draft"),
        step(STABLE_RELEASE, "assets"),
        step(STABLE_RELEASE, "publish"),
    ):
        assert item["if"] == NOT_RECOVERED, item.get("id")
    assert {k: v for k, v in step(STABLE_RELEASE, "assets").items() if k != "if"} == step(
        RC_RELEASE, "assets"
    )
    assert step(STABLE_RELEASE, "rulesets") == step(RC_RELEASE, "rulesets")
    assert STABLE_RELEASE["env"]["SHA"] == SHA


# The stable draft: created once, by the release job, on the validated commit.


def draft_routes(listing: list[dict], created: dict | None = None, tag_sha: str = RUN_SHA) -> dict:
    made = stable_release(draft=True) if created is None else created
    return {STABLE_TAG_REF: tag_at(tag_sha), LIST: listing, CREATE: made}


def create_draft(tmp_path: Path, routes: dict) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    files = {"notes.md": b"benchhand 0.3.0\n"}
    return run_stable_step(tmp_path, step(STABLE_RELEASE, "draft")["run"], routes, files=files)


@needs_jq
def test_the_stable_draft_is_created_on_the_validated_commit_when_the_tag_has_no_release(
    tmp_path: Path,
) -> None:
    done, calls = create_draft(tmp_path, draft_routes(listed()))
    assert done.returncode == 0, done.stdout + done.stderr
    assert output(tmp_path) == f"id={RUN_ID}\n"
    [post] = writes(calls)
    assert {
        "POST",
        f"repos/{RUN_REPO}/releases",
        f"tag_name={STABLE_TAG}",
        f"target_commitish={RUN_SHA}",
    } <= set(post)
    assert "body=@notes.md" in post
    assert sent_flags(post) == {"draft": ["true"], "prerelease": ["false"]}


@needs_jq
@pytest.mark.parametrize("found", [stable_release(draft=True), stable_release(draft=False)])
def test_a_release_of_the_tag_made_since_the_lookup_gets_no_new_one_and_none_is_adopted(
    found: dict, tmp_path: Path
) -> None:
    done, calls = create_draft(tmp_path, draft_routes(listed(found)))
    assert done.returncode == 1
    assert f"{STABLE_TAG} already has a release" in done.stdout
    assert output(tmp_path) == ""
    assert writes(calls) == []


@needs_jq
def test_no_stable_draft_is_created_when_the_tag_no_longer_points_at_the_validated_commit(
    tmp_path: Path,
) -> None:
    done, calls = create_draft(tmp_path, draft_routes(listed(), tag_sha="b" * 40))
    assert done.returncode != 0
    assert lookups(calls) == []
    assert writes(calls) == []


@needs_jq
def test_a_failed_list_request_creates_no_stable_draft(tmp_path: Path) -> None:
    done, calls = create_draft(tmp_path, draft_routes(listed()) | {LIST: {"fail": True}})
    assert done.returncode != 0
    assert output(tmp_path) == ""
    assert writes(calls) == []


@needs_jq
@pytest.mark.parametrize(
    "created",
    [
        stable_release(draft=True, prerelease=True),
        stable_release(draft=False),
        stable_release(draft=True) | {"tag_name": "untagged-0123"},
        stable_release(draft=True) | {"target_commitish": "main"},
        stable_release(draft=True) | {"id": None},
    ],
)
def test_a_created_release_that_is_not_the_stable_draft_on_the_commit_gives_no_id(
    created: dict, tmp_path: Path
) -> None:
    done, _ = create_draft(tmp_path, draft_routes(listed(), created=created))
    assert done.returncode == 1
    assert f"creating the draft of {STABLE_TAG} returned" in done.stdout
    assert output(tmp_path) == ""


# The stable publication: a full release, the latest, only while its assets are the uploaded bytes.


def publish_stable(
    tmp_path: Path, assets: list[dict] | None = None, after: dict | None = None, tag_sha: str = RUN_SHA
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    listed_assets = uploaded() if assets is None else assets
    routes = {
        STABLE_TAG_REF: tag_at(tag_sha),
        f"GET {BY_RUN_ID}": stable_release(draft=True),
        f"GET {BY_RUN_ID}/assets": listed_assets,
        f"PATCH {BY_RUN_ID}": stable_release(draft=False),
    }
    later = {f"GET {BY_RUN_ID}": stable_release(draft=False), f"GET {BY_RUN_ID}/assets": listed_assets}
    run = step(STABLE_RELEASE, "publish")["run"]
    return run_stable_step(tmp_path, run, routes, after=later | (after or {}), files=JOB_FILES)


@needs_jq
def test_the_stable_release_is_published_as_the_latest_full_release_when_every_digest_matches(
    tmp_path: Path,
) -> None:
    done, calls = publish_stable(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    [patch] = patches(calls)
    assert {"make_latest=true", f"tag_name={STABLE_TAG}"} <= set(patch)
    assert sent_flags(patch) == {"draft": ["false"], "prerelease": ["false"]}


@needs_jq
@pytest.mark.parametrize("assets", [wrong_digest, no_digest, extra, missing, not_uploaded])
def test_no_stable_release_is_published_unless_its_assets_are_the_uploaded_bytes(
    assets: Callable[[], list[dict]], tmp_path: Path
) -> None:
    done, calls = publish_stable(tmp_path, assets())
    assert done.returncode == 1
    assert "doesn't carry exactly the built assets with their sha256 digests" in done.stdout
    assert patches(calls) == []


@needs_jq
def test_no_stable_release_is_published_when_the_tag_moved(tmp_path: Path) -> None:
    done, calls = publish_stable(tmp_path, tag_sha="b" * 40)
    assert done.returncode != 0
    assert patches(calls) == []


@needs_jq
def test_a_stable_release_left_a_prerelease_after_publication_fails_the_job(tmp_path: Path) -> None:
    done, calls = publish_stable(
        tmp_path, after={f"GET {BY_RUN_ID}": stable_release(draft=False, prerelease=True)}
    )
    assert done.returncode == 1
    assert "after publication" in done.stdout
    assert len(patches(calls)) == 1


# The PyPI upload: the inventory of the tag's kind, exactly the published release's wheels and sdists.


def release_assets(files: dict[str, bytes], version: str = STABLE_VERSION) -> list[dict]:
    """The published release's assets: the given wheels and sdists, the checksums and the schema archive."""
    others = {
        "SHA256SUMS": b"sums",
        f"benchhand-schemas-v{version}.tar.gz": b"schemas",
        "SCHEMAS-SHA256SUMS": b"s",
    }
    named = {path.rsplit("/", 1)[1]: data for path, data in files.items()} | others
    return [{"name": n, "state": "uploaded", "digest": sha256(d)} for n, d in named.items()]


def verify_pypi(
    tmp_path: Path,
    files: dict[str, bytes] | None = None,
    assets: list[dict] | None = None,
    record: dict | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    local = release_files(STABLE_VERSION) if files is None else files
    write_tree(tmp_path / "src")
    routes = {
        f"GET {BY_RUN_ID}": stable_release(draft=False) if record is None else record,
        f"GET {BY_RUN_ID}/assets": release_assets(local) if assets is None else assets,
    }
    return run_stable_step(tmp_path, step(PYPI, "verify")["run"], routes, files=local)


@needs_jq
def test_the_pypi_upload_may_start_when_its_files_are_the_published_releases_wheels_and_sdists(
    tmp_path: Path,
) -> None:
    done, _ = verify_pypi(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr


def changed_wheel() -> list[dict]:
    assets = release_assets(release_files(STABLE_VERSION))
    assets[0]["digest"] = sha256(b"another wheel under the same name")
    return assets


def an_extra_wheel() -> list[dict]:
    return [
        *release_assets(release_files(STABLE_VERSION)),
        {"name": "benchhand_sdk-0.3.0-py3-none-win_amd64.whl", "state": "uploaded", "digest": sha256(b"x")},
    ]


def no_sdist() -> list[dict]:
    return [a for a in release_assets(release_files(STABLE_VERSION)) if a["name"] != "benchhand-0.3.0.tar.gz"]


@needs_jq
@pytest.mark.parametrize("assets", [changed_wheel, an_extra_wheel, no_sdist])
def test_nothing_goes_to_pypi_unless_the_files_are_exactly_the_published_releases(
    assets: Callable[[], list[dict]], tmp_path: Path
) -> None:
    done, _ = verify_pypi(tmp_path, assets=assets())
    assert done.returncode == 1
    assert "nothing goes to PyPI" in done.stdout


@needs_jq
@pytest.mark.parametrize(
    "record",
    [
        stable_release(draft=True),
        stable_release(draft=False, prerelease=True),
        stable_release(draft=False) | {"tag_name": "v0.3.1"},
    ],
)
def test_nothing_goes_to_pypi_unless_the_github_release_is_the_published_stable_release(
    record: dict, tmp_path: Path
) -> None:
    done, _ = verify_pypi(tmp_path, record=record)
    assert done.returncode == 1
    assert "not the immutable published release v0.3.0; nothing goes to PyPI" in done.stdout


@needs_jq
@pytest.mark.parametrize("record", MUTABLE)
def test_nothing_goes_to_pypi_from_a_release_that_is_not_immutable(record: dict, tmp_path: Path) -> None:
    # Its assets match, but a mutable release's assets could change after this check.
    done, calls = verify_pypi(tmp_path, record=record)
    assert done.returncode == 1
    assert "not the immutable published release v0.3.0; nothing goes to PyPI" in done.stdout
    assert writes_of(calls) == []
    assert sleeps_of(tmp_path / "bin") == ["2"] * 4


@needs_jq
def test_the_pypi_upload_waits_for_a_release_that_turns_immutable_on_the_second_read(tmp_path: Path) -> None:
    sequence = {"sequence": [stable_release(draft=False, immutable=False), stable_release(draft=False)]}
    local = release_files(STABLE_VERSION)
    write_tree(tmp_path / "src")
    routes = {f"GET {BY_RUN_ID}": sequence, f"GET {BY_RUN_ID}/assets": release_assets(local)}
    done, calls = run_stable_step(tmp_path, step(PYPI, "verify")["run"], routes, files=local)
    assert done.returncode == 0, done.stdout + done.stderr
    assert sleeps_of(tmp_path / "bin") == ["2"]
    assert len([c for c in calls if BY_RUN_ID in c and not any(a.endswith("/assets") for a in c)]) == 2


@needs_jq
def test_nothing_goes_to_pypi_for_a_project_benchhand_has_not_reserved(tmp_path: Path) -> None:
    files = release_files(STABLE_VERSION) | project_files(UNRESERVED, STABLE_VERSION)
    done, calls = verify_pypi(tmp_path, files=files)
    assert done.returncode == 1
    assert f"{UNRESERVED} is not a PyPI project of benchhand" in done.stderr
    assert calls == []


@needs_jq
def test_nothing_goes_to_pypi_when_a_pypi_project_is_missing(tmp_path: Path) -> None:
    files = release_files(STABLE_VERSION, without="benchhand-flatmat")
    done, calls = verify_pypi(tmp_path, files=files)
    assert done.returncode == 1
    assert "benchhand-flatmat: expected one sdist and a wheel, found []" in done.stderr
    assert calls == []


def test_the_plan_step_copies_only_what_pypi_lacks_and_says_whether_anything_goes_up(tmp_path: Path) -> None:
    plan = step(PYPI, "plan")["run"]
    assert "python3 -m release_gate pypi-plan dist upload" in lines(plan)
    # Run its output line on an empty plan and on one with a file.
    for files, upload in (({}, "false"), ({"upload/benchhand-0.3.0.tar.gz": b"x"}, "true")):
        cwd = tmp_path / upload
        cwd.mkdir()
        put(cwd, files)
        tail = plan.split("pypi-plan dist upload", 1)[1]
        done = run_stable_step(cwd, "set -euo pipefail" + tail, {})[0]
        assert done.returncode == 0, done.stderr
        assert (cwd / "github-output").read_text(encoding="utf-8") == f"upload={upload}\n"
    assert lines(step(PYPI, "confirm")["run"]) == ["python3 -m release_gate pypi-confirm dist"]


# --- each job runs for its tag kind, and pypi after the release job of that kind ---

# A GitHub Actions expression of the forms the release workflow's `if:` keys use: string literals, context names,
# ==, !=, !, &&, || and parentheses, and the status functions. Precedence, from the tightest: !, then == and !=,
# then &&, then ||. `&&` and `||` give one of their operands, and == compares strings ignoring case, as GitHub's
# do. Actions' coercion between types (a number against a string) is not modelled: the workflow compares strings.
EXPRESSION_TOKEN = re.compile(
    r"\s*(?:(?P<string>'[^']*')|(?P<op>&&|\|\||==|!=|!|\(|\))"
    r"|(?P<call>(?:success|failure|always|cancelled)\(\))|(?P<name>[A-Za-z_][A-Za-z0-9_.-]*))"
)
STATUS_CALLS = ("success()", "failure()", "always()", "cancelled()")


def same(left: object, right: object) -> bool:
    """Actions compares two strings ignoring case."""
    if isinstance(left, str) and isinstance(right, str):
        return left.casefold() == right.casefold()
    return left == right


class Expression:
    def __init__(self, condition: str, context: dict[str, str], status: dict[str, bool]) -> None:
        self.tokens: list[tuple[str, str]] = []
        position = 0
        while condition[position:].strip():
            found = EXPRESSION_TOKEN.match(condition, position)
            assert found is not None and found.lastgroup is not None, f"can't read {condition[position:]!r}"
            self.tokens.append((found.lastgroup, found[found.lastgroup]))
            position = found.end()
        self.context, self.status = context, status

    def value(self) -> object:
        found = self.either()
        assert not self.tokens, f"left over: {self.tokens}"
        return found

    def take(self, op: str) -> bool:
        if self.tokens and self.tokens[0] == ("op", op):
            self.tokens.pop(0)
            return True
        return False

    def either(self) -> object:
        left = self.both()
        while self.take("||"):
            right = self.both()
            left = left or right
        return left

    def both(self) -> object:
        left = self.compared()
        while self.take("&&"):
            right = self.compared()
            left = left and right
        return left

    def compared(self) -> object:
        left = self.unary()
        if self.take("=="):
            return same(left, self.unary())
        if self.take("!="):
            return not same(left, self.unary())
        return left

    def unary(self) -> object:
        if self.take("!"):
            return not self.unary()
        if self.take("("):
            found = self.either()
            assert self.take(")"), "unclosed ("
            return found
        kind, text = self.tokens.pop(0)
        if kind == "string":
            return text[1:-1]
        if kind == "call":
            return self.status[text]
        assert kind == "name", text
        return {"true": True, "false": False}.get(text, self.context.get(text, ""))


def evaluate(condition: str, context: dict[str, str], status: dict[str, bool]) -> bool:
    return bool(Expression(condition, context, status).value())


def job_needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def runs_job(job: dict, context: dict[str, str], results: dict[str, str], cancelled: bool = False) -> bool:
    """Whether the runner starts `job`: without a status function its `if:` is ANDed with success(), which needs
    every job it needs to have succeeded."""
    needs = job_needs(job)
    succeeded = all(results.get(name) == "success" for name in needs)
    status = {
        "success()": succeeded and not cancelled,
        "failure()": any(results.get(name) == "failure" for name in needs),
        "always()": True,
        "cancelled()": cancelled,
    }
    condition = str(job.get("if", "true"))
    known = context | {f"needs.{name}.result": results.get(name, "") for name in needs}
    if any(call in condition for call in STATUS_CALLS):
        return evaluate(condition, known, status)
    return status["success()"] and (condition == "true" or evaluate(condition, known, status))


STEP_OUTPUT = re.compile(r"\$\{\{ steps\.(?P<step>[a-z-]+)\.outputs\.(?P<key>[a-z_]+) \}\}")


def validate_outputs(step_outputs: dict[str, dict[str, str]]) -> dict[str, str]:
    """validate's job outputs as later jobs read them, through the job's `outputs:` mapping of its steps' outputs."""
    found = {}
    for key, value in JOBS["validate"]["outputs"].items():
        matched = STEP_OUTPUT.fullmatch(value)
        if matched is not None:
            found[f"needs.validate.outputs.{key}"] = step_outputs.get(matched["step"], {}).get(
                matched["key"], ""
            )
    return found


def run_graph(event: str, kind: str, publish: str, validate: str = "success") -> set[str]:
    """The jobs of release.yml that start when validate ends as `validate`, its tag step having output `kind` and
    `publish`, every started job passing."""
    context = {"github.event_name": event, "github.repository": "benchhand/benchhand"}
    context |= validate_outputs({"tag": {"kind": kind, "publish": publish}})
    results = {"validate": validate}
    for name, job in JOBS.items():
        if name != "validate":
            results[name] = "success" if runs_job(job, context, results) else "skipped"
    return {name for name, result in results.items() if result == "success"}


PUBLISHING = {"provenance", "release-rc", "release", "pypi"}


@pytest.mark.parametrize("kind", ["rc", "stable", "", "beta"])
def test_a_failed_validate_starts_no_job(kind: str) -> None:
    # validate fails on a kind that is neither rc nor stable (the tag step), so such a run is red and starts nothing.
    assert run_graph("push", kind, "true", validate="failure") == set()


@pytest.mark.parametrize(
    ("event", "kind", "publish", "started"),
    [
        ("push", "rc", "true", {"validate", "build", "smoke", "release-rc", "pypi"}),
        ("push", "stable", "true", {"validate", "provenance", "build", "smoke", "release", "pypi"}),
        ("workflow_dispatch", "rc", "false", {"validate", "build", "smoke"}),
        ("workflow_dispatch", "stable", "false", {"validate", "build", "smoke"}),
    ],
    ids=["rc-push", "stable-push", "rc-dispatch", "stable-dispatch"],
)
def test_each_job_runs_for_its_tag_kind(event: str, kind: str, publish: str, started: set[str]) -> None:
    assert run_graph(event, kind, publish) == started
    assert set(JOBS) == {"validate", "build", "smoke"} | PUBLISHING


RESULTS = ("success", "skipped", "failure", "cancelled")


def pypi_starts(kind: str, release_rc: str, release: str, changes: dict | None = None) -> bool:
    """Whether the pypi job starts after a validate that passed with `kind` on a pushed tag in benchhand/benchhand,
    the two release jobs ending as given; `changes` replaces any of validate's result, publish, the repository and
    whether the run was cancelled."""
    given = {
        "validate": "success",
        "publish": "true",
        "repository": "benchhand/benchhand",
        "cancelled": False,
    }
    given |= changes or {}
    context = {
        "github.repository": str(given["repository"]),
        "needs.validate.outputs.kind": kind,
        "needs.validate.outputs.publish": str(given["publish"]),
    }
    results = {"validate": str(given["validate"]), "release-rc": release_rc, "release": release}
    return runs_job(JOBS["pypi"], context, results, bool(given["cancelled"]))


def test_pypi_starts_only_after_the_one_release_job_of_its_kind_passed_and_the_other_was_skipped() -> None:
    assert job_needs(JOBS["pypi"]) == ["validate", "release-rc", "release"]
    started = {
        (kind, release_rc, release)
        for kind in ("rc", "stable", "", "beta")
        for release_rc in RESULTS
        for release in RESULTS
        if pypi_starts(kind, release_rc, release)
    }
    assert started == {("rc", "success", "skipped"), ("stable", "skipped", "success")}


@pytest.mark.parametrize(
    "changes",
    [{"validate": "failure"}, {"publish": "false"}, {"repository": "someone/benchhand"}, {"cancelled": True}],
    ids=["validate-failed", "dispatch", "fork", "cancelled"],
)
@pytest.mark.parametrize(
    ("kind", "release_rc", "release"), [("rc", "success", "skipped"), ("stable", "skipped", "success")]
)
def test_pypi_never_starts_for_a_failed_validate_a_dispatch_a_fork_or_a_cancelled_run(
    changes: dict, kind: str, release_rc: str, release: str
) -> None:
    assert not pypi_starts(kind, release_rc, release, changes)


def rc_release(draft: bool = False, prerelease: bool = True, immutable: bool | None = None) -> dict:
    """The candidate's release as the API answers it; a published one is immutable unless told otherwise."""
    fixed = not draft if immutable is None else immutable
    return release(draft, prerelease) | {"id": int(RUN_ID), "immutable": fixed}


def verify_kind(
    tmp_path: Path,
    kind: str,
    files: dict[str, bytes],
    record: dict,
    assets: list[dict] | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run the pypi job's verify step for a tag of `kind` against the fake API, on a tree with every project."""
    tag, version = (RUN_TAG, RC_VERSION) if kind == "rc" else (STABLE_TAG, STABLE_VERSION)
    write_tree(tmp_path / "src")
    put(tmp_path, files)
    routes = {
        f"GET {BY_RUN_ID}": record,
        f"GET {BY_RUN_ID}/assets": release_assets(files, version) if assets is None else assets,
    }
    bin_dir = install_fake_gh(tmp_path, {"patched": False, "routes": routes, "after": {}})
    env = stable_env(tmp_path, bin_dir) | {"TAG": tag, "VERSION": version, "KIND": kind}
    done = subprocess.run(
        ["bash", "-c", step(JOBS["pypi"], "verify")["run"]],
        cwd=tmp_path,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return done, logged_calls(bin_dir)


def candidate_files() -> dict[str, bytes]:
    """What a candidate builds: every project, celcheck with one wheel per platform."""
    return release_files(RC_VERSION)


@needs_jq
def test_a_candidate_goes_to_pypi_from_its_immutable_prerelease_with_exactly_its_assets(
    tmp_path: Path,
) -> None:
    done, calls = verify_kind(tmp_path, "rc", candidate_files(), rc_release())
    assert done.returncode == 0, done.stdout + done.stderr
    assert writes_of(calls) == []


def changed_candidate_wheel() -> list[dict]:
    assets = release_assets(candidate_files(), RC_VERSION)
    assets[0]["digest"] = sha256(b"another wheel under the same name")
    return assets


@needs_jq
@pytest.mark.parametrize(
    ("record", "assets"),
    [
        (rc_release(prerelease=False), None),
        (rc_release(immutable=False), None),
        (rc_release(), "changed"),
    ],
    ids=["full-release", "not-immutable", "digest-mismatch"],
)
def test_nothing_of_a_candidate_goes_to_pypi_unless_it_is_the_immutable_prerelease_with_its_assets(
    record: dict, assets: str | None, tmp_path: Path
) -> None:
    listed_assets = changed_candidate_wheel() if assets == "changed" else None
    done, _ = verify_kind(tmp_path, "rc", candidate_files(), record, listed_assets)
    assert done.returncode == 1
    assert "nothing goes to PyPI" in done.stdout


def without_a_celcheck_wheel(version: str) -> dict[str, bytes]:
    """A release's files at `version` with one of benchhand-celcheck's wheels left out."""
    files = release_files(version)
    del files[
        next(
            name
            for name in sorted(files)
            if name.startswith("dist/benchhand_celcheck-") and name.endswith(".whl")
        )
    ]
    return files


@needs_jq
def test_a_candidate_uploads_the_projects_it_built_and_a_stable_release_needs_every_one(
    tmp_path: Path,
) -> None:
    # A candidate's check takes the files it has; a stable release's complete check needs every project, and
    # benchhand-celcheck with one wheel per platform.
    rc, _ = verify_kind(tmp_path / "rc", "rc", without_a_celcheck_wheel(RC_VERSION), rc_release())
    assert rc.returncode == 0, rc.stdout + rc.stderr
    files = without_a_celcheck_wheel(STABLE_VERSION)
    stable, calls = verify_kind(tmp_path / "stable", "stable", files, stable_release(draft=False))
    assert stable.returncode == 1
    assert (
        "benchhand-celcheck: expected one sdist and one wheel for each of linux-x86_64, linux-aarch64, macosx-13.0-arm64, found"
        in stable.stderr
    )
    assert calls == []


@needs_jq
@pytest.mark.parametrize("kind", ["", "beta"])
def test_nothing_goes_to_pypi_for_a_kind_that_is_neither_rc_nor_stable(kind: str, tmp_path: Path) -> None:
    done, calls = verify_kind(tmp_path, kind, candidate_files(), rc_release())
    assert done.returncode == 1
    assert "nothing goes to PyPI" in done.stdout
    assert calls == []
