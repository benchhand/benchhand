// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"path/filepath"
	"testing"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

// refusedList compiles a dispatch list whose first condition reads an undeclared name, with the extra flags, and
// returns the list's path and the one finding of the refusal.
func refusedList(t *testing.T, extra ...string) (string, contracts.Finding) {
	t.Helper()
	text := listHeader + "    - condition: nothing_here == \"weld\"\n      output: '\"weld-check\"'\n    - output: '\"other\"'\n"
	list := writeFile(t, filepath.Join(t.TempDir(), "d.celpolicy"), []byte(text))
	args := append([]string{"compile", "--scope", dispatchManifest(), "--kind", "dispatch"}, extra...)
	code, stdout, stderr := runTool(append(args, list)...)
	if code != 1 || stderr != "" {
		t.Fatalf("exit %d, stderr %q, stdout %s; want a refusal", code, stderr, stdout)
	}
	findings := findingLines(t, stdout)
	if len(findings) != 1 || string(findings[0].Code) != "cel.check.failed" || deref(findings[0].Subject) != dispatchScope {
		t.Fatalf("findings %s; want one cel.check.failed in scope %s", stdout, dispatchScope)
	}
	return list, findings[0]
}

// A check failure in a list on the host's disk, as a shipped list is, names the file in host_path and its place in
// line and column, and never in the message (FR-026, SC-009).
func TestCheckFailureInAHostListGivesHostPathLineAndColumn(t *testing.T) {
	list, found := refusedList(t)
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

// A project's list is named by --project-path, in path, with the same line and column, and no host_path.
func TestCheckFailureInAProjectListGivesPathLineAndColumn(t *testing.T) {
	_, found := refusedList(t, "--project-path", "design/rules/d.celpolicy")
	if deref(found.Path) != "design/rules/d.celpolicy" || found.HostPath != nil {
		t.Fatalf("finding %+v; want path design/rules/d.celpolicy and no host_path", found)
	}
	if deref(found.Line) != 4 || deref(found.Column) != 18 {
		t.Fatalf("finding %+v; want line 4, column 18", found)
	}
}
