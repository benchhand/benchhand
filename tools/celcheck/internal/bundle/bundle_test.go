// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package bundle

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"testing"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand/tools/celcheck/internal/policy"
	"github.com/benchhand/benchhand/tools/celcheck/internal/profile"
)

const (
	celPackageData = "../../../../packages/benchhand-contracts/src/benchhand_contracts/cel"
	staleFixtures  = "../../../../tests/fixtures/cel/stale"
	dispatchScope  = "rule_list.dispatch"
)

var tool = func() contracts.Checker {
	celGo := contracts.Version("v0.33.4")
	return contracts.Checker{Engine: contracts.CheckerEngineBenchhandCelcheck, Version: "0.1.0", CelGo: &celGo}
}()

func readFile(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// dispatchBundle compiles the fixture list in the shipped dispatch scope and returns its bundle, with what the host
// would hold against it.
func dispatchBundle(t *testing.T) ([]byte, Expected) {
	t.Helper()
	verified, err := profile.Load(filepath.Join(celPackageData, dispatchScope+".profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	built, err := profile.NewEnv(verified)
	if err != nil {
		t.Fatal(err)
	}
	source := readFile(t, filepath.Join(staleFixtures, "dispatch.cel.toml"))
	compiled, err := policy.Compile(built, dispatchScope, "dispatch.cel.toml", "dispatch.cel.toml", source, contracts.RuleListKindDispatch)
	if err != nil {
		t.Fatal(err)
	}
	list := List{File: "dispatch.cel.toml", Scope: dispatchScope, Kind: contracts.RuleListKindDispatch, Source: source}
	data, err := Build(compiled, verified.Digest, tool, list)
	if err != nil {
		t.Fatal(err)
	}
	return data, Expected{List: list, ProfileDigest: verified.Digest, Checkers: verified.Manifest.CheckersOfRecord}
}

// edited decodes the bundle, lets change edit its JSON object, and encodes it again.
func edited(t *testing.T, data []byte, change func(map[string]any)) []byte {
	t.Helper()
	var document map[string]any
	if err := json.Unmarshal(data, &document); err != nil {
		t.Fatal(err)
	}
	change(document)
	out, err := json.Marshal(document)
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func refusalCode(t *testing.T, err error) (code, message string) {
	t.Helper()
	var refusal *profile.Refusal
	if !errors.As(err, &refusal) || len(refusal.Findings) != 1 {
		t.Fatalf("error %v; want one refusal finding", err)
	}
	return string(refusal.Findings[0].Code), refusal.Findings[0].Message
}

// One compile gives the same bytes wherever and whenever it runs: the digests of the payloads are an identity.
func TestBuildIsReproducible(t *testing.T) {
	first, _ := dispatchBundle(t)
	for range 5 {
		if again, _ := dispatchBundle(t); !bytes.Equal(first, again) {
			t.Fatal("two builds of one list differ")
		}
	}
}

// Each judgement of FR-045 has its own reason, and the valid bundle has none.
func TestVerifyJudgesEachFailureWithItsOwnCode(t *testing.T) {
	data, want := dispatchBundle(t)
	if err := Verify(Location{Path: "b", Scope: dispatchScope}, data, want); err != nil {
		t.Fatalf("the bundle just built is refused: %v", err)
	}
	cases := map[string]struct {
		change func(map[string]any)
		code   string
		reason string
	}{
		"a field the contract lacks": {
			change: func(b map[string]any) { b["extra"] = 1 },
			code:   "cel.bundle.malformed",
		},
		"a payload that isn't base64": {
			change: func(b map[string]any) { b["output"].(map[string]any)["payload"] = "not base64!" },
			code:   "cel.bundle.malformed",
		},
		"another list path": {
			change: func(b map[string]any) { b["rule_list"].(map[string]any)["file"] = "other.cel.toml" },
			code:   "cel.bundle.wrong_list",
		},
		"another kind": {
			change: func(b map[string]any) {
				rule := b["rule_list"].(map[string]any)
				rule["kind"], rule["output_type"] = "fidelity", "string"
			},
			code: "cel.bundle.wrong_list",
		},
		"another scope": {
			change: func(b map[string]any) { b["rule_list"].(map[string]any)["scope"] = "rule_list.fidelity" },
			code:   "cel.bundle.wrong_list",
		},
		"a payload of the right digest that isn't a CheckedExpr": {
			change: func(b map[string]any) {
				// "hi" in base64, and its SHA-256
				output := b["output"].(map[string]any)
				output["payload"] = "aGk="
				output["sha256"] = "8f434346648f6b96df89dda901c5176b10a6d83961dd3c1ac88b59b2dc327aa4"
			},
			code: "cel.bundle.malformed",
		},
		"an explanation payload that differs from its digest": {
			change: func(b map[string]any) {
				b["explanation"].(map[string]any)["sha256"] = strings.Repeat("0", 64)
			},
			code: "cel.bundle.payload_mismatch",
		},
		"an explanation deleted though the source has explanations": {
			change: func(b map[string]any) { delete(b, "explanation") },
			code:   "cel.bundle.stale", reason: "source_changed",
		},
		"a payload under another type URL prefix, with its own digest": {
			change: func(b map[string]any) { retype(t, b["output"].(map[string]any), "example.com/cel.expr.CheckedExpr") },
			code:   "cel.bundle.malformed",
		},
		"a checker of another cel-go": {
			change: func(b map[string]any) { b["checker"].(map[string]any)["cel_go"] = "v0.1.0" },
			code:   "cel.bundle.stale", reason: "checker_changed",
		},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			err := Verify(Location{Path: "b", Scope: dispatchScope}, edited(t, data, c.change), want)
			code, message := refusalCode(t, err)
			if code != c.code || !strings.Contains(message, c.reason) {
				t.Errorf("%s %q; want %s naming %q", code, message, c.code, c.reason)
			}
		})
	}
}

// retype puts another type URL in the Any a payload holds, and gives the payload the digest of its new bytes, so
// that only the type URL is wrong.
func retype(t *testing.T, expression map[string]any, url string) {
	t.Helper()
	raw, err := base64.StdEncoding.DecodeString(expression["payload"].(string))
	if err != nil {
		t.Fatal(err)
	}
	packed := &anypb.Any{}
	if err := proto.Unmarshal(raw, packed); err != nil {
		t.Fatal(err)
	}
	packed.TypeUrl = url
	raw, err = proto.MarshalOptions{Deterministic: true}.Marshal(packed)
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(raw)
	expression["payload"] = base64.StdEncoding.EncodeToString(raw)
	expression["sha256"] = hex.EncodeToString(sum[:])
}

// A bundle with several faults is judged by the first of FR-045's order: the contract, the list, the profile,
// checker and source, and last the payload digests. The expected codes are the wire codes, written out.
func TestVerifyGivesTheFirstFaultOfSeveral(t *testing.T) {
	data, want := dispatchBundle(t)
	badDigest := func(b map[string]any) { b["output"].(map[string]any)["sha256"] = strings.Repeat("0", 64) }
	staleSource := func(b map[string]any) { b["rule_list"].(map[string]any)["source_sha256"] = strings.Repeat("1", 64) }
	staleProfile := func(b map[string]any) { b["profile_sha256"] = strings.Repeat("2", 64) }
	staleChecker := func(b map[string]any) { b["checker"].(map[string]any)["cel_go"] = "v0.1.0" }
	otherList := func(b map[string]any) { b["rule_list"].(map[string]any)["file"] = "other.cel.toml" }
	unknownField := func(b map[string]any) { b["extra"] = 1 }
	noExplanation := func(b map[string]any) { delete(b, "explanation") }
	cases := []struct {
		name    string
		changes []func(map[string]any)
		code    string
		reason  string
	}{
		{"malformed over wrong list", []func(map[string]any){unknownField, otherList, staleSource, badDigest}, "cel.bundle.malformed", ""},
		{"wrong list over stale", []func(map[string]any){otherList, staleSource, staleProfile, badDigest}, "cel.bundle.wrong_list", ""},
		{"profile over checker and source", []func(map[string]any){staleProfile, staleChecker, staleSource, badDigest}, "cel.bundle.stale", "profile_changed"},
		{"checker over source", []func(map[string]any){staleChecker, staleSource, badDigest}, "cel.bundle.stale", "checker_changed"},
		{"source over payload", []func(map[string]any){staleSource, badDigest}, "cel.bundle.stale", "source_changed"},
		{"a missing explanation over a payload digest", []func(map[string]any){noExplanation, badDigest}, "cel.bundle.stale", "source_changed"},
		{"payload digest alone", []func(map[string]any){badDigest}, "cel.bundle.payload_mismatch", ""},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			change := func(b map[string]any) {
				for _, one := range c.changes {
					one(b)
				}
			}
			code, message := refusalCode(t, Verify(Location{Path: "b", Scope: dispatchScope}, edited(t, data, change), want))
			if code != c.code || !strings.Contains(message, c.reason) {
				t.Errorf("%s %q; want %s naming %q", code, message, c.code, c.reason)
			}
		})
	}
}

