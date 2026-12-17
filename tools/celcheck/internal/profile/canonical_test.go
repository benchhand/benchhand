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

const jcsVector = "../../../../tests/fixtures/cel/jcs-vector"

// The tool's side of the committed vector (FR-010, SC-006): the manifest's canonical bytes equal the vector's,
// with no trailing newline, and so does their digest. The host reads the same files.
func TestCanonicalReproducesTheJCSVectorBytesAndDigest(t *testing.T) {
	manifest := mustReadFile(t, filepath.Join(jcsVector, "manifest.json"))
	wantBytes := mustReadFile(t, filepath.Join(jcsVector, "canonical.json"))
	wantDigest := strings.TrimSpace(string(mustReadFile(t, filepath.Join(jcsVector, "sha256.txt"))))

	canonical, digest, err := Canonical(manifest)
	if err != nil {
		t.Fatal(err)
	}
	if string(canonical) != string(wantBytes) {
		t.Errorf("canonical bytes\n%s\nwant\n%s", canonical, wantBytes)
	}
	if digest != wantDigest || digest != "f98f3e584ce6af42e276d0c8c922132e620a8b8f3a5154bc11185bdc12dd4ee1" {
		t.Errorf("digest %s, want %s", digest, wantDigest)
	}
}

func mustReadFile(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// A manifest outside the subset every adapter writes alike is refused, with the pointer of its first value.
func TestCanonicalRefusesAManifestOutsideTheSubset(t *testing.T) {
	cases := map[string]struct{ document, pointer, reason string }{
		"a float":                     {`{"a": [1, 2.5]}`, "/a/1", "a number that isn't an integer"},
		"an exponent":                 {`{"a": 1e3}`, "/a", "a number that isn't an integer"},
		"an integer beyond 2^53 - 1":  {`{"a": 9007199254740992}`, "/a", "an integer larger in magnitude than 2^53 - 1"},
		"a negative beyond -(2^53-1)": {`{"a": -9007199254740992}`, "/a", "an integer larger in magnitude than 2^53 - 1"},
		"a non-ASCII string":          {`{"a": "é"}`, "/a", "a string that isn't ASCII"},
		"a non-ASCII key":             {`{"é": 1}`, "/é", "an object key that isn't ASCII"},
		"an escaped pointer":          {`{"a/b": {"~": 1.5}}`, "/a~1b/~0", "a number that isn't an integer"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			_, _, err := Canonical([]byte(c.document))
			var found *outside
			if !errors.As(err, &found) || found.pointer != c.pointer || found.reason != c.reason {
				t.Fatalf("err = %v, want outside{%s, %s}", err, c.pointer, c.reason)
			}
		})
	}
}

// Both integer bounds are inside the subset.
func TestCanonicalAcceptsBothIntegerBounds(t *testing.T) {
	canonical, _, err := Canonical([]byte(`{"b": -9007199254740991, "a": 9007199254740991}`))
	if err != nil || string(canonical) != `{"a":9007199254740991,"b":-9007199254740991}` {
		t.Fatalf("canonical %s, err %v", canonical, err)
	}
}

func TestCanonicalRefusesBrokenDuplicatedAndTooDeepDocuments(t *testing.T) {
	cases := map[string]struct {
		document string
		want     error
	}{
		"not JSON":      {`{"a": `, errNotJSON},
		"a repeat":      {`{"a": 1, "a": 2}`, errRepeatedKey},
		"trailing data": {`{"a": 1} {"b": 2}`, errTrailingData},
		"too deep":      {strings.Repeat(`{"a":`, MaxJSONDepth+1) + `1` + strings.Repeat(`}`, MaxJSONDepth+1), errTooDeep},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			if _, _, err := Canonical([]byte(c.document)); !errors.Is(err, c.want) {
				t.Fatalf("err = %v, want %v", err, c.want)
			}
		})
	}
	atBound := strings.Repeat(`{"a":`, MaxJSONDepth) + `1` + strings.Repeat(`}`, MaxJSONDepth)
	if _, _, err := Canonical([]byte(atBound)); err != nil {
		t.Errorf("nesting at the bound: %v", err)
	}
}
