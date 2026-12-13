// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// suiteText holds one test of each outcome the spec command reports: a value, a parse error, a check error, an
// evaluation error, and an unchecked test (disableCheck) that evaluates although the checker would refuse it.
const suiteText = `[{"name":"f","sections":[{"name":"s","tests":[
 {"name":"value","expr":"1 + 2"},
 {"name":"parse","expr":"1 +"},
 {"name":"check","expr":"1 + 'a'"},
 {"name":"eval","expr":"1 / 0"},
 {"name":"unchecked","expr":"1 + 'a'","disableCheck":true}
]}]}]`

func TestSpecWritesOneRowPerTestInTheScopesEnvironment(t *testing.T) {
	suite := filepath.Join(t.TempDir(), "suite.json")
	if err := os.WriteFile(suite, []byte(suiteText), 0o600); err != nil {
		t.Fatal(err)
	}
	code, stdout, stderr := runTool("spec", "--scope", filepath.Join(celPackageData, gateScope+".profile.json"), suite)
	if code != 0 || stderr != "" {
		t.Fatalf("exit %d, stderr %q; want exit 0 and no stderr", code, stderr)
	}
	// The engine's own message text is not asserted: it is diagnostic and changes with the pinned cel-go.
	want := []string{
		`f/s/value: value {"int64Value":"3"}`,
		"f/s/parse: parse_error",
		"f/s/check: check_error",
		"f/s/eval: eval_error",
		"f/s/unchecked: eval_error",
	}
	var got []string
	for _, line := range strings.Split(strings.TrimSuffix(stdout, "\n"), "\n") {
		var row specRow
		if err := json.Unmarshal([]byte(line), &row); err != nil {
			t.Fatalf("%q isn't a row: %v", line, err)
		}
		summary := row.File + "/" + row.Section + "/" + row.Name + ": " + row.Outcome
		if row.Outcome == "value" {
			summary += " " + string(row.Value)
		}
		got = append(got, summary)
	}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Fatalf("rows:\n%s\nwant:\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
}

func TestSpecOfAnUnreadableSuiteIsAnInfrastructureError(t *testing.T) {
	manifest := filepath.Join(celPackageData, gateScope+".profile.json")
	notSuite := filepath.Join(t.TempDir(), "suite.json")
	if err := os.WriteFile(notSuite, []byte(`{"not":"a list"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	for name, suite := range map[string]string{"missing": filepath.Join(t.TempDir(), "absent.json"), "not a suite": notSuite} {
		t.Run(name, func(t *testing.T) {
			code, stdout, stderr := runTool("spec", "--scope", manifest, suite)
			if code != 2 || stdout != "" || stderr == "" {
				t.Fatalf("exit %d, stdout %q, stderr %q; want exit 2, no stdout and a message", code, stdout, stderr)
			}
		})
	}
}
