// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"path/filepath"
	"strings"
	"testing"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

const refusedText = listHeader + "    - condition: nothing_here == \"weld\"\n      output: '\"weld-check\"'\n    - output: '\"other\"'\n"

// oneFinding is the one cel.check.failed finding of a refusal, in scope dispatchScope.
func oneFinding(t *testing.T, code int, stdout, stderr string) contracts.Finding {
	t.Helper()
	if code != 1 || stderr != "" {
		t.Fatalf("exit %d, stderr %q, stdout %s; want a refusal", code, stderr, stdout)
	}
	findings := findingLines(t, stdout)
	if len(findings) != 1 || string(findings[0].Code) != "cel.check.failed" || deref(findings[0].Subject) != dispatchScope {
		t.Fatalf("findings %s; want one cel.check.failed in scope %s", stdout, dispatchScope)
	}
	return findings[0]
}

// compileProjectList compiles refusedText on standard input as a project's list, with the extra flags.
func compileProjectList(t *testing.T, extra ...string) (int, string, string) {
	t.Helper()
	root := t.TempDir()
	args := append([]string{"compile", "--scope", dispatchManifest(), "--kind", "dispatch",
		"--root", root, "--file", "d.celpolicy", "--out", filepath.Join(root, "d.celbundle.json")}, extra...)
	return runToolWithInput(refusedText, append(args, "-")...)
}

// A check failure in a list on the host's disk, as a shipped list is, names the file in host_path and its place in
// line and column, and never in the message (FR-026, SC-009).
func TestCheckFailureInAHostListGivesHostPathLineAndColumn(t *testing.T) {
	list := writeFile(t, filepath.Join(t.TempDir(), "d.celpolicy"), []byte(refusedText))
	code, stdout, stderr := runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch", list)
	found := oneFinding(t, code, stdout, stderr)
	if deref(found.HostPath) != list || found.Path != nil {
		t.Fatalf("finding %+v; want host_path %s and no path", found, list)
	}
	if deref(found.Line) != 4 || deref(found.Column) != 18 {
		t.Fatalf("finding %+v; want line 4, column 18", found)
	}
	if found.Message != "the compiler refuses the list here" {
		t.Fatalf("message %q names a place", found.Message)
	}
}

// A project's list, on standard input, is named by --project-path, in path, with the same line and column, and no
// host_path.
func TestCheckFailureInAProjectListGivesPathLineAndColumn(t *testing.T) {
	code, stdout, stderr := compileProjectList(t, "--project-path", "design/rules/d.celpolicy")
	found := oneFinding(t, code, stdout, stderr)
	if deref(found.Path) != "design/rules/d.celpolicy" || found.HostPath != nil {
		t.Fatalf("finding %+v; want path design/rules/d.celpolicy and no host_path", found)
	}
	if deref(found.Line) != 4 || deref(found.Column) != 18 {
		t.Fatalf("finding %+v; want line 4, column 18", found)
	}
}

// --project-path is for a list on standard input. On a list on the host's disk it would relabel a host file as the
// project's, so the tool refuses it with a usage error and compiles nothing.
func TestProjectPathOnAListOnDiskIsAUsageError(t *testing.T) {
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), []byte(refusedText))
	code, stdout, stderr := runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch",
		"--project-path", "design/rules/d.celpolicy", list)
	if code != 2 || stdout != "" || !strings.Contains(stderr, "--project-path") {
		t.Fatalf("exit %d, stdout %q, stderr %q; want exit 2 and a usage error naming --project-path", code, stdout, stderr)
	}
}

// --project-path is for compile only.
func TestProjectPathOnAnotherCommandIsAUsageError(t *testing.T) {
	code, stdout, stderr := runTool("check", "--scope", filepath.Join(celPackageData, gateScope+".profile.json"),
		"--project-path", "design/rules/d.celpolicy", "true")
	if code != 2 || stdout != "" || !strings.Contains(stderr, "--project-path") {
		t.Fatalf("exit %d, stdout %q, stderr %q; want exit 2 and a usage error naming --project-path", code, stdout, stderr)
	}
}

// A --project-path that isn't a project-relative path is a usage error, and nothing is compiled or written.
func TestAnInvalidProjectPathIsAUsageError(t *testing.T) {
	for name, value := range map[string]string{
		"empty":         "",
		"absolute":      "/design/rules/d.celpolicy",
		"parent":        "design/../d.celpolicy",
		"leading_up":    "../design/rules/d.celpolicy",
		"current":       "design/./rules/d.celpolicy",
		"empty_segment": "design//d.celpolicy",
	} {
		t.Run(name, func(t *testing.T) {
			code, stdout, stderr := compileProjectList(t, "--project-path", value)
			if code != 2 || stdout != "" || !strings.Contains(stderr, "--project-path") {
				t.Fatalf("exit %d, stdout %q, stderr %q; want exit 2 and a usage error naming --project-path", code, stdout, stderr)
			}
		})
	}
}
