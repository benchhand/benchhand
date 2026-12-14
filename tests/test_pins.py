# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Renovate for every pin, and the recipes that keep a pinned download's sha256 current (bead bhn-5sk5).

The download is the only fake: `urllib.request.urlopen` serves bytes from a dict, and everything after it (the
streaming hash, the scan, the rewrite, the exit code and the message) is the code `just pins-check` and
`just pins-refresh` run."""

from __future__ import annotations

import io
import json
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import yaml
from pins.cli import main

ROOT = Path(__file__).resolve().parents[1]

CCX_URL = "https://www.dhondt.de/ccx_2.21.src.tar.bz2"
CCX_BYTES = b"ccx source bytes v2"
CCX_SHA = "8dffb395ec9c37d2a8b615803165570762f44e6aca19dcf84a0956c210adbd03"
FREECAD_URL = "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.4/FreeCAD_1.1.4-Linux-x86_64.AppImage"
FREECAD_BYTES = b"freecad appimage bytes"
FREECAD_SHA = "13ce5d60219a1d9ba150274f7ad25f6a97777a29ce6464676ab105750623e4d6"
STALE_SHA = "3770188f2b2afb697c0c5238caca76ea9483d244170012cf614925b476f22a7d"
LOCK_SHA = "f6ecd9378144c1b5525ac1aa5a91292284d0445d89ed8607d5bce52e97f852cc"

MANIFEST = f"""\
# A provider whose build downloads CalculiX.
name = "cad-app-freecad"

[environment]
kind = "freecad"

[environment.lock]
path = "locks/requirements.txt"
sha256 = "{LOCK_SHA}"

[[environment.files]]
name = "ccx_2.21.src.tar.bz2"
url = "{CCX_URL}"
sha256 = "{STALE_SHA}"  # the 2.21 source

[[environment.files]]
name = "FreeCAD.AppImage"
url = "{FREECAD_URL}"
sha256 = "{FREECAD_SHA}"
"""

SERVED = {CCX_URL: CCX_BYTES, FREECAD_URL: FREECAD_BYTES}


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Serve SERVED from `urlopen`; the returned list records each URL fetched, in order."""
    fetched: list[str] = []

    def urlopen(url: str, timeout: float) -> io.BytesIO:
        fetched.append(url)
        if url not in SERVED:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)  # type: ignore[arg-type]
        return io.BytesIO(SERVED[url])

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return fetched


def write_manifest(root: Path, text: str = MANIFEST) -> Path:
    path = root / "providers" / "cad-app" / "benchhand-provider.toml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return path


# Acceptance 1: a renovate.json at the repo root covers uv, pnpm, gomod, github-actions and a regex manager for each
# pinned download.


def renovate() -> dict[str, Any]:
    return json.loads((ROOT / "renovate.json").read_text(encoding="utf-8"))


def regex_managers_matching(text: str, path: str) -> list[dict[str, str]]:
    """The named groups of every match, by each custom manager whose file pattern matches `path`."""
    found: list[dict[str, str]] = []
    for manager in renovate()["customManagers"]:
        if not any(re.search(pattern.strip("/"), path) for pattern in manager["managerFilePatterns"]):
            continue
        for match_string in manager["matchStrings"]:
            for match in re.finditer(match_string.replace("(?<", "(?P<").replace("(?P<=", "(?<="), text):
                found.append(match.groupdict())
    return found


def test_renovate_json_at_the_root_covers_uv_pnpm_gomod_and_github_actions() -> None:
    config = renovate()

    assert (
        "config:recommended" in config["extends"]
    )  # turns on pep621 (uv.lock), npm (pnpm), gomod, github-actions
    assert "gomod" in config["packageRules"][0]["matchManagers"]
    assert "github-actions" in config["packageRules"][0]["matchManagers"]
    # The files those managers read exist, and none is in ignorePaths.
    for managed in [
        "uv.lock",
        "ui/pnpm-lock.yaml",
        "contracts/pnpm-lock.yaml",
        "site/pnpm-lock.yaml",
        "tools/celcheck/go.mod",
    ]:
        assert (ROOT / managed).is_file(), managed
    assert (ROOT / ".github" / "workflows" / "ci.yml").is_file()
    assert config["ignorePaths"] == [
        "**/node_modules/**",
        "reference/**",
        "research/**",
        ".specify/**",
        "tests/fixtures/**",
    ]
    assert not (ROOT / ".github" / "renovate.json5").exists()  # one config, or Renovate reads only the first


def test_a_regex_manager_reads_each_pinned_download_url_in_a_manifest_and_in_the_freecad_list() -> None:
    freecad_list = f'[[versions.platforms]]\nurl = "{FREECAD_URL}"\nsha256 = "{FREECAD_SHA}"\n'

    in_manifest = regex_managers_matching(MANIFEST, "providers/cad-app/benchhand-provider.toml")
    in_list = regex_managers_matching(freecad_list, "freecad-versions.toml")

    release = {
        "depName": "FreeCAD/FreeCAD",
        "currentValue": "1.1.4",
        "asset": "FreeCAD_1.1.4-Linux-x86_64.AppImage",
    }
    assert release in in_manifest
    assert in_list == [release]
    # The CalculiX URL has no Renovate datasource, so no manager claims it; the nightly `pins-check` covers it.
    assert not any("ccx_2.21" in str(match) for match in in_manifest)