// Nesting past the bound is refused before the contract is read.
func TestVerifyRefusesANestedBundleWithTheLimitCode(t *testing.T) {
	_, want := dispatchBundle(t)
	deep := strings.Repeat(`{"a":`, MaxJSONDepth+1) + "1" + strings.Repeat("}", MaxJSONDepth+1)
	code, _ := refusalCode(t, Verify(Location{Path: "b", Scope: dispatchScope}, []byte(deep), want))
	if code != "cel.limit.exceeded" {
		t.Errorf("code %s, want cel.limit.exceeded", code)
	}
	atBound := strings.Repeat(`{"a":`, MaxJSONDepth) + "1" + strings.Repeat("}", MaxJSONDepth)
	if code, _ := refusalCode(t, Verify(Location{Path: "b", Scope: dispatchScope}, []byte(atBound), want)); code != "cel.bundle.malformed" {
		t.Errorf("a bundle at the bound: code %s, want cel.bundle.malformed", code)
	}
}

func TestReadFileRefusesAFilePastTheBoundWithTheLimitCode(t *testing.T) {
	path := filepath.Join(t.TempDir(), "big.celbundle.json")
	if err := os.WriteFile(path, bytes.Repeat([]byte(" "), MaxBundleBytes+1), 0o600); err != nil {
		t.Fatal(err)
	}
	_, err := ReadFile(Location{Path: path}, MaxBundleBytes, "MAX_ARTIFACT_BYTES", "the bundle")
	if code, _ := refusalCode(t, err); code != "cel.limit.exceeded" {
		t.Errorf("code %s, want cel.limit.exceeded", code)
	}
}

