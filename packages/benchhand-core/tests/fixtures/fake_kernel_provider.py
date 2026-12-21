# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A fake kernel provider for the build coordinator's tests: `python fake_kernel_provider.py '<json config>'`.

It speaks the protocol over the runtime's framing and answers each `kernel/build` request as a kernel provider
would, with no kernel: at the `parts` stage it writes each part's STEP, GLB and `PartBuildRecord` to the request's
destinations, and at the `assemble` stage each model's four files, then lists them as artifacts with their sizes
and sha256. Each request it reads is appended to the file `log` of the config as one JSON line, with the process id,
the stage, the part numbers or models, the workers it was granted and `time.monotonic()`; each answer appends a line
with `answered` and the time. The config's keys:

- `log`: the file above; `kernel`: `cadquery` or `build123d`, the kernel it reports;
- `release`: a folder; `hold`: a name. When both are set, a request is answered only once the file of that name is
  in the folder, and a `$/cancelRequest` answers it `request-cancelled` at once;
- `progress`: fractions sent as `$/progress` for each request as soon as it arrives;
- `fail`: part numbers whose build fails, each with the `error` its result carries;
- `bad_output`: the result's `output` has no `stage`, which no build output lacks;
- `record_elsewhere`: each part's result names a record path other than the one it wrote and lists;
- `files_elsewhere`: each assembled model's first file names a path other than the one it wrote and lists;
- `omit_rows`: part numbers built and listed as artifacts whose row the `parts` output leaves out, or `"*"` for
  every row;
- `readback`: fields that replace those of each record's `readback`;
- `source`: part numbers whose passing row reports, as `sourceSha256`, the sha256 of the given text instead of the
  bytes of the part's `model`, which it reads as a kernel provider executes it (an unreadable model reports none);
- `coverage`: the coverage status every result states, whatever its rows say;
- `helper`: `{"name", "read", "hold"}`. Each part's geometry is built from the file `name` beside its `model`, as a
  model's local import reads it: its STEP names that file's sha256. Once read, the file `read` is put in the
  `release` folder, and the answer waits until the file `hold` is there.
- `write_input`: `{"name", "data", "force"}`. Before each part is built, `data` is written over the file `name`
  beside its `model`, as a model that saves a generated input beside itself does; with `force`, the file's mode is
  first made writable. A write that fails fails the part with `kernel.model_failed`.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from benchhand_provider import framing

CONFIG = json.loads(sys.argv[1])
OUT = sys.stdout.buffer
SEND_LOCK = threading.Lock()
HELD: set[int] = set()  # the ids of the held requests that are unanswered


def send(message: dict[str, Any]) -> None:
    with SEND_LOCK:
        OUT.write(framing.encode_frame(framing.dumps(message)))
        OUT.flush()


def log(entry: dict[str, Any]) -> None:
    with SEND_LOCK, Path(CONFIG["log"]).open("a") as file:
        file.write(json.dumps({"pid": os.getpid(), "at": time.monotonic(), **entry}) + "\n")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(path: str, data: bytes, role: str) -> dict[str, Any]:
    Path(path).write_bytes(data)
    return {
        "path": path,
        "mediaType": "application/octet-stream",
        "role": role,
        "bytes": len(data),
        "sha256": sha(data),
    }


def kernel() -> dict[str, str]:
    return {"name": CONFIG["kernel"], "version": "1.0.0"}


