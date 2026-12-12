#!/usr/bin/env bash

# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

# One agent task, run once in one host, by hand (spec 017 research R12), after tools/probe/run-headless.sh. The
# harness builds the host's fixed launch and resume argv and its benchhand-only configuration
# (tools/eval/release_eval/agent_hosts.py); this wrapper only picks the host, the task and the round.
# Usage: fnox exec -- tools/eval/agent/run-host.sh <claude|codex|pi> <task id> <manifest.json> [--benchhand PATH]
set -euo pipefail
if [ "$#" -lt 3 ]; then
  echo "usage: $0 <claude|codex|pi> <task id> <manifest.json> [--benchhand PATH]" >&2
  exit 2
fi
host=$1
task=$2
manifest=$3
shift 3
cd "$(dirname "$0")/../../.."
PYTHONPATH=tools/eval exec uv run python -m release_eval agents "$manifest" --hosts "$host" --task "$task" --runs 1 "$@"