func TestBuildNamesTheChecker(t *testing.T) {
	data, _ := dispatchBundle(t)
	var found contracts.RulesBundle
	if err := json.Unmarshal(data, &found); err != nil {
		t.Fatal(err)
	}
	want := contracts.BundleChecker{Engine: "benchhand-celcheck", Version: "0.1.0", CelGo: "v0.33.4"}
	if found.Checker != want {
		t.Errorf("checker %+v, want %+v", found.Checker, want)
	}
	if found.Explanation == nil || found.Explanation.Sha256 == found.Output.Sha256 {
		t.Error("the explanation has no payload digest of its own")
	}
}

// publishFixture is a root with a project's rules folder: root/design/rules and root/.benchhand/rules.
func publishTarget(t *testing.T) (root, path string) {
	t.Helper()
	root = t.TempDir()
	return root, filepath.Join(root, ".benchhand", "rules", "a", "x.celbundle.json")
}

// assertTemporaryFile checks, between the write and the rename, that the whole bundle is in a temporary file of
// the destination folder and that the bundle itself doesn't exist yet.
func assertTemporaryFile(t *testing.T, folder *os.Root, temporary string) {
	t.Helper()
	if filepath.Base(folder.Name()) != "a" || !strings.HasSuffix(temporary, ".tmp") {
		t.Errorf("folder %s, temporary %s; want the temporary file in folder a", folder.Name(), temporary)
	}
	if written, err := folder.ReadFile(temporary); err != nil || string(written) != "new" {
		t.Errorf("the temporary file holds %q (%v), want the whole bundle", written, err)
	}
	if _, err := folder.Stat("x.celbundle.json"); err == nil {
		t.Error("the bundle exists before the rename")
	}
}

