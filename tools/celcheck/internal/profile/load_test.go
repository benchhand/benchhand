// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package profile

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const gateManifest = "../../../../packages/benchhand-contracts/src/benchhand_contracts/cel/flow.gate.profile.json"

// writeScope copies the gate scope's descriptor set and writes manifest as flow.gate.profile.json beside it.
func writeScope(t *testing.T, manifest string) string {
	t.Helper()
	set := mustReadFile(t, strings.TrimSuffix(gateManifest, ".profile.json")+".binpb")
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "flow.gate.binpb"), set, 0o600); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "flow.gate.profile.json")
	if err := os.WriteFile(path, []byte(manifest), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func refusalCodes(t *testing.T, err error) []string {
	t.Helper()
	var refusal *Refusal
	if !errors.As(err, &refusal) {
		t.Fatalf("err = %v, want a *Refusal", err)
	}
	var codes []string
	for _, finding := range refusal.Findings {
		codes = append(codes, string(finding.Code))
	}
	return codes
}

func TestLoadAcceptsEveryShippedManifest(t *testing.T) {
	manifests, err := filepath.Glob(filepath.Join(filepath.Dir(gateManifest), "*.profile.json"))
	if err != nil || len(manifests) == 0 {
		t.Fatalf("no manifest: %v", err)
	}
	for _, path := range manifests {
		verified, err := Load(path)
		if err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		if _, err := NewEnv(verified); err != nil {
			t.Errorf("%s: %v", path, err)
		}
	}
}

func TestLoadRefusals(t *testing.T) {
	shipped := string(mustReadFile(t, gateManifest))
	cases := map[string]struct{ manifest, code string }{
		"not JSON":                   {"{", "cel.profile.invalid"},
		"a float":                    {strings.Replace(shipped, `"manifest_version": 1`, `"manifest_version": 1.5`, 1), "cel.profile.not_canonical"},
		"a field of no contract":     {strings.Replace(shipped, `"container": ""`, `"container": "", "extra": 1`, 1), "cel.profile.invalid"},
		"another scope's name":       {strings.Replace(shipped, `"name": "flow.gate"`, `"name": "flow.edge"`, 1), "cel.profile.invalid"},
		"a descriptor set elsewhere": {strings.Replace(shipped, `"file": "flow.gate.binpb"`, `"file": "../flow.gate.binpb"`, 1), "cel.profile.invalid"},
		"nesting past the bound":     {strings.Repeat(`{"a":`, MaxJSONDepth+1) + "1" + strings.Repeat("}", MaxJSONDepth+1), "cel.limit.exceeded"},
		"an oversized manifest":      {shipped + strings.Repeat(" ", MaxArtifactBytes), "cel.limit.exceeded"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			_, err := Load(writeScope(t, c.manifest))
			if codes := refusalCodes(t, err); len(codes) != 1 || codes[0] != c.code {
				t.Fatalf("codes %v, want [%s]", codes, c.code)
			}
		})
	}
}

// A variable of a type that is neither a primitive nor in the descriptor set is refused when the environment is
// built, never typed as something the checker would accept.
func TestNewEnvRefusesAVariableOfAnUnknownType(t *testing.T) {
	shipped := string(mustReadFile(t, gateManifest))
	manifest := strings.Replace(shipped, "benchhand.contracts.flow.activation.GateFacts", "benchhand.contracts.flow.activation.NoSuchFacts", 1)
	verified, err := Load(writeScope(t, manifest))
	if err != nil {
		t.Fatal(err)
	}
	_, err = NewEnv(verified)
	if codes := refusalCodes(t, err); len(codes) != 1 || codes[0] != "cel.profile.unknown_type" {
		t.Fatalf("codes %v, want [cel.profile.unknown_type]", codes)
	}
}

func TestLoadRefusesAFileThatIsNotAManifestName(t *testing.T) {
	if _, err := Load(filepath.Join(t.TempDir(), "flow.gate.json")); err == nil {
		t.Fatal("no error")
	}
}
