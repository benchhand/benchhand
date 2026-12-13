// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"go.yaml.in/yaml/v3"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

const (
	staleFixtures  = "../../tests/fixtures/cel/stale"
	dispatchScope  = "rule_list.dispatch"
	fixtureSource  = "59fcbc0691d04cb19e9973fa637ee1480626b87c0b8dbf8c570eefed33ea900f"
	fixtureNewline = "f47d8df74a447f76b65e29efa6b762fc443f271dc15fb4febfb912bfd55381c5"
	fixtureCRLF    = "821ed75a6b9ac41fd65431db144c31a686dda4577fa9b98d5e11b6e726114e6a"
)

func dispatchManifest() string { return filepath.Join(celPackageData, dispatchScope+".profile.json") }

func fixtureList(t *testing.T) []byte {
	return mustRead(t, filepath.Join(staleFixtures, "dispatch.celpolicy"))
}

func writeFile(t *testing.T, path string, data []byte) string {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, data, 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

// compileOK runs compile for a dispatch list and expects exit 0 with no output.
func compileOK(t *testing.T, args ...string) {
	t.Helper()
	code, stdout, stderr := runTool(append([]string{"compile", "--scope", dispatchManifest(), "--kind", "dispatch"}, args...)...)
	if code != 0 || stdout != "" || stderr != "" {
		t.Fatalf("compile %v: exit %d, stdout %q, stderr %q", args, code, stdout, stderr)
	}
}

// readBundle reads a bundle strictly into the generated type, after the published schema has accepted it.
func readBundle(t *testing.T, path string) contracts.RulesBundle {
	t.Helper()
	data := mustRead(t, path)
	if pointer, ok, err := profile.ValidateSchema(profile.BundleSchema, data); err != nil || !ok {
		t.Fatalf("%s breaks Cel.Bundle at %q (%v)", path, pointer, err)
	}
	var found contracts.RulesBundle
	if err := decodeStrict(data, &found); err != nil {
		t.Fatal(err)
	}
	return found
}

// Each list gets its own bundle, named for the list, valid against the contract.
func TestCompilingTwoListsWritesTwoBundlesNamedForTheirLists(t *testing.T) {
	dir := t.TempDir()
	explained := writeFile(t, filepath.Join(dir, "first.celpolicy"), fixtureList(t))
	plain := writeFile(t, filepath.Join(dir, "second.celpolicy"), mustRead(t, filepath.Join(explanationCases, "dispatch-none-explained.celpolicy")))
	compileOK(t, explained)
	compileOK(t, plain)
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 4 {
		t.Fatalf("the folder holds %v (%v), want two lists and two bundles", entries, err)
	}
	first, second := readBundle(t, filepath.Join(dir, "first.celbundle.json")), readBundle(t, filepath.Join(dir, "second.celbundle.json"))
	if first.RuleList.File != "first.celpolicy" || second.RuleList.File != "second.celpolicy" {
		t.Errorf("files %q and %q", first.RuleList.File, second.RuleList.File)
	}
	if first.Explanation == nil || second.Explanation != nil {
		t.Error("the explanation is present exactly when every choice has one")
	}
	if first.Output.Sha256 == second.Output.Sha256 {
		t.Error("two lists of different outputs have one payload digest")
	}
}

// The bundle names the tool and cel-go versions, and an explanation has a payload digest of its own, over its own bytes.
func TestBundleNamesTheCheckerAndGivesTheExplanationItsOwnDigest(t *testing.T) {
	dir := t.TempDir()
	compileOK(t, writeFile(t, filepath.Join(dir, "d.celpolicy"), fixtureList(t)))
	found := readBundle(t, filepath.Join(dir, "d.celbundle.json"))
	want := contracts.BundleChecker{Engine: "benchhand-celcheck", Version: "0.1.0", CelGo: "v0.33.4"}
	if found.Checker != want {
		t.Errorf("checker %+v, want %+v", found.Checker, want)
	}
	if found.Explanation == nil {
		t.Fatal("no explanation")
	}
	for name, expression := range map[string]contracts.CompiledExpression{"output": found.Output, "explanation": *found.Explanation} {
		sum := sha256.Sum256(expression.Payload)
		if hex.EncodeToString(sum[:]) != string(expression.Sha256) {
			t.Errorf("the %s digest isn't the digest of its decoded payload", name)
		}
	}
	if found.Explanation.Sha256 == found.Output.Sha256 || bytes.Equal(found.Explanation.Payload, found.Output.Payload) {
		t.Error("the explanation has no payload of its own")
	}
}

// file is the list's path relative to its origin's root as the caller gives it, also for a bundle under .benchhand/rules/.
func TestRuleListFileIsThePathRelativeToTheOriginsRootAlsoUnderBenchhandRules(t *testing.T) {
	project := t.TempDir()
	list := writeFile(t, filepath.Join(project, "design", "rules", "stage", "d.celpolicy"), fixtureList(t))
	out := filepath.Join(project, ".benchhand", "rules", "stage", "d.celbundle.json")
	compileOK(t, "--root", project, "--file", "stage/d.celpolicy", "--out", out, list)
	if found := readBundle(t, out); found.RuleList.File != "stage/d.celpolicy" {
		t.Errorf("file %q, want stage/d.celpolicy", found.RuleList.File)
	}
	// Without --file, the path relative to --root is the origin's root.
	compileOK(t, "--root", filepath.Join(project, "design", "rules"), list)
	if found := readBundle(t, filepath.Join(filepath.Dir(list), "d.celbundle.json")); found.RuleList.File != "stage/d.celpolicy" {
		t.Errorf("file %q, want stage/d.celpolicy", found.RuleList.File)
	}
}

// --out under a .benchhand/rules/ folder writes there, and writes nothing beside the source.
func TestOutUnderBenchhandRulesWritesThereAndNothingBesideTheSource(t *testing.T) {
	project := t.TempDir()
	list := writeFile(t, filepath.Join(project, "design", "rules", "d.celpolicy"), fixtureList(t))
	out := filepath.Join(project, ".benchhand", "rules", "d.celbundle.json")
	compileOK(t, "--root", project, "--file", "d.celpolicy", "--out", out, list)
	if _, err := os.Stat(out); err != nil {
		t.Fatal(err)
	}
	entries, err := os.ReadDir(filepath.Dir(list))
	if err != nil || len(entries) != 1 || entries[0].Name() != "d.celpolicy" {
		t.Errorf("design/rules holds %v (%v), want only the list", entries, err)
	}
}

// Any source byte changes source_sha256, a whitespace-only edit included.
func TestAWhitespaceOnlyEditChangesTheSourceDigest(t *testing.T) {
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), fixtureList(t))
	compileOK(t, list)
	before := readBundle(t, filepath.Join(dir, "d.celbundle.json"))
	writeFile(t, list, append(fixtureList(t), '\n'))
	compileOK(t, list)
	after := readBundle(t, filepath.Join(dir, "d.celbundle.json"))
	if before.RuleList.SourceSha256 != fixtureSource || after.RuleList.SourceSha256 != fixtureNewline {
		t.Errorf("source digests %s and %s", before.RuleList.SourceSha256, after.RuleList.SourceSha256)
	}
	if before.ProfileSha256 != after.ProfileSha256 {
		t.Error("a whitespace edit changed the profile digest")
	}
}

