// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package profile

import (
	"bytes"
	"errors"
	"io/fs"
	"regexp"
	"strings"

	"github.com/santhosh-tekuri/jsonschema/v6"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
)

const (
	// schemaBase is the $id prefix of every published schema, which the generator writes into the embedded
	// package from the contracts it compiled (contracts.SchemaBase), so it is never spelled here.
	schemaBase = contracts.SchemaBase
	// profileSchema is the published schema of a manifest.
	profileSchema = schemaBase + "cel/profile.schema.json"
)

var unicodeEscape = regexp.MustCompile(`\\u([0-9A-Fa-f]{4})`)

// ecmaRegexp compiles a schema's pattern, written for ECMAScript, with Go's regexp: the one difference the
// published schemas use is the \uXXXX escape, which Go writes \x{XXXX}.
func ecmaRegexp(pattern string) (jsonschema.Regexp, error) {
	return regexp.Compile(unicodeEscape.ReplaceAllString(pattern, `\x{$1}`))
}

// validateSchema checks the JSON document data against the published schema at ref, which the generator embeds
// in the tool (contracts.Schemas). It returns the JSON Pointer of the first instance the schema refuses, and
// whether data passed. A document that isn't JSON fails at the root.
func validateSchema(ref string, data []byte) (pointer string, ok bool, err error) {
	compiler := jsonschema.NewCompiler()
	compiler.UseRegexpEngine(ecmaRegexp)
	err = fs.WalkDir(contracts.Schemas, "schemas", func(path string, entry fs.DirEntry, walkErr error) error {
		if walkErr != nil || entry.IsDir() {
			return walkErr
		}
		document, err := contracts.Schemas.ReadFile(path)
		if err != nil {
			return err
		}
		parsed, err := jsonschema.UnmarshalJSON(bytes.NewReader(document))
		if err != nil {
			return err
		}
		return compiler.AddResource(schemaBase+strings.TrimPrefix(path, "schemas/"), parsed)
	})
	if err != nil {
		return "", false, err
	}
	schema, err := compiler.Compile(ref)
	if err != nil {
		return "", false, err
	}
	instance, err := jsonschema.UnmarshalJSON(bytes.NewReader(data))
	if err != nil {
		return "", false, nil
	}
	err = schema.Validate(instance)
	var refused *jsonschema.ValidationError
	if errors.As(err, &refused) {
		return firstPointer(refused), false, nil
	}
	return "", err == nil, err
}

// firstPointer is the pointer of the first leaf cause of a validation error.
func firstPointer(refused *jsonschema.ValidationError) string {
	for len(refused.Causes) > 0 {
		refused = refused.Causes[0]
	}
	return pointer(refused.InstanceLocation)
}

// BundleSchema is the published schema of a rules bundle.
const BundleSchema = schemaBase + "cel/bundle.schema.json"

// ValidateSchema checks the JSON document data against the published schema at ref (see validateSchema). It
// returns the JSON Pointer of the first instance the schema refuses, and whether data passed.
func ValidateSchema(ref string, data []byte) (pointer string, ok bool, err error) {
	return validateSchema(ref, data)
}
