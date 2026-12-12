// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

const contractsPackage = "../../packages/benchhand-contracts/src/benchhand_contracts"

// celPackageData holds each rule scope's generated manifest and descriptor set.
var celPackageData = filepath.Join(contractsPackage, "cel")

const schemaBase = "https://benchhand.github.io/benchhand/contracts/"

// The Go type of each schema id whose valid examples the tests decode.
var exampleTypes = map[string]func() any{
	schemaBase + "cel/scope.schema.json":                         func() any { return &contracts.RuleScopeFile{} },
	schemaBase + "cel/profile.schema.json":                       func() any { return &contracts.EnvironmentProfile{} },
	schemaBase + "cel/bundle.schema.json":                        func() any { return &contracts.RulesBundle{} },
	schemaBase + "cel/bundle.schema.json#/$defs/RuleListCompile": func() any { return &contracts.RuleListCompile{} },
	schemaBase + "common/finding.schema.json":                    func() any { return &contracts.Finding{} },
}

type exampleFile struct {
	Cases []struct {
		SchemaID string            `json:"schema_id"`
		Valid    []json.RawMessage `json:"valid"`
	} `json:"cases"`
}

// decodeStrict decodes one JSON document into v, refusing a field v has no place for and any trailing data.
func decodeStrict(data []byte, v any) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(v); err != nil {
		return err
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return errors.New("data after the document")
	}
	return nil
}

// roundTrip decodes data strictly into v and fails unless v encodes back to the same JSON value.
func roundTrip(t *testing.T, name string, data []byte, v any) {
	t.Helper()
	if err := decodeStrict(data, v); err != nil {
		t.Errorf("%s: %v", name, err)
		return
	}
	encoded, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("%s: %v", name, err)
	}
	var want, got any
	if err := json.Unmarshal(data, &want); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(encoded, &got); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("%s: encodes as %s, want %s", name, encoded, data)
	}
}

// Every valid example of the four contracts decodes into its generated Go type, with no field left over, and
// encodes back to the same JSON.
func TestGeneratedTypesHoldEveryValidExampleOfTheirContract(t *testing.T) {
	files := []string{"cel/scope", "cel/profile", "cel/bundle", "common/finding"}
	decoded := map[string]int{}
	for _, stem := range files {
		data, err := os.ReadFile(filepath.Join(contractsPackage, "examples", stem+".examples.json"))
		if err != nil {
			t.Fatal(err)
		}
		var examples exampleFile
		if err := json.Unmarshal(data, &examples); err != nil {
			t.Fatal(err)
		}
		for _, c := range examples.Cases {
			newValue, found := exampleTypes[c.SchemaID]
			if !found {
				t.Errorf("%s: no Go type for the examples of %s", stem, c.SchemaID)
				continue
			}
			for _, instance := range c.Valid {
				roundTrip(t, c.SchemaID, instance, newValue())
				decoded[c.SchemaID]++
			}
		}
	}
	for id := range exampleTypes {
		if decoded[id] == 0 {
			t.Errorf("no valid example of %s decoded", id)
		}
	}
}

// Every shipped profile manifest decodes into contracts.EnvironmentProfile and encodes back to the same JSON.
func TestGeneratedProfileTypeHoldsEveryShippedManifest(t *testing.T) {
	manifests, err := filepath.Glob(filepath.Join(celPackageData, "*.profile.json"))
	if err != nil || len(manifests) == 0 {
		t.Fatalf("no profile manifest under %s: %v", celPackageData, err)
	}
	for _, path := range manifests {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		roundTrip(t, filepath.Base(path), data, &contracts.EnvironmentProfile{})
	}
}

// A field the generated type has no place for is refused, not dropped.
func TestStrictDecodingRefusesAFieldTheTypeLacks(t *testing.T) {
	err := decodeStrict([]byte(`{"name": "math", "version": 2, "level": 1}`), &contracts.Extension{})
	if err == nil || err.Error() != `json: unknown field "level"` {
		t.Fatalf("err = %v, want json: unknown field \"level\"", err)
	}
}