// A changed profile gives another profile_sha256, with the source digest unchanged.
func TestAChangedProfileChangesTheProfileDigest(t *testing.T) {
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), fixtureList(t))
	compileOK(t, list)
	before := readBundle(t, filepath.Join(dir, "d.celbundle.json"))

	shipped := string(mustRead(t, dispatchManifest()))
	edited := regexp.MustCompile(`("name": "lists",\s+"version": )2`).ReplaceAllString(shipped, "${1}1")
	if edited == shipped {
		t.Fatal("the edit changed nothing")
	}
	copyDir := t.TempDir()
	manifest := writeFile(t, filepath.Join(copyDir, dispatchScope+".profile.json"), []byte(edited))
	writeFile(t, filepath.Join(copyDir, dispatchScope+".binpb"), mustRead(t, filepath.Join(celPackageData, dispatchScope+".binpb")))
	if code, stdout, stderr := runTool("compile", "--scope", manifest, "--kind", "dispatch", list); code != 0 {
		t.Fatalf("exit %d, stdout %q, stderr %q", code, stdout, stderr)
	}
	after := readBundle(t, filepath.Join(dir, "d.celbundle.json"))
	_, wantDigest, err := profile.Canonical([]byte(edited))
	if err != nil {
		t.Fatal(err)
	}
	if string(after.ProfileSha256) != wantDigest || after.ProfileSha256 == before.ProfileSha256 {
		t.Errorf("profile digests %s then %s, want the digest %s of the edited manifest", before.ProfileSha256, after.ProfileSha256, wantDigest)
	}
	if after.RuleList.SourceSha256 != before.RuleList.SourceSha256 {
		t.Error("a changed profile changed the source digest")
	}
}

