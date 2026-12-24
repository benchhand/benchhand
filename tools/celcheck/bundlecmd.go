// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"errors"
	"fmt"
	"io"
	"path/filepath"
	"strings"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand/tools/celcheck/internal/bundle"
	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand/tools/celcheck/internal/profile"
)

const stdinPath = "-"

// list is a rule list as the caller names it: the path it gave (stdinPath for standard input), the exact bytes
// read once, and the list's path relative to its origin's root for the bundle.
type list struct {
	path   string
	source []byte
	file   string
}

// readList reads the list's bytes once; they are hashed and compiled as read (FR-046).
func readList(opts options, arg string, stdin io.Reader, scope string) (*list, error) {
	where := bundle.Location{Root: opts.root, Path: arg, Scope: scope}
	var source []byte
	var err error
	if arg == stdinPath {
		source, err = bundle.ReadStdin(stdin, where)
	} else {
		source, err = bundle.ReadFile(where, bundle.MaxSourceBytes, "MAX_SOURCE_BYTES", "the source")
	}
	if err != nil {
		return nil, err
	}
	file, err := listFile(opts, arg)
	if err != nil {
		return nil, err
	}
	return &list{path: arg, source: source, file: file}, nil
}

// listFile is the list's path relative to its origin's root: --file as given, or the list's path relative to
// --root (to its own folder without --root). A list on standard input has no path, so it needs --file.
func listFile(opts options, arg string) (string, error) {
	if opts.file != "" {
		if !strings.HasSuffix(opts.file, bundle.ListSuffix) {
			return "", fmt.Errorf("--file %s isn't a %s file: a list's path ends in %s", opts.file, bundle.ListSuffix, bundle.ListSuffix)
		}
		return opts.file, nil
	}
	if arg == stdinPath {
		return "", errors.New("a list on standard input needs --file, its path relative to its origin's root")
	}
	root := opts.root
	if root == "" {
		return filepath.Base(arg), nil
	}
	absRoot, rootErr := filepath.Abs(root)
	absList, listErr := filepath.Abs(arg)
	if rootErr != nil || listErr != nil {
		return "", errors.Join(rootErr, listErr)
	}
	rel, err := filepath.Rel(absRoot, absList)
	if err != nil {
		return "", err
	}
	return filepath.ToSlash(rel), nil
}

// checkProjectPath refuses a given --project-path that can't name a project's list: one on any command but compile, or for
// a list that isn't on standard input (a list on the host's disk is a host file, never a project's), or a value that
// isn't a project-relative path: empty, absolute, or with a . or .. segment. A --project-path that isn't given is always accepted.
func checkProjectPath(command string, given bool, project, arg string) error {
	if !given {
		return nil
	}
	if command != "compile" || arg != stdinPath {
		return errors.New("--project-path names the list of a compile that reads it on standard input (-), and no other")
	}
	if strings.HasPrefix(project, "/") || strings.Contains(project, "\\") {
		return fmt.Errorf("--project-path %s isn't a project-relative path", project)
	}
	for _, segment := range strings.Split(project, "/") {
		if segment == "" || segment == "." || segment == ".." {
			return fmt.Errorf("--project-path %s isn't a project-relative path: no empty, . or .. segment", project)
		}
	}
	return nil
}

// checkRootFD refuses a --root-fd on any command but compile, or without the --root and --out it publishes into, or
// that can't name an inherited folder: a descriptor below 3 is standard input, output or error.
func checkRootFD(command string, opts options) error {
	if opts.rootFD == 0 {
		return nil
	}
	if command != "compile" || opts.root == "" || opts.out == "" {
		return errors.New("--root-fd names the folder of --root that a compile publishes its --out bundle into, and needs both")
	}
	if opts.rootFD < 3 {
		return fmt.Errorf("--root-fd %d is a standard stream, not an inherited folder", opts.rootFD)
	}
	return nil
}

// checkListPath refuses a list file whose own path doesn't end in .cel.toml, before anything opens it. Standard
// input has no path to check; --file names it instead.
func checkListPath(arg string) error {
	if arg != stdinPath && !strings.HasSuffix(arg, bundle.ListSuffix) {
		return fmt.Errorf("the list %s isn't a %s file: a list's path ends in %s", arg, bundle.ListSuffix, bundle.ListSuffix)
	}
	return nil
}

// besideList is the bundle's default path, next to the list; a list on standard input has no folder.
func besideList(arg, flagName string) (string, error) {
	if arg == stdinPath {
		return "", fmt.Errorf("a list on standard input needs %s, the bundle's path", flagName)
	}
	return bundle.BundlePath(arg)
}