// The bundle is written to a temporary file in the destination folder, and only the rename makes it the bundle.
func TestPublishWritesATemporaryFileInTheDestinationFolderAndRenamesIt(t *testing.T) {
	root, path := publishTarget(t)
	saw := false
	beforeRename = func(folder *os.Root, temporary string) error {
		saw = true
		assertTemporaryFile(t, folder, temporary)
		return nil
	}
	t.Cleanup(func() { beforeRename = nil })
	if err := Publish(Location{Root: root, Path: path}, []byte("new")); err != nil || !saw {
		t.Fatalf("publish: %v, saw the temporary file: %v", err, saw)
	}
	entries, err := os.ReadDir(filepath.Dir(path))
	if err != nil || len(entries) != 1 || entries[0].Name() != "x.celbundle.json" {
		t.Errorf("the folder holds %v (%v); want only the bundle", entries, err)
	}
}

// killedPublish publishes "new" over the old bundle, if there is one, and is killed before the rename. It returns
// the bundle afterwards, and what the folder holds.
func killedPublish(t *testing.T, old string) (bundle string, entries []os.DirEntry, bundleErr error) {
	t.Helper()
	root, path := publishTarget(t)
	if old != "" {
		if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(old), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if err := Publish(Location{Root: root, Path: path}, []byte("new")); err == nil {
		t.Fatal("a killed publish succeeded")
	}
	got, err := os.ReadFile(path)
	entries, _ = os.ReadDir(filepath.Dir(path))
	return string(got), entries, err
}

// An error between the write and the rename, as a deferred cleanup sees it, leaves the old bundle whole, or none,
// and no temporary file. It doesn't kill a process: TestPublishKilledByASignalLeavesTheOldBundleOrNone does.
func TestPublishFailingBeforeTheRenameLeavesTheOldBundleOrNoneAndNoTemporaryFile(t *testing.T) {
	t.Cleanup(func() { beforeRename = nil })
	beforeRename = func(*os.Root, string) error { return errors.New("killed") }
	got, entries, err := killedPublish(t, "old")
	if got != "old" || err != nil || len(entries) != 1 {
		t.Errorf("with an old bundle: bundle %q (%v), folder %v; want the old bundle alone", got, err, entries)
	}
	got, entries, err = killedPublish(t, "")
	if !errors.Is(err, os.ErrNotExist) || len(entries) != 0 {
		t.Errorf("with none: bundle %q (%v), folder %v; want no bundle and no temporary file", got, err, entries)
	}
}

const (
	killHelperEnv = "BENCHHAND_PUBLISH_KILL_HELPER"
	killReadyEnv  = "BENCHHAND_PUBLISH_KILL_READY"
)

// TestPublishKillHelper is the child of TestPublishKilledByASignalLeavesTheOldBundleOrNone, not a test of its own: it
// publishes into the folder named by the environment, announces that the temporary file is written, and waits
// to be killed before the rename.
func TestPublishKillHelper(t *testing.T) {
	root, ready := os.Getenv(killHelperEnv), os.Getenv(killReadyEnv)
	if root == "" {
		t.Skip("runs only as the child of the kill test")
	}
	beforeRename = func(*os.Root, string) error {
		if err := os.WriteFile(ready, nil, 0o600); err != nil {
			return err
		}
		time.Sleep(time.Minute)
		return nil
	}
	_ = Publish(Location{Root: root, Path: filepath.Join(root, ".benchhand", "rules", "a", "x.celbundle.json")}, []byte("new"))
}

// killedByASignal runs a publish in a child process, SIGKILLs it once its temporary file is written and before
// the rename, and returns the bundle path.
func killedByASignal(t *testing.T, root string) string {
	t.Helper()
	ready := filepath.Join(t.TempDir(), "ready")
	child := exec.Command(os.Args[0], "-test.run=^TestPublishKillHelper$")
	child.Env = append(os.Environ(), killHelperEnv+"="+root, killReadyEnv+"="+ready)
	if err := child.Start(); err != nil {
		t.Fatal(err)
	}
	waited := make(chan error, 1)
	go func() { waited <- child.Wait() }()
	deadline := time.Now().Add(60 * time.Second)
	for {
		if _, err := os.Stat(ready); err == nil {
			break
		}
		select {
		case err := <-waited:
			t.Fatalf("the child ended before it was killed: %v", err)
		case <-time.After(10 * time.Millisecond):
		}
		if time.Now().After(deadline) {
			_ = child.Process.Kill()
			t.Fatal("the child never reached the rename")
		}
	}
	if err := child.Process.Signal(syscall.SIGKILL); err != nil {
		t.Fatal(err)
	}
	err := <-waited
	var exit *exec.ExitError
	if !errors.As(err, &exit) || exit.ExitCode() != -1 {
		t.Fatalf("the child wasn't killed by a signal: %v", err)
	}
	return filepath.Join(root, ".benchhand", "rules", "a", "x.celbundle.json")
}

// seedBundle puts an old bundle at path, or none when old is empty.
func seedBundle(t *testing.T, path, old string) {
	t.Helper()
	if old == "" {
		return
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(old), 0o600); err != nil {
		t.Fatal(err)
	}
}

// A process killed by SIGKILL after it wrote the temporary file and before the rename leaves at the bundle's
// path the old bundle whole, or nothing, and a publish after it succeeds.
func TestPublishKilledByASignalLeavesTheOldBundleOrNone(t *testing.T) {
	for name, old := range map[string]string{"an old bundle": "old", "no bundle": ""} {
		t.Run(name, func(t *testing.T) {
			root, path := publishTarget(t)
			seedBundle(t, path, old)
			if killed := killedByASignal(t, root); killed != path {
				t.Fatalf("the child published to %s, the test checks %s", killed, path)
			}
			got, err := os.ReadFile(path)
			if old != "" && (err != nil || string(got) != old) || old == "" && !errors.Is(err, os.ErrNotExist) {
				t.Errorf("bundle %q (%v); want the old bundle %q whole, or none when empty", got, err, old)
			}
			if err := Publish(Location{Root: root, Path: path}, []byte("again")); err != nil {
				t.Fatalf("publish after the kill: %v", err)
			}
			if got := readFile(t, path); string(got) != "again" {
				t.Errorf("bundle %q after the next publish", got)
			}
		})
	}
}

// The destination folder is synced after the rename, before success is reported, and a failed sync is reported.
func TestPublishSyncsTheFolderAfterTheRenameAndReportsAFailedSync(t *testing.T) {
	t.Cleanup(func() { syncFolder = func(folder *os.File) error { return folder.Sync() } })
	root, path := publishTarget(t)
	synced := 0
	syncFolder = func(folder *os.File) error {
		synced++
		if got, err := os.ReadFile(path); err != nil || string(got) != "new" {
			t.Errorf("at the sync the bundle holds %q (%v); want the renamed bundle", got, err)
		}
		if filepath.Base(filepath.Clean(folder.Name())) != "a" {
			t.Errorf("synced %s, want the destination folder a", folder.Name())
		}
		return nil
	}
	if err := Publish(Location{Root: root, Path: path}, []byte("new")); err != nil || synced != 1 {
		t.Fatalf("publish: %v, %d syncs; want success after one sync", err, synced)
	}
	syncFolder = func(*os.File) error { return errors.New("disk gone") }
	if err := Publish(Location{Root: root, Path: path}, []byte("newer")); err == nil {
		t.Error("a failed folder sync was reported as success")
	}
}

// The rename is relative to the folder that was opened, so a folder path swapped for a link to outside the root
// between the open and the rename can't take the bundle outside.
func TestPublishRenamesRelativeToTheOpenedFolder(t *testing.T) {
	t.Cleanup(func() { beforeRename = nil })
	root, path := publishTarget(t)
	outside := t.TempDir()
	beforeRename = func(*os.Root, string) error {
		folder := filepath.Dir(path)
		if err := os.Rename(folder, folder+".moved"); err != nil {
			return err
		}
		return os.Symlink(outside, folder)
	}
	if err := Publish(Location{Root: root, Path: path}, []byte("new")); err != nil {
		t.Fatal(err)
	}
	if entries, _ := os.ReadDir(outside); len(entries) != 0 {
		t.Fatalf("%d files written outside the root", len(entries))
	}
	if got, err := os.ReadFile(filepath.Join(filepath.Dir(path)+".moved", "x.celbundle.json")); err != nil || string(got) != "new" {
		t.Errorf("the opened folder holds %q (%v)", got, err)
	}
}

// With RootFD, the root is the folder the caller opened: a root moved after that open, and left behind as a link
// to a sibling tree that holds a bundle at the same path, takes nothing there, and the bundle goes into the folder
// the descriptor holds, at its new place.
func TestPublishIntoAnInheritedRootDescriptorFollowsTheFolderNotItsPath(t *testing.T) {
	parent := t.TempDir()
	root := filepath.Join(parent, "root")
	path := filepath.Join(root, "a", "x.celbundle.json")
	sibling := filepath.Join(parent, "sibling")
	seedBundle(t, path, "the root's older bundle")
	seedBundle(t, filepath.Join(sibling, "a", "x.celbundle.json"), "the sibling's own bundle")
	handle, err := os.Open(root)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = handle.Close() }()
	if err := os.Rename(root, root+".moved"); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(sibling, root); err != nil {
		t.Fatal(err)
	}
	if err := Publish(Location{Root: root, RootFD: int(handle.Fd()), Path: path}, []byte("new")); err != nil {
		t.Fatal(err)
	}
	if got := readFile(t, filepath.Join(sibling, "a", "x.celbundle.json")); string(got) != "the sibling's own bundle" {
		t.Errorf("the sibling's bundle holds %q", got)
	}
	if got := readFile(t, filepath.Join(root+".moved", "a", "x.celbundle.json")); string(got) != "new" {
		t.Errorf("the opened root's bundle holds %q", got)
	}
}