// A source on standard input is hashed as it was read, and the bundle is written where --out says.
func TestASourceOnStandardInputIsHashedAsRead(t *testing.T) {
	root := t.TempDir()
	crlf := strings.ReplaceAll(string(fixtureList(t)), "\n", "\r\n")
	out := filepath.Join(root, "rules", "d.celbundle.json")
	code, stdout, stderr := runToolWithInput(crlf, "compile", "--scope", dispatchManifest(), "--kind", "dispatch",
		"--root", root, "--file", "d.celpolicy", "--out", out, "-")
	if code != 0 || stdout != "" || stderr != "" {
		t.Fatalf("exit %d, stdout %q, stderr %q", code, stdout, stderr)
	}
	found := readBundle(t, out)
	if found.RuleList.SourceSha256 != fixtureCRLF || found.RuleList.File != "d.celpolicy" {
		t.Errorf("source digest %s, file %s; want %s of the bytes read", found.RuleList.SourceSha256, found.RuleList.File, fixtureCRLF)
	}
	// verify takes the same bytes the same way.
	if code, stdout, _ := runToolWithInput(crlf, "verify", "--scope", dispatchManifest(), "--root", root, "--file", "d.celpolicy", "--bundle", out, "-"); code != 0 {
		t.Errorf("verify: exit %d, stdout %q", code, stdout)
	}
}

// A list on standard input has no folder and no path: a bundle path and a file name are the caller's to give.
func TestAListOnStandardInputNeedsItsFileAndItsBundlePath(t *testing.T) {
	root := t.TempDir()
	for _, args := range [][]string{
		{"--root", root, "--out", filepath.Join(root, "d.celbundle.json"), "-"},
		{"--file", "d.celpolicy", "-"},
	} {
		code, stdout, _ := runToolWithInput(string(fixtureList(t)), append([]string{"compile", "--scope", dispatchManifest(), "--kind", "dispatch"}, args...)...)
		if code != 2 || stdout != "" {
			t.Errorf("%v: exit %d, stdout %q; want exit 2", args, code, stdout)
		}
	}
	if entries, _ := os.ReadDir(root); len(entries) != 0 {
		t.Errorf("the root holds %v", entries)
	}
}

func requireOutsideRoot(t *testing.T, args ...string) {
	t.Helper()
	code, stdout, stderr := runTool(args...)
	findings := findingLines(t, stdout)
	if code != 1 || stderr != "" || len(findings) != 1 || findings[0].Code != "cel.path.outside_root" {
		t.Fatalf("exit %d, stdout %q, stderr %q; want exit 1 and cel.path.outside_root", code, stdout, stderr)
	}
}

// An --out outside --root, and one that goes through a link out of it, exits 1 with cel.path.outside_root and
// writes nothing outside.
func TestAnOutsideRootOrLinkedOutPathExitsOneWithOutsideRoot(t *testing.T) {
	root, outside := t.TempDir(), t.TempDir()
	list := writeFile(t, filepath.Join(root, "d.celpolicy"), fixtureList(t))
	if err := os.Symlink(outside, filepath.Join(root, "link")); err != nil {
		t.Fatal(err)
	}
	base := []string{"compile", "--scope", dispatchManifest(), "--kind", "dispatch", "--root", root}
	requireOutsideRoot(t, append(base, "--out", filepath.Join(outside, "d.celbundle.json"), list)...)
	requireOutsideRoot(t, append(base, "--out", filepath.Join(root, "..", "d.celbundle.json"), list)...)
	requireOutsideRoot(t, append(base, "--out", filepath.Join(root, "link", "d.celbundle.json"), list)...)
	if entries, _ := os.ReadDir(outside); len(entries) != 0 {
		t.Errorf("%d files written outside the root", len(entries))
	}
	if _, err := os.Stat(filepath.Join(root, "d.celbundle.json")); err == nil {
		t.Error("a bundle was written beside the list")
	}
}

