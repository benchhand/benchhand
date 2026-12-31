# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A stand-in for ``uv`` that passes each command on to the real one unless the environment says otherwise, so a test
can make one build step slow, noisy, held or failing. A test installs it as an executable whose first line names
the test's interpreter. The variables, each naming a command as ``venv``, ``python find``, ``pip compile`` or
``pip sync``:

- ``FAKE_UV_REAL``: the real ``uv``; ``FAKE_UV_LOG``: a file that gets the name of every command it is given (``FAKE_UV_PIDS`` the pids of all but ``python list``);
- ``FAKE_UV_READY``: a file that gets one ``<command>\t<pid>`` line per command but ``python list``, after the
  command's name is in ``FAKE_UV_LOG`` and its pid in ``FAKE_UV_PIDS``: the one record that says both are visible;
- ``FAKE_UV_GATE``: the command waits, once its name is in ``FAKE_UV_LOG`` and before it records its pid or says it
  is ready, until the file ``FAKE_UV_RELEASE`` exists (at most a minute);
- ``FAKE_UV_NOISE``: the command writes four lines to standard error first (a start marker, a 10 KB line, a
  1000-byte line that begins ``LONG-`` and an end marker), after it wrote its pid to ``FAKE_UV_PIDS``;
- ``FAKE_UV_FAIL``: the command ends with status 1 once it has written its noise;
- ``FAKE_UV_HOLD``: the command runs the real one, then sleeps for a minute; with ``FAKE_UV_NOISE`` too it runs
  nothing, and sleeps once it has written its noise;
- ``FAKE_UV_SLOW``: the command sleeps ``FAKE_UV_SLOW_SECONDS`` before it runs the real one;
- ``FAKE_UV_ARGV``: a file that gets, for each command, one JSON line with its arguments, the text of each
  argument that names a regular file at that moment, so a test sees what a temporary file held, and its ``UV_*``
  variables;
- ``FAKE_UV_PYTHON_MARK``: a file that stands for a managed CPython: while it is absent, ``python find`` ends
  with uv's status 2 and message for no matching interpreter, and ``python install`` creates it and ends with
  status 0, running nothing; once it exists, ``python find`` runs the real one. With ``FAKE_UV_NOISE`` and
  ``FAKE_UV_HOLD`` naming ``python install``, that install writes its noise and sleeps before it creates the file.
  A ``python find`` that ends with status 2 first creates ``<mark>.missed``, so a test that creates the mark itself
  waits for that file: the command is logged before the mark is checked, so the log alone can't say the find has
  missed.
- ``FAKE_UV_PYTHONS``: a JSON object of the CPythons this host has, version to interpreter path. ``python find``
  prints the newest one that satisfies the request it is given, as uv does, or ends with status 2 when none does;
  ``python install`` ends with status 0 when one does, and with uv's status 1 and message for no download otherwise,
  installing nothing. It takes the place of ``FAKE_UV_PYTHON_MARK``. ``python list`` prints, as uv's JSON, the
  CPythons of this object for ``--only-installed`` and those of ``FAKE_UV_DOWNLOADS`` for ``--only-downloads``;
- ``FAKE_UV_DOWNLOADS``: a JSON array of the CPython versions uv could download (default none), as ``python list
  --only-downloads`` lists them while ``FAKE_UV_PYTHONS`` is set. ``FAKE_UV_LIST_FAIL`` makes ``python list`` end
  with status 1.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

REAL = os.environ["FAKE_UV_REAL"]
ARGUMENTS = sys.argv[1:]
NAME = " ".join(ARGUMENTS[:2]) if ARGUMENTS[0] in ("pip", "python") else ARGUMENTS[0]
WRITE_PID = "FAKE_UV_PIDS"
GATE_SECONDS = 60.0


def chosen(variable: str) -> bool:
    return os.environ.get(variable) == NAME


def gate() -> None:
    """``FAKE_UV_GATE``: wait for the release file."""
    if not chosen("FAKE_UV_GATE"):
        return
    release = os.environ["FAKE_UV_RELEASE"]
    end = time.monotonic() + GATE_SECONDS
    while not os.path.exists(release) and time.monotonic() < end:
        time.sleep(0.01)


def record() -> None:
    with open(os.environ["FAKE_UV_LOG"], "a", encoding="utf-8") as log:
        log.write(NAME + "\n")
    gate()
    if NAME == "python list":  # the pids are of the build's tools, not of its queries
        return
    pid = os.getpid()
    if WRITE_PID in os.environ:
        with open(os.environ[WRITE_PID], "a", encoding="utf-8") as pids:
            pids.write(f"{pid}\n")
    if "FAKE_UV_READY" in os.environ:
        with open(os.environ["FAKE_UV_READY"], "a", encoding="utf-8") as ready:
            ready.write(f"{NAME}\t{pid}\n")