def record(pn: str, step: bytes, glb: bytes) -> bytes:
    document = {
        "pn": pn,
        "kernel": kernel(),
        "outputs": [
            {"path": f"parts/{pn}.step", "sha256": sha(step), "step_data_sha256": sha(b"data of " + step)},
            {"path": f"parts/{pn}.glb", "sha256": sha(glb)},
        ],
        "metrics": {
            "volume_mm3": 1200.0,
            "solids": 1,
            "faces": 6,
            "bounds_mm": {"min": [0.0, 0.0, 0.0], "max": [20.0, 10.0, 6.0]},
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree", **CONFIG.get("readback", {})},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
    }
    return json.dumps(document).encode()


def executed_source(part: dict[str, Any]) -> str | None:
    """The sha256 of the part's model source, as read for its build, or the `source` config's stand-in."""
    if part["pn"] in CONFIG.get("source", {}):
        return sha(CONFIG["source"][part["pn"]].encode())
    try:
        return sha(Path(part["model"]).read_bytes())
    except OSError:
        return None


def helper_of(part: dict[str, Any]) -> str:
    """What the `helper` config puts in a part's STEP: the sha256 of the helper beside its model, read now. With
    `when_folder`, a model that looks for that folder beside it and, when it is there, reads `instead`."""
    if "helper" not in CONFIG:
        return ""
    given, release = CONFIG["helper"], Path(CONFIG["release"])
    beside = Path(part["model"]).parent
    name = given["name"]
    if "when_folder" in given and (beside / given["when_folder"]).is_dir():
        name = given["instead"]
    data = (beside / name).read_bytes()
    (release / given["read"]).touch()
    while not (release / given["hold"]).exists():
        time.sleep(0.01)
    return f" with helper {sha(data)}"


def write_input(part: dict[str, Any]) -> dict[str, Any] | None:
    """What the `write_input` config does before a part's build: None once written, else the part's error."""
    if "write_input" not in CONFIG:
        return None
    given = CONFIG["write_input"]
    target = Path(part["model"]).parent / given["name"]
    try:
        if given.get("force"):
            target.chmod(0o644)
        target.write_bytes(given["data"].encode())
    except OSError as failure:
        return {"code": "kernel.model_failed", "message": f"{type(failure).__name__}: {failure.strerror}"}
    return None


def built_part(part: dict[str, Any], out_dir: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    pn = part["pn"]
    if pn in CONFIG.get("fail", {}):
        return {"pn": pn, "status": "fail", "error": CONFIG["fail"][pn], "warnings": []}, []
    refused = write_input(part)
    if refused is not None:
        return {"pn": pn, "status": "fail", "error": refused, "warnings": []}, []
    step = f"ISO-10303-21; {pn} by {CONFIG['kernel']}{helper_of(part)}".encode()
    glb = f"glTF {pn} by {CONFIG['kernel']}".encode()
    outputs = part["outputs"]
    artifacts = [
        write(outputs["step"], step, "step"),
        write(outputs["glb"], glb, "glb"),
        write(outputs["record"], record(pn, step, glb), "part-build"),
    ]
    relative = outputs["record"].removeprefix(out_dir.rstrip("/") + "/")
    if CONFIG.get("record_elsewhere"):
        relative = f"parts/{pn}/elsewhere.json"
    row = {"pn": pn, "status": "pass", "seconds": 0.1, "warnings": [], "record": relative}
    source = executed_source(part)
    if source is not None:
        row["sourceSha256"] = source
    return row, artifacts


def parts_result(given: dict[str, Any], out_dir: str) -> dict[str, Any]:
    rows, artifacts = [], []
    for part in given["parts"]:
        row, files = built_part(part, out_dir)
        rows.append(row)
        artifacts += files
    status = "fail" if any(row["status"] == "fail" for row in rows) else "pass"
    omitted = CONFIG.get("omit_rows", [])
    rows = [row for row in rows if omitted != "*" and row["pn"] not in omitted]
    output = {"stage": "parts", "kernel": kernel(), "parts": rows}
    return {"coverage": {"status": status}, "artifacts": artifacts, "output": output}


def assemble_result(given: dict[str, Any]) -> dict[str, Any]:
    models, artifacts = [], []
    roles = {
        "productStep": "product-step",
        "sceneStep": "scene-step",
        "productGlb": "product-glb",
        "sceneGlb": "scene-glb",
    }
    digests = ",".join(f"{entry['pn']}={entry['step']['sha256']}" for entry in given["geometry"])
    for output in given["outputs"]:
        files = []
        for field, role in roles.items():
            files.append(write(output[field], f"{role} of {output['model']}: {digests}".encode(), role))
        artifacts += files
        refs = [{"path": f["path"], "sha256": f["sha256"]} for f in files]
        if CONFIG.get("files_elsewhere"):
            refs[0] = {**refs[0], "path": str(Path(refs[0]["path"]).with_name("elsewhere.step"))}
        if "no_files" in CONFIG:  # "absent" drops the model's files, "empty" sends none
            bare = {"model": output["model"]}
            models.append(bare if CONFIG["no_files"] == "absent" else {**bare, "files": []})
            continue
        models.append({"model": output["model"], "files": refs})
    return {
        "coverage": {"status": "pass"},
        "artifacts": artifacts,
        "output": {"stage": "assemble", "kernel": kernel(), "models": models},
    }


def result_of(params: dict[str, Any]) -> dict[str, Any]:
    given = params["input"]
    if given["stage"] == "parts":
        result = parts_result(given, params["outDir"])
    else:
        result = assemble_result(given)
    if CONFIG.get("bad_output"):
        result["output"] = {key: value for key, value in result["output"].items() if key != "stage"}
    if "coverage" in CONFIG:
        result["coverage"] = {"status": CONFIG["coverage"]}
    return result


def answer(message: dict[str, Any]) -> None:
    send({"jsonrpc": "2.0", "id": message["id"], "result": result_of(message["params"])})
    log({"answered": message["id"]})


def on_hook(message: dict[str, Any]) -> None:
    given = message["params"]["input"]
    names = [part["pn"] for part in given.get("parts", [])] or [
        output["model"] for output in given.get("outputs", [])
    ]
    log(
        {
            "request": message["id"],
            "stage": given.get("stage"),
            "names": names,
            "workers": given.get("workers"),
        }
    )
    for fraction in CONFIG.get("progress", []):
        send(
            {"jsonrpc": "2.0", "method": "$/progress", "params": {"id": message["id"], "fraction": fraction}}
        )
    if "hold" in CONFIG:
        HELD.add(message["id"])
        threading.Thread(target=answer_when_released, args=(message,), daemon=True).start()
        return
    answer(message)


def answer_when_released(message: dict[str, Any]) -> None:
    name = Path(CONFIG["release"]) / CONFIG["hold"]
    while not name.exists() and message["id"] in HELD:
        time.sleep(0.01)
    with SEND_LOCK:
        held = message["id"] in HELD
        HELD.discard(message["id"])
    if held:
        answer(message)


def on_cancel(message: dict[str, Any]) -> None:
    with SEND_LOCK:
        held = message["params"]["id"] in HELD
        HELD.discard(message["params"]["id"])
    if held:
        error = {"code": -32005, "message": "stopped", "data": {"code": "request-cancelled"}}
        send({"jsonrpc": "2.0", "id": message["params"]["id"], "error": error})
        log({"cancelled": message["params"]["id"]})


def initialize_result() -> dict[str, Any]:
    return {
        "protocolVersion": 1,
        "provider": {"name": f"kernel-{CONFIG['kernel']}", "version": "1.0.0"},
        "hooks": [{"kind": "kernel", "id": "build"}],
        "features": {"required": [], "optional": []},
        "limits": {"maxMessageBytes": 1048576, "maxInFlight": 4},
        "needs": {"freecad": False, "chromium": False, "network": False},
    }


def main() -> None:
    stdin = sys.stdin.buffer
    while True:
        body = framing.read_frame(stdin, lambda: 1 << 25)
        if body is None:
            return
        message = json.loads(body)
        method = message.get("method")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": message["id"], "result": initialize_result()})
        elif method == "shutdown":
            send({"jsonrpc": "2.0", "id": message["id"], "result": None})
        elif method == "exit":
            return
        elif method == "$/cancelRequest":
            on_cancel(message)
        elif method is not None and "id" in message:
            on_hook(message)


if __name__ == "__main__":
    main()