// --out without --root has no root to confine the bundle to.
func TestOutNeedsARoot(t *testing.T) {
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), fixtureList(t))
	code, stdout, _ := runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch", "--out", filepath.Join(dir, "d.celbundle.json"), list)
	if code != 2 || stdout != "" {
		t.Errorf("exit %d, stdout %q; want exit 2", code, stdout)
	}
}

// A source past the 4 MiB cap, from a file or standard input, and a descriptor set past 4 MiB exit 1 with
// cel.limit.exceeded and write nothing.
func TestOversizedInputsExitOneWithTheLimitCode(t *testing.T) {
	dir := t.TempDir()
	big := append(fixtureList(t), bytes.Repeat([]byte("#"), 4_194_304)...)
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), big)
	copyScope := scopeCopy(t, unchanged, func(set []byte) []byte { return append(append([]byte{}, set...), make([]byte, 4_194_304)...) })
	for name, run := range map[string]func() (int, string, string){
		"a source file": func() (int, string, string) {
			return runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch", list)
		},
		"a source on standard input": func() (int, string, string) {
			return runToolWithInput(string(big), "compile", "--scope", dispatchManifest(), "--kind", "dispatch",
				"--root", dir, "--file", "d.celpolicy", "--out", filepath.Join(dir, "d.celbundle.json"), "-")
		},
		"a descriptor set": func() (int, string, string) {
			return runTool("compile", "--scope", copyScope, "--kind", "dispatch", list)
		},
	} {
		code, stdout, _ := run()
		findings := findingLines(t, stdout)
		if code != 1 || len(findings) != 1 || findings[0].Code != "cel.limit.exceeded" {
			t.Errorf("%s: exit %d, stdout %q; want exit 1 and cel.limit.exceeded", name, code, stdout)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, "d.celbundle.json")); err == nil {
		t.Error("a bundle was written")
	}
}

// A list the tool refuses writes no bundle, and leaves an old one as it was.
func TestARefusedListLeavesTheOldBundle(t *testing.T) {
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), mustRead(t, filepath.Join(refusalFixtures, "imports.celpolicy")))
	old := writeFile(t, filepath.Join(dir, "d.celbundle.json"), []byte("old"))
	code, _, _ := runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch", list)
	if code != 1 || string(mustRead(t, old)) != "old" {
		t.Errorf("exit %d, bundle %q; want exit 1 and the old bundle", code, mustRead(t, old))
	}
}

type staleCase struct {
	File   string `yaml:"file"`
	Code   string `yaml:"code"`
	Reason string `yaml:"reason"`
}

func verifyFixture(t *testing.T, bundleName string) (int, []contracts.Finding) {
	t.Helper()
	code, stdout, stderr := runTool("verify", "--scope", dispatchManifest(),
		"--bundle", filepath.Join(staleFixtures, bundleName+".celbundle.json"), filepath.Join(staleFixtures, "dispatch.celpolicy"))
	if stderr != "" {
		t.Fatalf("stderr %q", stderr)
	}
	if stdout == "" {
		return code, nil
	}
	return code, findingLines(t, stdout)
}