def test_dependabot_version_updates_are_not_configured() -> None:
    assert not (ROOT / ".github" / "dependabot.yml").exists()
    assert not (ROOT / ".github" / "dependabot.yaml").exists()


# Acceptance 2: just pins-refresh rewrites a pinned entry's sha256 from the downloaded file.


def test_pins_refresh_rewrites_the_stale_sha256_from_the_downloaded_bytes(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_manifest(tmp_path)

    code = main(["refresh", "--root", str(tmp_path)])

    assert code == 0
    assert path.read_text(encoding="utf-8") == MANIFEST.replace(
        f'"{STALE_SHA}"', f'"{CCX_SHA}"'
    )  # comments kept
    assert served == [CCX_URL, FREECAD_URL]
    out = capsys.readouterr().out
    assert f"sha256 {STALE_SHA} -> {CCX_SHA}" in out
    assert "2 pinned downloads, 1 rewritten" in out


def test_pins_refresh_leaves_every_file_alone_when_a_download_fails(
    tmp_path: Path, served: list[str]
) -> None:
    broken = MANIFEST.replace(FREECAD_URL, "https://example.org/gone.AppImage")
    path = write_manifest(tmp_path, broken)

    code = main(["refresh", "--root", str(tmp_path)])

    assert code == 1
    assert path.read_text(encoding="utf-8") == broken


def test_pins_refresh_only_downloads_the_pins_that_differ_from_the_ref(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_manifest(tmp_path, MANIFEST.replace(STALE_SHA, CCX_SHA))
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    newer = "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.5/FreeCAD_1.1.5-Linux-x86_64.AppImage"
    SERVED[newer] = b"newer appimage bytes"
    try:
        path.write_text(path.read_text(encoding="utf-8").replace(FREECAD_URL, newer), encoding="utf-8")

        code = main(["refresh", "--root", str(tmp_path), "--since", "HEAD"])
    finally:
        del SERVED[newer]

    assert code == 0
    assert served == [newer]
    assert "2 pinned downloads" not in capsys.readouterr().out
    text = path.read_text(encoding="utf-8")
    assert f'url = "{newer}"\nsha256 = "' in text
    assert FREECAD_SHA not in text
    assert CCX_SHA in text


# Acceptance 3: a CI check fails on a stale hash and names the recipe.


def test_pins_check_fails_a_stale_hash_and_names_just_pins_refresh(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_manifest(tmp_path)

    code = main(["check", "--root", str(tmp_path)])

    assert code == 1
    assert path.read_text(encoding="utf-8") == MANIFEST  # a check never writes
    out = capsys.readouterr().out
    assert (
        f"stale: {path}:14: {CCX_URL} is pinned to sha256 {STALE_SHA}, but the download hashes to {CCX_SHA}"
        in out
    )
    assert "pins-check: 1 of 2 pinned downloads have a stale sha256. Run `just pins-refresh`" in out


def test_pins_check_passes_when_every_hash_matches(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    write_manifest(tmp_path, MANIFEST.replace(STALE_SHA, CCX_SHA))

    assert main(["check", "--root", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "pins-check: 2 pinned downloads match their sha256\n"


def test_pins_check_fails_when_a_download_fails(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    write_manifest(tmp_path, MANIFEST.replace(CCX_URL, "https://example.org/gone.tar.bz2"))

    assert main(["check", "--root", str(tmp_path)]) == 1
    assert (
        "pins check: https://example.org/gone.tar.bz2: download failed: HTTP Error 404: Not Found"
        in capsys.readouterr().out
    )


def test_pins_check_refuses_a_pin_it_cannot_place_instead_of_skipping_it(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    inline = f'[environment]\nkind = "uv"\nfiles = [{{ name = "a.tgz", url = "{CCX_URL}", sha256 = "{STALE_SHA}" }}]\n'
    write_manifest(tmp_path, inline)

    assert main(["check", "--root", str(tmp_path)]) == 1
    assert "has a layout this tool can't rewrite" in capsys.readouterr().out
    assert served == []


def test_pins_check_refuses_a_download_that_is_not_https(
    tmp_path: Path, served: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    write_manifest(tmp_path, MANIFEST.replace("https://www.dhondt.de", "http://www.dhondt.de"))

    assert main(["check", "--root", str(tmp_path)]) == 1
    assert "a pinned download must use https" in capsys.readouterr().out
    assert served == []


def test_ci_runs_pins_check_and_the_gate_needs_it() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))

    steps = " ".join(step.get("run", "") for step in workflow["jobs"]["pins"]["steps"])
    assert "just pins-check FETCH_HEAD" in steps
    assert "just pins-check\n" in steps
    assert "pins" in workflow["jobs"]["check"]["needs"]
    recipes = (ROOT / "justfile").read_text(encoding="utf-8")
    assert "python -m pins check" in recipes
    assert "python -m pins refresh" in recipes