def record_arguments() -> None:
    """One JSON line of the arguments and of the files they name as they are now (``FAKE_UV_ARGV``)."""
    if "FAKE_UV_ARGV" not in os.environ:
        return
    files = {}
    for argument in ARGUMENTS:
        if os.path.isfile(argument):
            with open(argument, encoding="utf-8", errors="replace") as handle:
                files[argument] = handle.read(1 << 20)
    with open(os.environ["FAKE_UV_ARGV"], "a", encoding="utf-8") as log:
        uv = {name: value for name, value in os.environ.items() if name.startswith("UV_")}
        log.write(json.dumps({"arguments": ARGUMENTS, "files": files, "uv": uv}) + "\n")


def noise() -> None:
    for line in ("START-MARKER", "z" * 10000, "LONG-" + "y" * 1000, "END-MARKER"):
        sys.stderr.write(line + "\n")
    sys.stderr.flush()


def python_mark() -> None:
    """``FAKE_UV_PYTHON_MARK``: no matching CPython until ``python install`` has run."""
    mark = os.environ.get("FAKE_UV_PYTHON_MARK")
    if mark is None or os.path.exists(mark):
        return
    if NAME == "python find":
        with open(mark + ".missed", "w", encoding="utf-8") as handle:
            handle.write("missed\n")
        sys.stderr.write(f"error: No interpreter found for Python {ARGUMENTS[-1]} in managed installations\n")
        sys.exit(2)
    if NAME == "python install":
        if chosen("FAKE_UV_NOISE"):
            noise()
        if chosen("FAKE_UV_HOLD"):
            time.sleep(60)
        with open(mark, "w", encoding="utf-8") as handle:
            handle.write("installed\n")
        sys.stderr.write("Installed Python 3.12 (stand-in)\n")
        sys.exit(0)


def listed_pythons(installed: dict[str, str]) -> None:
    """``python list``: the JSON of the installed CPythons, or of the downloadable ones, as uv prints it."""
    if "FAKE_UV_LIST_FAIL" in os.environ:
        sys.stderr.write("error: can't list\n")
        sys.exit(1)
    found: list[dict[str, str | None]]
    if "--only-installed" in ARGUMENTS:
        found = [
            {"implementation": "cpython", "version": each, "path": path} for each, path in installed.items()
        ]
    else:
        downloads = json.loads(os.environ.get("FAKE_UV_DOWNLOADS", "[]"))
        found = [{"implementation": "cpython", "version": each, "path": None} for each in downloads]
    found.append({"implementation": "pypy", "version": "3.99.0", "path": None})  # never a CPython
    print(json.dumps(found))
    sys.exit(0)


def host_pythons() -> None:
    """``FAKE_UV_PYTHONS``: a host that has the CPythons it names, and no others to download."""
    pythons = os.environ.get("FAKE_UV_PYTHONS")
    if pythons is None or NAME not in ("python find", "python install", "python list"):
        return
    if NAME == "python list":
        listed_pythons(json.loads(pythons))
    from packaging.specifiers import SpecifierSet  # noqa: PLC0415 - only the test interpreter needs it
    from packaging.version import Version  # noqa: PLC0415

    request = SpecifierSet(ARGUMENTS[-1])
    fits = sorted((Version(each) for each in json.loads(pythons) if each in request), reverse=True)
    if NAME == "python find":
        if fits:
            print(json.loads(pythons)[str(fits[0])])
            sys.exit(0)
        sys.stderr.write(f"error: No interpreter found for Python {ARGUMENTS[-1]} in managed installations\n")
        sys.exit(2)
    if fits:
        sys.exit(0)
    sys.stderr.write(f"error: No download found for request: {ARGUMENTS[-1]}\n")
    sys.exit(1)


def main() -> None:
    record()
    record_arguments()
    host_pythons()
    python_mark()
    if chosen("FAKE_UV_NOISE") or chosen("FAKE_UV_FAIL"):
        noise()
    if chosen("FAKE_UV_FAIL"):
        sys.exit(1)
    if chosen("FAKE_UV_SLOW"):
        time.sleep(float(os.environ["FAKE_UV_SLOW_SECONDS"]))
    if chosen("FAKE_UV_HOLD"):
        if not chosen("FAKE_UV_NOISE"):
            code = subprocess.run([REAL, *ARGUMENTS], check=False).returncode
            if code != 0:
                sys.exit(code)
        time.sleep(60)
        return
    os.execv(REAL, [REAL, *ARGUMENTS])


if __name__ == "__main__":
    main()
