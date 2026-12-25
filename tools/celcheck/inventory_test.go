// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"os"
	"path/filepath"
	"reflect"
	"strconv"
	"testing"

	"cel.dev/cel-go/cel"
	"cel.dev/cel-go/common/env"
	"cel.dev/cel-go/ext"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
)

// The extension versions of research R5, in cel-go's numbering: what the first profile enables.
var r5Extensions = []contracts.Extension{
	{Name: contracts.ExtensionNameMath, Version: 2},
	{Name: contracts.ExtensionNameOptional, Version: 1},
	{Name: contracts.ExtensionNameLists, Version: 2},
	{Name: contracts.ExtensionNameSets, Version: 0},
}

// For each extension, an expression per function that research R5 names for its version, and one per function
// that the version adds in cel-go. Each is true when the function runs as specified.
var r5Functions = map[contracts.ExtensionName][]string{
	contracts.ExtensionNameMath: {
		"math.greatest(1, 3, 2) == 3",
		"math.sqrt(16.0) == 4.0",
		"math.isNaN(double('NaN'))",
	},
	contracts.ExtensionNameOptional: {
		"optional.of(1).value() == 1",
		"{'a': 1}.?a.orValue(0) == 1",
		"{'a': 1}.?b.orValue(0) == 0",
		"optional.of(1).optFlatMap(x, optional.of(x + 1)).value() == 2",
	},
	contracts.ExtensionNameLists: {
		"[3, 1, 2].sort() == [1, 2, 3]",
		"[1, 2, 3, 4].slice(1, 3) == [2, 3]",
		"[[1], [2, 3]].flatten() == [1, 2, 3]",
		"lists.range(3) == [0, 1, 2]",
		"[1, 1, 2].distinct() == [1, 2]",
	},
	contracts.ExtensionNameSets: {
		"sets.contains([1, 2, 3], [2])",
		"sets.intersects([1, 2], [2, 3])",
		"sets.equivalent([1, 2], [2, 1, 1])",
	},
}

// newEnv builds an environment the way the tool builds a profile's: from an env config that lists the
// extensions, through cel-go's extension factory.
func newEnv(extensions ...contracts.Extension) (*cel.Env, error) {
	config := &env.Config{Name: "r5"}
	for _, e := range extensions {
		config.Extensions = append(config.Extensions,
			&env.Extension{Name: string(e.Name), Version: strconv.FormatInt(e.Version, 10)})
	}
	return cel.NewEnv(cel.FromConfig(config, ext.ExtensionOptionFactory))
}

func evaluate(e *cel.Env, expression string) (any, error) {
	ast, issues := e.Compile(expression)
	if issues.Err() != nil {
		return nil, issues.Err()
	}
	program, err := e.Program(ast)
	if err != nil {
		return nil, err
	}
	out, _, err := program.Eval(cel.NoVars())
	if err != nil {
		return nil, err
	}
	return out.Value(), nil
}

func TestPinnedCelGoImplementsTheExtensionVersionsOfResearchR5(t *testing.T) {
	for _, extension := range r5Extensions {
		e, err := newEnv(extension)
		if err != nil {
			t.Fatalf("%s version %d: %v", extension.Name, extension.Version, err)
		}
		for _, expression := range r5Functions[extension.Name] {
			got, err := evaluate(e, expression)
			if err != nil || got != true {
				t.Errorf("%s version %d: %s = %v, %v; want true", extension.Name, extension.Version, expression, got, err)
			}
		}
	}
}

// Every shipped profile manifest enables exactly the R5 versions, the ones the tests above prove.
func TestEveryShippedProfileEnablesTheR5ExtensionVersions(t *testing.T) {
	manifests, err := filepath.Glob(filepath.Join(celPackageData, "*.profile.json"))
	if err != nil || len(manifests) == 0 {
		t.Fatalf("no profile manifest under %s: %v", celPackageData, err)
	}
	for _, path := range manifests {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		var profile contracts.EnvironmentProfile
		if err := decodeStrict(data, &profile); err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		if !reflect.DeepEqual(profile.Extensions, r5Extensions) {
			t.Errorf("%s: extensions %v, research R5 pins %v", filepath.Base(path), profile.Extensions, r5Extensions)
		}
	}
}