// verify reports each stale-bundle fixture with its code and reason, and passes the valid bundle the fixtures come from.
func TestVerifyReportsEachStaleFixtureWithItsReason(t *testing.T) {
	var file struct {
		Cases []staleCase `yaml:"cases"`
	}
	if err := yaml.Unmarshal(mustRead(t, filepath.Join(staleFixtures, "cases.yaml")), &file); err != nil || len(file.Cases) != 4 {
		t.Fatalf("%d cases, %v", len(file.Cases), err)
	}
	if code, findings := verifyFixture(t, "valid"); code != 0 || findings != nil {
		t.Fatalf("the valid bundle: exit %d, findings %v; the fixtures need making again (see cases.yaml)", code, findings)
	}
	for _, c := range file.Cases {
		t.Run(c.File, func(t *testing.T) {
			code, findings := verifyFixture(t, c.File)
			if code != 1 || len(findings) != 1 || string(findings[0].Code) != c.Code || !strings.Contains(findings[0].Message, c.Reason) {
				t.Errorf("exit %d, findings %+v; want one %s naming %q", code, findings, c.Code, c.Reason)
			}
		})
	}
}

// A list whose bundle is absent, or whose source changed by one byte, is reported, not passed.
func TestVerifyOfAMissingBundleAndOfAnEditedSource(t *testing.T) {
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), fixtureList(t))
	args := []string{"verify", "--scope", dispatchManifest(), list}
	if code, stdout, _ := runTool(args...); code != 1 || findingLines(t, stdout)[0].Code != "cel.bundle.missing" {
		t.Errorf("missing: exit %d, stdout %q", code, stdout)
	}
	compileOK(t, list)
	if code, stdout, _ := runTool(args...); code != 0 || stdout != "" {
		t.Errorf("fresh: exit %d, stdout %q", code, stdout)
	}
	writeFile(t, list, append(fixtureList(t), ' '))
	code, stdout, _ := runTool(args...)
	if findings := findingLines(t, stdout); code != 1 || findings[0].Code != "cel.bundle.stale" || !strings.Contains(findings[0].Message, "source_changed") {
		t.Errorf("edited: exit %d, stdout %q", code, stdout)
	}
}

// editedFixtureBundle writes the valid fixture bundle with change applied to its JSON, and returns its path.
func editedFixtureBundle(t *testing.T, dir string, change func(map[string]any)) string {
	t.Helper()
	var document map[string]any
	if err := json.Unmarshal(mustRead(t, filepath.Join(staleFixtures, "valid.celbundle.json")), &document); err != nil {
		t.Fatal(err)
	}
	change(document)
	out, err := json.Marshal(document)
	if err != nil {
		t.Fatal(err)
	}
	return writeFile(t, filepath.Join(dir, "edited.celbundle.json"), out)
}

// requireStale checks that verify gave exit 1 and one cel.bundle.stale finding naming source_changed.
func requireStale(t *testing.T, what string, code int, stdout string) {
	t.Helper()
	findings := findingLines(t, stdout)
	if code != 1 || len(findings) != 1 || string(findings[0].Code) != "cel.bundle.stale" || !strings.Contains(findings[0].Message, "source_changed") {
		t.Errorf("%s: exit %d, stdout %q; want one cel.bundle.stale naming source_changed", what, code, stdout)
	}
}

// A bundle whose explanation was deleted, with every digest untouched, isn't the bundle of a list that has
// explanations: it is stale.
func TestVerifyRefusesADeletedExplanation(t *testing.T) {
	deleted := editedFixtureBundle(t, t.TempDir(), func(b map[string]any) { delete(b, "explanation") })
	code, stdout, _ := runTool("verify", "--scope", dispatchManifest(), "--bundle", deleted, filepath.Join(staleFixtures, "dispatch.celpolicy"))
	requireStale(t, "deleted explanation", code, stdout)
}

// A bundle with an explanation the list doesn't call for isn't the bundle of that list either.
func TestVerifyRefusesAnExplanationTheListDoesNotCallFor(t *testing.T) {
	dir := t.TempDir()
	plain := writeFile(t, filepath.Join(dir, "plain.celpolicy"), mustRead(t, filepath.Join(explanationCases, "dispatch-none-explained.celpolicy")))
	compileOK(t, plain)
	bundlePath := filepath.Join(dir, "plain.celbundle.json")
	var document map[string]any
	if err := json.Unmarshal(mustRead(t, bundlePath), &document); err != nil {
		t.Fatal(err)
	}
	document["explanation"] = document["output"]
	added, err := json.Marshal(document)
	if err != nil {
		t.Fatal(err)
	}
	writeFile(t, bundlePath, added)
	code, stdout, _ := runTool("verify", "--scope", dispatchManifest(), plain)
	requireStale(t, "added explanation", code, stdout)
}

