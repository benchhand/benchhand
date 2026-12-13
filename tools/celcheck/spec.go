// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strings"

	"cel.dev/cel-go/cel"
	"cel.dev/cel-go/common/types"
	"google.golang.org/protobuf/encoding/protojson"
)

// specTest is one test of a cel-spec simple test file in protobuf JSON (spec 002, FR-037). Only the expression
// and its disableCheck flag matter here: the caller holds the expected values and compares.
type specTest struct {
	Name         string `json:"name"`
	Expr         string `json:"expr"`
	DisableCheck bool   `json:"disableCheck"`
}

type specFile struct {
	Name     string `json:"name"`
	Sections []struct {
		Name  string     `json:"name"`
		Tests []specTest `json:"tests"`
	} `json:"sections"`
}

// specRow is the outcome of one test: value (with its cel.expr.Value in protobuf JSON), parse_error,
// check_error or eval_error.
type specRow struct {
	File    string          `json:"file"`
	Section string          `json:"section"`
	Name    string          `json:"name"`
	Outcome string          `json:"outcome"`
	Value   json.RawMessage `json:"value,omitempty"`
	Message string          `json:"message,omitempty"`
}

func firstLine(text string) string { return strings.SplitN(text, "\n", 2)[0] }

// runSpecSuite parses, checks (unless the test sets disableCheck) and evaluates every test of the suite file in
// the scope's environment, and writes one JSON line per test to stdout. A finished run exits 0 whatever the
// outcomes: the comparison against the committed baseline is the caller's. An unreadable suite is exit 2.
func runSpecSuite(built *cel.Env, path string, stdout, stderr io.Writer) int {
	raw, err := os.ReadFile(path)
	if err != nil {
		return infrastructure(stderr, err)
	}
	var suite []specFile
	if err := json.Unmarshal(raw, &suite); err != nil {
		return infrastructure(stderr, fmt.Errorf("%s isn't a cel-spec suite: %w", path, err))
	}
	encoder := json.NewEncoder(stdout)
	for _, file := range suite {
		for _, section := range file.Sections {
			for _, test := range section.Tests {
				row := runSpecTest(built, test)
				row.File, row.Section, row.Name = file.Name, section.Name, test.Name
				if err := encoder.Encode(row); err != nil {
					return infrastructure(stderr, err)
				}
			}
		}
	}
	return 0
}

func runSpecTest(built *cel.Env, test specTest) specRow {
	parsed, issues := built.Parse(test.Expr)
	if issues.Err() != nil {
		return specRow{Outcome: "parse_error", Message: firstLine(issues.Err().Error())}
	}
	if !test.DisableCheck {
		parsed, issues = built.Check(parsed)
		if issues.Err() != nil {
			return specRow{Outcome: "check_error", Message: firstLine(issues.Err().Error())}
		}
	}
	program, err := built.Program(parsed)
	if err != nil {
		return specRow{Outcome: "eval_error", Message: firstLine(err.Error())}
	}
	return specValue(program)
}

func specValue(program cel.Program) specRow {
	out, _, err := program.Eval(cel.NoVars())
	if err != nil {
		return specRow{Outcome: "eval_error", Message: firstLine(err.Error())}
	}
	if types.IsError(out) {
		return specRow{Outcome: "eval_error", Message: firstLine(out.(error).Error())}
	}
	value, err := cel.ValueAsProto(out)
	if err != nil {
		unsupported, _ := json.Marshal(map[string]string{"unsupported": out.Type().TypeName()})
		return specRow{Outcome: "value", Value: unsupported}
	}
	encoded, err := protojson.Marshal(value)
	if err != nil {
		return specRow{Outcome: "eval_error", Message: firstLine(err.Error())}
	}
	return specRow{Outcome: "value", Value: encoded}
}
