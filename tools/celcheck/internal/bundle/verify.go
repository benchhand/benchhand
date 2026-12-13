// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package bundle

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"

	exprpb "cel.dev/expr"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/policy"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

// Codes of the judgements, as the host reports them (FR-024, FR-045).
const (
	CodeMissing         = "cel.bundle.missing"
	CodeMalformed       = "cel.bundle.malformed"
	CodeWrongList       = "cel.bundle.wrong_list"
	CodeStale           = "cel.bundle.stale"
	CodePayloadMismatch = "cel.bundle.payload_mismatch"
)

// checkedExprTypeURL is the one type URL the host accepts for a payload (host.py, CHECKED_EXPR_TYPE_URL); the
// protobuf library matches only the message name after the last slash, so the URL is compared whole.
const checkedExprTypeURL = "type.googleapis.com/cel.expr.CheckedExpr"

// Expected is what the host holds against a bundle: the list it is loading (its path relative to its origin's
// root, scope, kind and exact bytes) and the profile it loaded (its digest and checkers of record).
type Expected struct {
	List          List
	ProfileDigest string
	Checkers      []contracts.Checker
}

// Missing is the refusal for a list with no bundle.
func Missing(l Location) *profile.Refusal {
	return l.refuse(CodeMissing, "the list has no bundle at this path; compile the list with benchhand rules compile")
}

// Verify judges the bundle's bytes in the order of FR-045 and returns nil for a valid bundle, or a
// *profile.Refusal with one finding for the first judgement it fails: malformed, wrong_list, stale (profile_changed,
// checker_changed or source_changed) or payload_mismatch. A bundle past its depth bound gives cel.limit.exceeded.
// No payload is read as a CheckedExpr before every other judgement has passed.
func Verify(l Location, data []byte, want Expected) error {
	if len(data) > MaxBundleBytes {
		return l.tooLarge("MAX_ARTIFACT_BYTES", MaxBundleBytes, "the bundle")
	}
	found, err := decode(l, data)
	if err != nil {
		return err
	}
	if message := wrongList(found.RuleList, want.List); message != "" {
		return l.refuse(CodeWrongList, message)
	}
	if reason := stale(found, want); reason != "" {
		return l.refuse(CodeStale, "the bundle is stale, reason "+reason+"; compile the list again with benchhand rules compile")
	}
	reason, err := explanationStale(found, want)
	if err != nil {
		return err
	}
	if reason != "" {
		return l.refuse(CodeStale, "the bundle is stale, reason "+reason+"; compile the list again with benchhand rules compile")
	}
	return judgePayloads(l, expressions(found))
}

// explanationStale judges that the bundle holds an explanation exactly when its source's choices have explanations
// (FR-019): a bundle without one, or with one the source doesn't call for, doesn't belong to the source, so it is
// stale with the reason source_changed. A source the tool can't read as a rule list is judged the same way.
func explanationStale(found *contracts.RulesBundle, want Expected) (string, error) {
	explained, err := policy.HasExplanations(want.List.File, want.List.Source)
	var refusal *profile.Refusal
	switch {
	case errors.As(err, &refusal):
		return "source_changed", nil
	case err != nil:
		return "", err
	case explained != (found.Explanation != nil):
		return "source_changed", nil
	}
	return "", nil
}

// judgePayloads checks every payload's digest before it reads any payload as a CheckedExpr (FR-045).
func judgePayloads(l Location, all []named) error {
	for _, item := range all {
		if digest(item.Payload) != item.Sha256 {
			return l.refuse(CodePayloadMismatch, fmt.Sprintf("the %s payload's SHA-256 differs from its bytes", item.name))
		}
	}
	for _, item := range all {
		if !isCheckedExpr(item.Payload) {
			return l.refuse(CodeMalformed, fmt.Sprintf("the %s payload isn't a CheckedExpr", item.name))
		}
	}
	return nil
}

// decode reads the bundle's JSON: within the depth bound, against the published contract, into the generated type.
func decode(l Location, data []byte) (*contracts.RulesBundle, error) {
	depth, err := jsonDepth(data)
	if err != nil {
		return nil, l.refuse(CodeMalformed, "the bundle isn't JSON")
	}
	if depth > MaxJSONDepth {
		return nil, l.refuse(codeLimit, fmt.Sprintf("the bundle is nested deeper than %d levels, the fixed bound MAX_JSON_DEPTH (FR-048)", MaxJSONDepth))
	}
	pointer, ok, err := profile.ValidateSchema(profile.BundleSchema, data)
	if err != nil {
		return nil, err
	}
	if !ok {
		return nil, l.refuse(CodeMalformed, fmt.Sprintf("the bundle breaks its contract Cel.Bundle (at %q)", pointer))
	}
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	found := &contracts.RulesBundle{}
	if err := decoder.Decode(found); err != nil {
		return nil, l.refuse(CodeMalformed, "the bundle breaks its contract Cel.Bundle")
	}
	return found, nil
}

// jsonDepth is the deepest nesting of the one JSON document in data, the top-level container being level 1.
func jsonDepth(data []byte) (int, error) {
	decoder := json.NewDecoder(bytes.NewReader(data))
	depth, deepest := 0, 0
	for {
		token, err := decoder.Token()
		if errors.Is(err, io.EOF) {
			return deepest, nil
		}
		if err != nil {
			return 0, err
		}
		if delim, isDelim := token.(json.Delim); isDelim {
			if delim == '{' || delim == '[' {
				depth++
				deepest = max(deepest, depth)
			} else {
				depth--
			}
		}
	}
}

func wrongList(found contracts.CompiledRuleList, want List) string {
	switch {
	case string(found.File) != want.File:
		return "the bundle is of another list: its list path differs"
	case string(found.Scope) != want.Scope:
		return "the bundle is of another list: its scope differs"
	case found.Kind != want.Kind:
		return "the bundle is of another list: its kind differs"
	case found.OutputType != outputTypes[want.Kind]:
		return "the bundle is of another list: its output type differs"
	}
	return ""
}

// stale names the first of the three stale judgements the bundle fails, or "" (FR-045, step 4).
func stale(found *contracts.RulesBundle, want Expected) string {
	switch {
	case string(found.ProfileSha256) != want.ProfileDigest:
		return "profile_changed"
	case !isCheckerOfRecord(found.Checker, want.Checkers):
		return "checker_changed"
	case found.RuleList.SourceSha256 != digest(want.List.Source):
		return "source_changed"
	}
	return ""
}

func isCheckerOfRecord(found contracts.BundleChecker, record []contracts.Checker) bool {
	for _, item := range record {
		if string(item.Engine) == found.Engine && item.Version == found.Version && item.CelGo != nil && *item.CelGo == found.CelGo {
			return true
		}
	}
	return false
}

type named struct {
	name string
	contracts.CompiledExpression
}

// expressions are the bundle's payloads in the order they are judged: the output's first.
func expressions(found *contracts.RulesBundle) []named {
	all := []named{{"output", found.Output}}
	if found.Explanation != nil {
		all = append(all, named{"explanation", *found.Explanation})
	}
	return all
}

func isCheckedExpr(payload []byte) bool {
	packed := &anypb.Any{}
	if err := proto.Unmarshal(payload, packed); err != nil || packed.GetTypeUrl() != checkedExprTypeURL {
		return false
	}
	return packed.UnmarshalTo(&exprpb.CheckedExpr{}) == nil
}
