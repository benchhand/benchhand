// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Command benchhand-celcheck is the CEL compile tool (ADR-0020; spec 002, research R11), built with the pinned
// cel-go. Its commands, compile, verify, check and version, come with spec 002's B4 tasks. Until then it
// refuses every call with exit 2, an infrastructure error, so no caller can take a run of it for a pass.
package main

import (
	"fmt"
	"io"
	"os"
)

// exitInfrastructure is the exit code of an infrastructure error (research R11).
const exitInfrastructure = 2

func main() {
	os.Exit(run(os.Args[1:], os.Stderr))
}

func run(args []string, stderr io.Writer) int {
	_, _ = fmt.Fprintf(stderr, "benchhand-celcheck: no command is built yet (spec 002 B4); %d arguments refused, nothing checked\n", len(args))
	return exitInfrastructure
}
