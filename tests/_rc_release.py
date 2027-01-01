# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the installed-wheel release flows share (design-v8.7 §10, §14 M4.6, M4.7 and M5.6): the installed
``benchhand verify --json``, and §10's recipient test, which opens a handover zip with the standard library alone,
reads its PDFs with tests/_rc_pdf.py, and opens its viewer offline in a Chrome (``open_viewer``).

M5.6's journey (tests/test_acceptance_journey.py) and the M4 gate's flow (tests/_rc_m4.py) both use them."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import _rc_pdf
from _rc_candidate import Candidate
from _rc_wheels import ROOT

CLI_TIMEOUT_S = 300
PROBE = ROOT / "ui" / "viewer" / "scripts" / "probe.mjs"
"""The viewer's browser probe (packages/benchhand-core/tests/viewer drives it too): it opens a page with every host
name refused and reports its requests, errors, parts and the drawing before and after a part is switched off."""
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
PROBE_TIMEOUT_S = 120
RECIPIENT = r"""
import hashlib, json, sys, zipfile
from html.parser import HTMLParser
from pathlib import Path

archive, folder = Path(sys.argv[1]), Path(sys.argv[2])
with zipfile.ZipFile(archive) as opened:
    opened.extractall(folder)
manifest = json.loads((folder / "manifest.json").read_bytes())
files = sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())
mismatched = []
for entry in manifest["entries"]:
    held = (folder / entry["path"]).read_bytes()
    if (hashlib.sha256(held).hexdigest(), len(held)) != (entry["sha256"], entry["size"]):
        mismatched.append(entry["path"])


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        self.found.extend(value for name, value in attrs if name in ("href", "src") and value)


external, broken = [], []
for page in (path for path in files if path.endswith(".html")):
    parser = Links()
    parser.feed((folder / page).read_text(encoding="utf-8"))
    for link in parser.found:
        if "://" in link or link.startswith("//"):
            external.append([page, link])
        elif not link.startswith(("#", "data:", "blob:", "about:", "javascript:")):
            target = (folder / page).parent / link.split("#", 1)[0].split("?", 1)[0]
            if not (target.resolve().is_relative_to(folder.resolve()) and target.exists()):
                broken.append([page, link])
heads = {path: (folder / path).read_bytes()[:8].hex() for path in files if path.endswith((".pdf", ".dxf"))}
pdfs = {}
for path in (path for path in files if path.endswith(".pdf")):
    try:
        pdfs[path] = {"pages": page_texts((folder / path).read_bytes())}
    except (PdfError, RecursionError) as error:
        pdfs[path] = {"error": f"{type(error).__name__}: {error}"}
bends = {
    path: sorted({bend["kFactor"] for bend in json.loads((folder / path).read_bytes())["bends"]})
    for path in files
    if path.endswith(".bends.json")
}
print(json.dumps({
    "files": files,
    "listed": sorted(entry["path"] for entry in manifest["entries"]),
    "mismatched": mismatched,
    "external": external,
    "broken": broken,
    "heads": heads,
    "pdfs": pdfs,
    "bends": bends,
    "waivers": [[waiver["check"], waiver["subject"]] for waiver in manifest["waivers"]],
    "waiver_reasons": {f"{waiver['check']} {waiver['subject']}": waiver["reason"] for waiver in manifest["waivers"]},
    "mates_with": manifest.get("mates_with", []),
    "approved_by": manifest["approval"]["by"],
}))
"""
"""§10's recipient test with the standard library alone: the zip extracted, each manifest entry held to its sha256
and size, each page's links local and present, the head bytes of each PDF and DXF, the text of each page of each PDF
(or why it can't be opened), each bend table's K, and the manifest's waivers, ``mates_with`` and approver. The
script the recipient runs is tests/_rc_pdf.py's source followed by this."""
PDF_HEAD = b"%PDF-".hex()
DXF_HEAD = b"  0\r\nSEC".hex(), b"  0\nSECT".hex(), b"0\nSECTIO".hex()
"""The first bytes of an ASCII DXF: a group code 0 and ``SECTION``, with CRLF or LF line ends."""
ALL_PASS = {
    "manifest": "pass",
    "machines": "pass",
    "build": "pass",
    "reuse": "pass",
    "release_tag": "pass",
    "zip": "pass",
    "entries": "pass",
}
"""Every check ``version.verify`` makes of a built and released version, each passed."""


