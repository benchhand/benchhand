// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Command benchhand-celcheck is the CEL compile tool (ADR-0020; spec 002, research R11), built with the pinned
// cel-go. Its commands are compile, verify, check, spec and version. Exit 0 is success, 1 is a refusal, whose findings
// are JSON lines of Common.Finding on standard output, and 2 is an infrastructure error, described on standard
// error, so no caller can take a failed run for a pass.
//
// compile and verify load and check the scope's profile, then stop with exit 2: the restricted-profile compiler
// (CP-7) and the bundle writer (CP-8) aren't built yet.
//
// spec runs a cel-spec simple test file in the scope's environment and writes one JSON line per test (FR-037).
package main

import (
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	_ "time/tzdata" // the zone database inside the binary, so a timestamp's zone name doesn't depend on the host

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

const (
	exitRefused        = 1
	exitInfrastructure = 2
)

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, os.Stderr))
}

func run(args []string, stdout, stderr io.Writer) int {
	if len(args) == 0 {
		return infrastructure(stderr, errors.New("no command: compile, verify, check, spec or version"))
	}
	switch args[0] {
	case "version":
		return runVersion(stdout, stderr)
	case "compile", "verify", "check", "spec":
		return runScoped(args[0], args[1:], stdout, stderr)
	}
	return infrastructure(stderr, fmt.Errorf("unknown command %q", args[0]))
}

func infrastructure(stderr io.Writer, err error) int {
	_, _ = fmt.Fprintf(stderr, "benchhand-celcheck: %v\n", err)
	return exitInfrastructure
}

func runVersion(stdout, stderr io.Writer) int {
	built, err := checker()
	if err != nil {
		return infrastructure(stderr, err)
	}
	return writeJSONLine(stdout, stderr, built)
}

func writeJSONLine(stdout, stderr io.Writer, value any) int {
	encoded, err := json.Marshal(value)
	if err != nil {
		return infrastructure(stderr, err)
	}
	if _, err := fmt.Fprintf(stdout, "%s\n", encoded); err != nil {
		return infrastructure(stderr, err)
	}
	return 0
}

// refuse writes the findings of a refusal to stdout, one JSON line each, and returns exit 1.
func refuse(stdout, stderr io.Writer, findings []contracts.Finding) int {
	for _, finding := range findings {
		if code := writeJSONLine(stdout, stderr, finding); code != 0 {
			return code
		}
	}
	return exitRefused
}

// runScoped runs a command that names a scope's manifest with --scope and one more argument: a list (compile and
// verify), an expression (check) or a suite file (spec). The environment is built only from a profile that passed every check.
func runScoped(command string, args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet(command, flag.ContinueOnError)
	flags.SetOutput(stderr)
	scope := flags.String("scope", "", "the scope's profile manifest, <scope>.profile.json")
	if command == "compile" {
		flags.String("kind", "", "the list's kind")
	}
	if err := flags.Parse(args); err != nil {
		return exitInfrastructure
	}
	if *scope == "" || flags.NArg() != 1 {
		return infrastructure(stderr, fmt.Errorf("usage: %s --scope <manifest> <argument>", command))
	}
	verified, built, code := loadEnv(*scope, stdout, stderr)
	if built == nil {
		return code
	}
	switch command {
	case "check":
		return runCheck(verified, built, flags.Arg(0), stdout, stderr)
	case "spec":
		return runSpecSuite(built, flags.Arg(0), stdout, stderr)
	}
	return infrastructure(stderr, fmt.Errorf("%s isn't built yet (spec 002, CP-7 and CP-8)", command))
}

// loadEnv loads the manifest and builds its environment. It returns a nil environment and the exit code when the
// manifest is refused or can't be read.
func loadEnv(manifest string, stdout, stderr io.Writer) (*profile.Verified, *cel.Env, int) {
	verified, err := profile.Load(manifest)
	if err != nil {
		return nil, nil, loadFailure(err, stdout, stderr)
	}
	built, err := profile.NewEnv(verified)
	if err != nil {
		return nil, nil, loadFailure(err, stdout, stderr)
	}
	return verified, built, 0
}

func runCheck(verified *profile.Verified, built *cel.Env, expression string, stdout, stderr io.Writer) int {
	want, err := profile.SlotOutputType(verified)
	if err != nil {
		return loadFailure(err, stdout, stderr)
	}
	return checkExpression(built, string(verified.Manifest.Name), want, expression, stdout, stderr)
}

func loadFailure(err error, stdout, stderr io.Writer) int {
	var refusal *profile.Refusal
	if errors.As(err, &refusal) {
		return refuse(stdout, stderr, refusal.Findings)
	}
	return infrastructure(stderr, err)
}
