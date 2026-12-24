// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Command benchhand-celcheck is the CEL compile tool (ADR-0020; spec 002, research R11), built with the pinned
// cel-go. Its commands are compile, verify, check, spec and version. Exit 0 is success, 1 is a refusal, whose findings
// are JSON lines of Common.Finding on standard output, and 2 is an infrastructure error, described on standard
// error, so no caller can take a failed run for a pass.
//
// compile and verify load and check the scope's profile. compile then compiles the list in the restricted profile
// (internal/policy) and publishes its bundle (internal/bundle); verify judges the list's bundle as the host does.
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

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand/tools/celcheck/internal/profile"
)

const (
	exitRefused        = 1
	exitInfrastructure = 2
)

func main() {
	os.Exit(run(os.Args[1:], os.Stdin, os.Stdout, os.Stderr))
}

func run(args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	if len(args) == 0 {
		return infrastructure(stderr, errors.New("no command: compile, verify, check, spec or version"))
	}
	switch args[0] {
	case "version":
		return runVersion(stdout, stderr)
	case "compile", "verify", "check", "spec":
		return runScoped(args[0], args[1:], stdin, stdout, stderr)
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

// options are the flags of a command that names a scope.
type options struct {
	scope   string // the scope's profile manifest
	kind    string // the list's kind (compile)
	root    string // the folder every list and bundle path must stay inside
	rootFD  int    // an inherited descriptor of root's folder, which compile publishes into (0: none)
	file    string // the list's path relative to its origin's root, for the bundle (FR-012)
	out     string // the bundle's path, when it isn't beside the list (compile)
	project string // a project list's path in the project, so that a finding names it by path (compile)
	bundle  string // the bundle to judge, when it isn't beside the list (verify)
}

// runScoped runs a command that names a scope's manifest with --scope and one more argument: a list, or - for a
// list on standard input (compile and verify), an expression (check) or a suite file (spec). The environment is
// built only from a profile that passed every check.
func runScoped(command string, args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet(command, flag.ContinueOnError)
	flags.SetOutput(stderr)
	var opts options
	flags.StringVar(&opts.scope, "scope", "", "the scope's profile manifest, <scope>.profile.json")
	flags.StringVar(&opts.kind, "kind", "", "the list's kind (compile only)")
	flags.StringVar(&opts.root, "root", "", "the folder every path must stay inside (default: the folder of the list or bundle)")
	flags.StringVar(&opts.file, "file", "", "the list's path relative to its origin's root, as the bundle records it (default: the list's path relative to --root)")
	flags.StringVar(&opts.out, "out", "", "compile: the bundle's path (default: beside the list); needs --root")
	flags.IntVar(&opts.rootFD, "root-fd", 0, "compile: a descriptor of --root's folder the caller opened and the tool inherits; the bundle is published into that folder, never into one --root's path leads to later; needs --root and --out")
	flags.StringVar(&opts.project, "project-path", "", "compile, for a list on standard input only: the list's path in the project, as rules/<file>; a finding then names it by path, not host_path")
	flags.StringVar(&opts.bundle, "bundle", "", "verify: the bundle's path (default: beside the list)")
	if err := flags.Parse(args); err != nil {
		return exitInfrastructure
	}
	if opts.scope == "" || flags.NArg() != 1 {
		return infrastructure(stderr, fmt.Errorf("usage: %s --scope <manifest> <argument>", command))
	}
	given := false
	flags.Visit(func(f *flag.Flag) { given = given || f.Name == "project-path" })
	if err := errors.Join(checkProjectPath(command, given, opts.project, flags.Arg(0)), checkRootFD(command, opts)); err != nil {
		return infrastructure(stderr, err)
	}
	verified, built, code := loadEnv(opts.scope, stdout, stderr)
	if built == nil {
		return code
	}
	switch command {
	case "check":
		return runCheck(verified, built, flags.Arg(0), stdout, stderr)
	case "compile":
		return runCompile(verified, built, opts, flags.Arg(0), stdin, stdout, stderr)
	case "spec":
		return runSpecSuite(built, flags.Arg(0), stdout, stderr)
	}
	return runVerify(verified, opts, flags.Arg(0), stdin, stdout, stderr)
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
	return checkExpression(verified, built, string(verified.Manifest.Name), want, expression, stdout, stderr)
}

func loadFailure(err error, stdout, stderr io.Writer) int {
	var refusal *profile.Refusal
	if errors.As(err, &refusal) {
		return refuse(stdout, stderr, refusal.Findings)
	}
	return infrastructure(stderr, err)
}