def verdicts(payload: dict[str, Any]) -> dict[str, str]:
    """Each check of a ``version.verify`` or ``benchhand verify`` payload, with its verdict."""
    return {row["check"]: row["verdict"] for row in payload["checks"]}


def verified_zip(folder: Path, payload: dict[str, Any]) -> Path | str:
    """The zip under ``folder``'s ``exports/`` that the ``version.verify`` or ``benchhand verify`` ``payload`` names,
    present and with the sha256 it names; else why there is none. Only that zip is opened, never one chosen by its
    name: a project's zip name holds its own tag prefix, and ``exports/`` may hold other zips."""
    held = payload.get("zip")
    if not isinstance(held, dict) or not isinstance(held.get("name"), str):
        return "the verify payload names no zip"
    name = held["name"]
    if held.get("present") is not True:
        return f"the verified zip {name} is not present"
    path = folder / "exports" / name
    if Path(name).name != name or not path.is_file():
        return f"the verified zip {name} is no file of exports/"
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != held.get("sha256"):
        return f"exports/{name} has sha256 {actual}, not the {held.get('sha256')} verify names"
    return path


def benchhand_verify(candidate: Candidate, folder: Path, env: dict[str, str]) -> tuple[int, dict[str, Any]]:
    """The installed ``benchhand verify --json``, run in ``folder``: its exit status and envelope."""
    done = subprocess.run(  # noqa: S603 - the installed console script, with fixed arguments
        [str(candidate.venv / "bin" / "benchhand"), "verify", "--json"],
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=CLI_TIMEOUT_S,
    )
    return done.returncode, json.loads(done.stdout)


def recipient(zip_path: Path, scratch: Path) -> dict[str, Any]:
    """§10's recipient test, as a recipient with no benchhand runs it: an isolated Python of its own, with a home and
    a working folder of its own and no ``PATH``, extracting a copy of the zip under a path with spaces."""
    machine = scratch / "the recipient's machine"
    (machine / "home").mkdir(parents=True)
    received = machine / "received" / zip_path.name
    received.parent.mkdir()
    shutil.copyfile(zip_path, received)
    script = machine / "open_release.py"
    script.write_text(Path(_rc_pdf.__file__).read_text(encoding="utf-8") + RECIPIENT, encoding="utf-8")
    extracted = machine / "the release (as sent)"
    extracted.mkdir()
    done = subprocess.run(  # noqa: S603 - an isolated interpreter on a script of the test's own
        [sys.executable, "-I", "-S", str(script), str(received), str(extracted)],
        cwd=machine,
        env={"HOME": str(machine / "home")},
        capture_output=True,
        text=True,
        check=False,
        timeout=CLI_TIMEOUT_S,
    )
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    found["folder"] = str(extracted)
    return found


def chrome() -> str | None:
    """The Chrome the viewer is opened in: ``PUPPETEER_EXECUTABLE_PATH``, else one on ``PATH``."""
    configured = os.environ.get("PUPPETEER_EXECUTABLE_PATH")
    if configured:
        return configured if Path(configured).is_file() else None
    return next((found for name in CHROME_NAMES if (found := shutil.which(name))), None)


def open_viewer(page: Path) -> dict[str, Any]:
    """§10's recipient opening ``page``, the handover's viewer, offline in a Chrome through ``PROBE``: its exit
    status, the end of its stderr, and its report when it ran to the end. With no Chrome or no ``pnpm install`` in
    ui/ it fails, so no recipient credit is given without the page opened."""
    browser, node = chrome(), shutil.which("node")
    assert browser is not None, "the recipient opens the viewer in a Chrome: set PUPPETEER_EXECUTABLE_PATH"
    assert node is not None, "the recipient's viewer probe runs on node"
    assert (PROBE.parents[1] / "node_modules" / "puppeteer-core").is_dir(), "run `pnpm install` in ui/"
    done = subprocess.run(  # noqa: S603 - node on the repository's probe, with the page as its one argument
        [node, str(PROBE), page.absolute().as_uri()],
        capture_output=True,
        text=True,
        timeout=PROBE_TIMEOUT_S,
        check=False,
        env={**os.environ, "PUPPETEER_EXECUTABLE_PATH": browser},
    )
    report = json.loads(done.stdout) if done.returncode == 0 else {}
    return {"exit": done.returncode, "stderr": done.stderr[-3000:], **report}
