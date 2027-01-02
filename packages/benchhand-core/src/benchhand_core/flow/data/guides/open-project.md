<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Open a project

Goal: Bind this session to a project folder, or find that the folder holds no project, before any stage work starts.

No project is open in this session, so no stage guide applies yet.

## Steps

1. Call `project.open` with no arguments. It opens the project this session is bound to. With none bound it is refused with `project.not_bound`: nothing was opened. The server looks in the folder the host started in, and in the folders a client root names.
2. If the answer names a project, call `flow.guide` again. It now gives the guide of the project's stage.
3. If the answer is `project.not_bound`, ask the user for the absolute path of the project's folder: the folder that holds the project, or the folder for a new one. Call `project.open` again with that path.
4. A folder with no project record is refused. Creating a project is the user's choice: ask them, and only when they say yes call `project.open` again with the arguments of the refusal's create action, which carry the `init_confirmation` that confirms it. Only when the refusal offers none, tell the user that creating a project is not available yet.
5. A create writes `benchhand.toml` and, when the folder has none, `flow.toml`: the shipped check lists, with each check the project's parts, joints and assembly already make applicable added to its list. So the lists depend on what the folder holds when it is created. Keep `"outputs_present"` in the checks of `[release]` in `flow.toml`: a build is attached only when that check shows it holds every output it planned.
6. A later `version.save` warns with `check.unlisted` when `flow.toml` leaves out a check the record now makes applicable, such as the assembly checks once `assembly.toml` holds operations. The warning names each check and the list to add it to. Until you add it, the check reads unknown and credits nothing. A part whose process no plugin of this release runs gets a `process.unsupported` warning instead: no list entry makes its checks run.
7. Before the first `model.build`, write `assembly.toml`, which places each part once, such as `[occurrence.wb-0001-1]` with `pn = "WB-0001"`. Do not use the part number in lower case as the id: that is the id of the part's implicit occurrence, and the build refuses it. A version with no assembly has no product STEP, viewer page or report, so its build is not attached. `project.open` builds each saved version that has no build by itself and names the jobs in its `builds`: follow those with `jobs.status`, since a repeat `model.build` only follows them (`build.coalesced`).
8. If the answer says the project is read-only, tell the user. Do not try to write to it.

A session works on one project. To work on another project, ask the user to start a new session in its folder.

## Tools

- `project.open`
- `flow.guide`
