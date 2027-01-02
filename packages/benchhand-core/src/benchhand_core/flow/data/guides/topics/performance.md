<!--
SPDX-FileCopyrightText: 2027 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Performance

Goal: Find where a build's time went, and which stage to look at first.

## One build

- Once a build job ends, `jobs.result` gives its `timing` beside the result. It lists the top-level stages in the order the build runs them, each with the seconds of all its runs summed, and the five slowest stages of any level. A stage that did none of its work, such as export without a FreeCAD document, is left out.
- Where you have a shell, `benchhand jobs timing <job_id>` prints the same report as a table, and with `--json` as the envelope. It reads the job that an earlier server ran and starts nothing.
- The job's log holds each stage's start and end line, with its wall time, so a build that is still running shows the stage it is in.

## Across builds

The server also keeps metrics, on this machine only, in `.benchhand/metrics.jsonl` beside the job journal. Each line is one metric point of about 30 seconds: its name, its attributes and a count, a sum, the smallest and the largest value, or a counter's value.

- The stage times, by stage and by the provider that ran it.
- The part cache and the result cache: the lookups that found a reusable entry and the ones that found none, by kind. A part that misses every build is rebuilt every build.
- Each provider request: its wait for a free slot before it was sent, and its time from then to its reply. A long wait means the provider was busy with other requests.
- Each job that ended, by its kind and its status.

The attributes hold names only, never a path, a version, a part number or your text. Past 4 MiB the file moves to `.benchhand/metrics.1.jsonl`, so the two hold at most 8 MiB. Nothing is sent anywhere unless the user asks for it (`BENCHHAND_METRICS_OTLP=1`), and `BENCHHAND_METRICS=off` turns the file off.

## What to do with it

- Compare two builds by their `timing`, never by one reading: a loaded machine slows every stage.
- A stage that grows with each part, such as parts or checks, points at the parts themselves: a part whose `model.py` does more work, or a part the cache never reuses.
- Report a slow stage to the user with its seconds and the build's job id. Never change a check, a tolerance or a part to make a build faster unless the user asks.

## Working on benchhand itself

A developer of benchhand profiles one workload with `task profile -- <command>`, in a checkout, and picks the profiler by the question it answers. `docs/performance.md` in the repository holds the table of questions and tools and the steps before a release. That is development work, not part of a design's flow.