// The descriptor belongs to the caller: a publish through it leaves it open, and no later garbage collection closes
// it, so the number is never closed twice or closed after another open has reused it.
func TestPublishThroughAnInheritedRootDescriptorLeavesTheDescriptorOpen(t *testing.T) {
	root := t.TempDir()
	handle, err := os.Open(root)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = handle.Close() }()
	fd := int(handle.Fd())
	if err := Publish(Location{Root: root, RootFD: fd, Path: filepath.Join(root, "x.celbundle.json")}, []byte("new")); err != nil {
		t.Fatal(err)
	}
	for range 20 {
		runtime.GC()
		runtime.Gosched()
	}
	var stat syscall.Stat_t
	if err := syscall.Fstat(fd, &stat); err != nil {
		t.Fatalf("descriptor %d was closed after the publish: %v", fd, err)
	}
}

func TestPublishRefusesAPathOutsideTheRootAndALinkOutOfIt(t *testing.T) {
	root := t.TempDir()
	outside := t.TempDir()
	if err := os.Symlink(outside, filepath.Join(root, "link")); err != nil {
		t.Fatal(err)
	}
	for name, path := range map[string]string{
		"a path beside the root":         filepath.Join(outside, "x.celbundle.json"),
		"a .. segment":                   filepath.Join(root, "a", "..", "..", "x.celbundle.json"),
		"a link to a folder outside":     filepath.Join(root, "link", "x.celbundle.json"),
		"a link below the root's folder": filepath.Join(root, "link", "deeper", "x.celbundle.json"),
	} {
		t.Run(name, func(t *testing.T) {
			code, _ := refusalCode(t, Publish(Location{Root: root, Path: path}, []byte("new")))
			if code != "cel.path.outside_root" {
				t.Errorf("code %s, want cel.path.outside_root", code)
			}
			if entries, _ := os.ReadDir(outside); len(entries) != 0 {
				t.Errorf("%d files written outside the root", len(entries))
			}
		})
	}
}

// A bundle never replaces a source or another kind of file, or anything that isn't a regular file.
func TestPublishNeverReplacesTheSourceAnotherKindOfFileOrAFolder(t *testing.T) {
	root := t.TempDir()
	source := filepath.Join(root, "x.cel.toml")
	if err := os.WriteFile(source, []byte("source"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(filepath.Join(root, "y.celbundle.json"), 0o755); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{source, filepath.Join(root, "y.celbundle.json"), filepath.Join(root, "z.json")} {
		code, _ := refusalCode(t, Publish(Location{Root: root, Path: path}, []byte("new")))
		if code != "cel.path.outside_root" {
			t.Errorf("%s: code %s, want cel.path.outside_root", path, code)
		}
	}
	if got := readFile(t, source); string(got) != "source" {
		t.Errorf("the source holds %q", got)
	}
}

func TestPublishRefusesABundlePastTheBound(t *testing.T) {
	root := t.TempDir()
	code, _ := refusalCode(t, Publish(Location{Root: root, Path: filepath.Join(root, "x.celbundle.json")}, make([]byte, MaxBundleBytes+1)))
	if code != "cel.limit.exceeded" {
		t.Errorf("code %s, want cel.limit.exceeded", code)
	}
}