// runCompile compiles the list in the restricted profile and publishes its bundle: beside the list, or at --out
// inside --root. The kind must be the kind of the scope's slot. Nothing is written for a list the tool refuses.
func runCompile(verified *profile.Verified, built *cel.Env, opts options, arg string, stdin io.Reader, stdout, stderr io.Writer) int {
	scope := string(verified.Manifest.Name)
	kind := contracts.RuleListKind(opts.kind)
	if contracts.ScopeSlots[scope] != contracts.ScopeSlot(kind) {
		return infrastructure(stderr, fmt.Errorf("the scope %s doesn't hold lists of kind %q: give --kind with the scope's own kind", scope, kind))
	}
	if err := checkListPath(arg); err != nil {
		return infrastructure(stderr, err)
	}
	destination, err := compileDestination(opts, arg)
	if err != nil {
		return infrastructure(stderr, err)
	}
	if err := bundle.RefuseSource(bundle.Location{Root: opts.root, Path: destination, Scope: scope}, arg); err != nil {
		return loadFailure(err, stdout, stderr)
	}
	found, err := readList(opts, arg, stdin, scope)
	if err != nil {
		return loadFailure(err, stdout, stderr)
	}
	compiled, err := compileList(verified, built, found, arg, kind)
	if err != nil {
		return loadFailure(projectNamed(err, arg, opts.project), stdout, stderr)
	}
	tool, err := checker()
	if err != nil {
		return infrastructure(stderr, err)
	}
	data, err := bundle.Build(compiled, verified.Digest, tool, bundle.List{File: found.file, Scope: scope, Kind: kind, Source: found.source})
	if err != nil {
		return loadFailure(err, stdout, stderr)
	}
	if err := bundle.Publish(bundle.Location{Root: opts.root, RootFD: opts.rootFD, Path: destination, Scope: scope}, data); err != nil {
		return loadFailure(err, stdout, stderr)
	}
	return 0
}

// projectNamed names a project list's findings by its project path: each finding that names the list as the caller
// gave it, in host_path, names project instead in path, with the line and column it has. An empty project, or an
// error that isn't a refusal, comes back as it was.
func projectNamed(err error, arg, project string) error {
	var refusal *profile.Refusal
	if project == "" || !errors.As(err, &refusal) {
		return err
	}
	for i, finding := range refusal.Findings {
		if finding.HostPath != nil && *finding.HostPath == arg {
			refusal.Findings[i].HostPath = nil
			named := contracts.ProjectPath(project)
			refusal.Findings[i].Path = &named
		}
	}
	return refusal
}

func compileDestination(opts options, arg string) (string, error) {
	if opts.out == "" {
		return besideList(arg, "--out")
	}
	if opts.root == "" {
		return "", errors.New("--out needs --root, the folder the bundle must stay inside")
	}
	return opts.out, nil
}

// runVerify judges the list's bundle as the host does (FR-024, FR-045): exit 0 for a valid bundle, exit 1 with
// one finding for the first judgement it fails.
func runVerify(verified *profile.Verified, opts options, arg string, stdin io.Reader, stdout, stderr io.Writer) int {
	scope := string(verified.Manifest.Name)
	kind := contracts.RuleListKind(contracts.ScopeSlots[scope])
	if _, known := profile.KindOutputType(kind); !known {
		return infrastructure(stderr, fmt.Errorf("the scope %s doesn't hold rule lists, so it has no bundles", scope))
	}
	if err := checkListPath(arg); err != nil {
		return infrastructure(stderr, err)
	}
	path := opts.bundle
	if path == "" {
		var err error
		if path, err = besideList(arg, "--bundle"); err != nil {
			return infrastructure(stderr, err)
		}
	}
	found, err := readList(opts, arg, stdin, scope)
	if err != nil {
		return loadFailure(err, stdout, stderr)
	}
	where := bundle.Location{Root: opts.root, Path: path, Scope: scope}
	data, err := bundle.ReadFile(where, bundle.MaxBundleBytes, "MAX_ARTIFACT_BYTES", "the bundle")
	if bundle.IsMissing(err) {
		err = bundle.Missing(where)
	}
	if err != nil {
		return loadFailure(err, stdout, stderr)
	}
	want := bundle.Expected{
		List:          bundle.List{File: found.file, Scope: scope, Kind: kind, Source: found.source},
		ProfileDigest: verified.Digest,
		Checkers:      verified.Manifest.CheckersOfRecord,
	}
	if err := bundle.Verify(where, data, want); err != nil {
		return loadFailure(err, stdout, stderr)
	}
	return 0
}
