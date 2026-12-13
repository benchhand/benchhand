// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

const gateScope = "flow.gate"

// runTool runs the tool's entry point and returns its exit code, standard output and standard error.
func runTool(args ...string) (int, string, string) {
	var stdout, stderr bytes.Buffer
	code := run(args, &stdout, &stderr)
	return code, stdout.String(), stderr.String()
}

// scopeCopy copies the shipped manifest and descriptor set of the gate scope into a folder of its own, with
// edit applied to the manifest's text and descriptorEdit applied to the descriptor set's bytes, and returns the
// manifest's path.
func scopeCopy(t *testing.T, edit func(string) string, descriptorEdit func([]byte) []byte) string {
	t.Helper()
	manifest, err := os.ReadFile(filepath.Join(celPackageData, gateScope+".profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	set, err := os.ReadFile(filepath.Join(celPackageData, gateScope+".binpb"))
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	path := filepath.Join(dir, gateScope+".profile.json")
	if err := os.WriteFile(path, []byte(edit(string(manifest))), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, gateScope+".binpb"), descriptorEdit(set), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func unchanged(text string) string { return text }

func unchangedBytes(data []byte) []byte { return data }

// findingLines decodes the JSON lines of standard output, each strictly into a generated Finding.
func findingLines(t *testing.T, stdout string) []contracts.Finding {
	t.Helper()
	var findings []contracts.Finding
	for _, line := range strings.Split(strings.TrimSuffix(stdout, "\n"), "\n") {
		var finding contracts.Finding
		if err := decodeStrict([]byte(line), &finding); err != nil {
			t.Fatalf("%q isn't a Common.Finding: %v", line, err)
		}
		findings = append(findings, finding)
	}
	return findings
}

// A refusal is exit 1 and one finding per cause, before any environment is built: each altered manifest is one
// the checker would otherwise build without an error.
func TestProfileRefusalsExitOneWithTheirCode(t *testing.T) {
	cases := map[string]struct {
		manifest   func(string) string
		descriptor func([]byte) []byte
		code       string
		pointer    string
	}{
		"altered descriptor set bytes": {
			// A trailing unknown field (15, varint 1) keeps the bytes a valid FileDescriptorSet.
			manifest:   unchanged,
			descriptor: func(set []byte) []byte { return append(append([]byte{}, set...), 0x78, 0x01) },
			code:       "cel.descriptor_set.mismatch",
		},
		"unknown extension version": {
			manifest: func(text string) string {
				return regexp.MustCompile(`("name": "sets",\s+"version": )0`).ReplaceAllString(text, "${1}1")
			},
			descriptor: unchangedBytes,
			code:       "cel.extension.unsupported",
			pointer:    "/extensions/3",
		},
		"unsupported option": {
			manifest: func(text string) string {
				return strings.Replace(text, "\"cross_type_numeric_comparisons\": false", "\"cross_type_numeric_comparisons\": true", 1)
			},
			descriptor: unchangedBytes,
			code:       "cel.option.unsupported",
			pointer:    "/options/cross_type_numeric_comparisons",
		},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			path := scopeCopy(t, c.manifest, c.descriptor)
			shipped := mustRead(t, filepath.Join(celPackageData, gateScope+".profile.json"))
			if (string(mustRead(t, path)) == string(shipped)) == (c.pointer != "") {
				t.Fatal("the case's manifest edit changed nothing, or changed what it should leave")
			}
			code, stdout, stderr := runTool("check", "--scope", path, "true")
			if code != 1 || stderr != "" {
				t.Fatalf("exit %d, stderr %q; want exit 1 and no stderr", code, stderr)
			}
			assertOneRefusal(t, findingLines(t, stdout), path, c.code, c.pointer)
		})
	}
}

func assertOneRefusal(t *testing.T, findings []contracts.Finding, path, code, pointer string) {
	t.Helper()
	if len(findings) != 1 || string(findings[0].Code) != code {
		t.Fatalf("findings %+v; want one %s", findings, code)
	}
	if findings[0].HostPath == nil || *findings[0].HostPath != path {
		t.Errorf("host_path %v, want %s", findings[0].HostPath, path)
	}
	if pointer != "" && (findings[0].Pointer == nil || *findings[0].Pointer != pointer) {
		t.Errorf("pointer %v, want %s", findings[0].Pointer, pointer)
	}
}

func mustRead(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// The same refusals stop compile and verify, which would otherwise exit 2 for being unbuilt.
func TestCompileAndVerifyRefuseABadProfileBeforeAnythingElse(t *testing.T) {
	path := scopeCopy(t, unchanged, func(set []byte) []byte { return append(append([]byte{}, set...), 0x78, 0x01) })
	for _, args := range [][]string{
		{"compile", "--scope", path, "--kind", "dispatch", "list.celpolicy"},
		{"verify", "--scope", path, "list.celpolicy"},
	} {
		code, stdout, _ := runTool(args...)
		if code != 1 || findingLines(t, stdout)[0].Code != "cel.descriptor_set.mismatch" {
			t.Errorf("%s: exit %d, stdout %q", args[0], code, stdout)
		}
	}
}

// compile and verify aren't built, so a good profile gives exit 2 and no output: never a pass.
func TestCompileAndVerifyOfAGoodProfileAreInfrastructureErrorsUntilBuilt(t *testing.T) {
	path := scopeCopy(t, unchanged, unchangedBytes)
	for _, args := range [][]string{
		{"compile", "--scope", path, "--kind", "dispatch", "list.celpolicy"},
		{"verify", "--scope", path, "list.celpolicy"},
	} {
		code, stdout, stderr := runTool(args...)
		if code != 2 || stdout != "" || !strings.Contains(stderr, args[0]+" isn't built yet") {
			t.Errorf("%s: exit %d, stdout %q, stderr %q", args[0], code, stdout, stderr)
		}
	}
}

func TestCheckAcceptsAnExpressionOfTheScope(t *testing.T) {
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	code, stdout, stderr := runTool("check", "--scope", path, "gate.stage == 'x' || [1, 2, 3].last() == optional.of(3)")
	if code != 0 || stdout != "" || stderr != "" {
		t.Fatalf("exit %d, stdout %q, stderr %q; want a silent 0", code, stdout, stderr)
	}
}

func TestCheckRefusesAnUndeclaredNameAtItsPosition(t *testing.T) {
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	code, stdout, _ := runTool("check", "--scope", path, "true && nothing_here")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	findings := findingLines(t, stdout)
	if len(findings) != 1 || findings[0].Code != "cel.check.failed" || *findings[0].Line != 1 || *findings[0].Column != 9 {
		t.Fatalf("findings %s", stdout)
	}
}

func TestMissingManifestAndUsageErrorsAreInfrastructureErrors(t *testing.T) {
	for _, args := range [][]string{
		{},
		{"nonsense"},
		{"check", "--scope", filepath.Join(t.TempDir(), "absent.profile.json"), "true"},
		{"check", "true"},
	} {
		if code, stdout, _ := runTool(args...); code != 2 || stdout != "" {
			t.Errorf("%v: exit %d, stdout %q; want exit 2 and no stdout", args, code, stdout)
		}
	}
}

// version prints the checker as Cel.Profile.Checker writes it: equal to the one in each generated manifest.
func TestVersionPrintsTheCheckerOfRecordOfEveryGeneratedManifest(t *testing.T) {
	code, stdout, stderr := runTool("version")
	if code != 0 || stderr != "" {
		t.Fatalf("exit %d, stderr %q", code, stderr)
	}
	if stdout != "{\"engine\":\"benchhand-celcheck\",\"version\":\"0.1.0\",\"cel_go\":\"v0.33.4\"}\n" {
		t.Fatalf("version printed %q", stdout)
	}
	var printed contracts.Checker
	if err := decodeStrict([]byte(stdout), &printed); err != nil {
		t.Fatal(err)
	}
	manifests, err := filepath.Glob(filepath.Join(celPackageData, "*.profile.json"))
	if err != nil || len(manifests) == 0 {
		t.Fatalf("no manifest: %v", err)
	}
	for _, path := range manifests {
		var profile contracts.EnvironmentProfile
		if err := decodeStrict(mustRead(t, path), &profile); err != nil {
			t.Fatal(err)
		}
		if !hasChecker(profile.CheckersOfRecord, printed) {
			t.Errorf("%s: checkers of record %v lack %v", filepath.Base(path), profile.CheckersOfRecord, printed)
		}
	}
}

func hasChecker(list []contracts.Checker, want contracts.Checker) bool {
	encoded, _ := json.Marshal(want)
	for _, item := range list {
		if got, _ := json.Marshal(item); bytes.Equal(got, encoded) {
			return true
		}
	}
	return false
}