// One list compiled under two different roots gives the same bundle, byte for byte.
func TestTheSameListCompiledUnderTwoRootsGivesTheSameBundleBytes(t *testing.T) {
	var bundles [2][]byte
	for i := range bundles {
		root := t.TempDir()
		list := writeFile(t, filepath.Join(root, "design", "rules", "d.celpolicy"), fixtureList(t))
		compileOK(t, "--root", root, list)
		bundles[i] = mustRead(t, filepath.Join(root, "design", "rules", "d.celbundle.json"))
	}
	if len(bundles[0]) == 0 || !bytes.Equal(bundles[0], bundles[1]) {
		t.Errorf("the bundles differ (%d and %d bytes)", len(bundles[0]), len(bundles[1]))
	}
}

// An --out that is the list's own file is refused before anything is written; the source stays as it was.
func TestOutNamingTheSourceIsRefusedAndTheSourceKept(t *testing.T) {
	root := t.TempDir()
	source := writeFile(t, filepath.Join(root, "x.celpolicy"), fixtureList(t))
	code, stdout, _ := runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch", "--root", root,
		"--out", source, source)
	findings := findingLines(t, stdout)
	if code != 1 || len(findings) != 1 || string(findings[0].Code) != "cel.path.outside_root" {
		t.Errorf("exit %d, stdout %q; want exit 1 and cel.path.outside_root", code, stdout)
	}
	if got := mustRead(t, source); !bytes.Equal(got, fixtureList(t)) {
		t.Error("the source was replaced")
	}
	entries, err := os.ReadDir(root)
	if err != nil || len(entries) != 1 {
		t.Errorf("the folder holds %v (%v); want the source alone", entries, err)
	}
}

// A --file that isn't a .celpolicy name is refused, for compile and for verify.
func TestAFileThatIsNotACelpolicyNameIsRefused(t *testing.T) {
	root := t.TempDir()
	source := writeFile(t, filepath.Join(root, "x.celbundle.json"), fixtureList(t))
	for _, command := range []string{"compile", "verify"} {
		args := []string{command, "--scope", dispatchManifest(), "--root", root, "--file", "x.celbundle.json"}
		if command == "compile" {
			args = append(args, "--kind", "dispatch", "--out", filepath.Join(root, "y.celbundle.json"))
		} else {
			args = append(args, "--bundle", filepath.Join(root, "y.celbundle.json"))
		}
		code, stdout, stderr := runTool(append(args, source)...)
		if code != 2 || stdout != "" || !strings.Contains(stderr, ".celpolicy") {
			t.Errorf("%s: exit %d, stdout %q, stderr %q; want exit 2 naming .celpolicy", command, code, stdout, stderr)
		}
	}
	if entries, _ := os.ReadDir(root); len(entries) != 1 {
		t.Errorf("the folder holds %v; want the source alone", entries)
	}
}

// A list file whose own name isn't .celpolicy is refused even when --file carries the right label, for compile
// and for verify, and nothing is written.
func TestAListFileNotNamedCelpolicyIsRefusedDespiteAGoodFileLabel(t *testing.T) {
	root := t.TempDir()
	source := writeFile(t, filepath.Join(root, "dispatch.yaml"), fixtureList(t))
	for _, command := range []string{"compile", "verify"} {
		args := []string{command, "--scope", dispatchManifest(), "--root", root, "--file", "dispatch.celpolicy"}
		if command == "compile" {
			args = append(args, "--kind", "dispatch", "--out", filepath.Join(root, "dispatch.celbundle.json"))
		} else {
			args = append(args, "--bundle", filepath.Join(root, "dispatch.celbundle.json"))
		}
		code, stdout, stderr := runTool(append(args, source)...)
		if code != 2 || stdout != "" || !strings.Contains(stderr, ".celpolicy") {
			t.Errorf("%s: exit %d, stdout %q, stderr %q; want exit 2 naming .celpolicy", command, code, stdout, stderr)
		}
	}
	if entries, _ := os.ReadDir(root); len(entries) != 1 {
		t.Errorf("the folder holds %v; want the source alone", entries)
	}
}
