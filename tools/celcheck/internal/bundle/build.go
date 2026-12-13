// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package bundle

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"

	"cel.dev/cel-go/cel"
	exprpb "cel.dev/expr"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/policy"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

// outputTypes is the type of a kind's outputs: its kind's slot type (FR-018).
var outputTypes = map[contracts.RuleListKind]contracts.OutputType{
	contracts.RuleListKindChecksByIteration: contracts.OutputTypeListString,
	contracts.RuleListKindRigor:             contracts.OutputTypeListString,
	contracts.RuleListKindDispatch:          contracts.OutputTypeString,
	contracts.RuleListKindFidelity:          contracts.OutputTypeString,
}

// List is the rule list a bundle is built for: its path relative to its origin's root as the caller gives it,
// its scope and kind, and the exact bytes that were compiled (FR-012, FR-046).
type List struct {
	File   string
	Scope  string
	Kind   contracts.RuleListKind
	Source []byte
}

// BundlePath is the path of a list's bundle beside it: the list's path with .celpolicy replaced by
// .celbundle.json (FR-013).
func BundlePath(list string) (string, error) {
	stem, ok := strings.CutSuffix(list, ListSuffix)
	if !ok || stem == "" {
		return "", fmt.Errorf("%s isn't a %s file, so its bundle's name can't be derived", list, ListSuffix)
	}
	return stem + BundleSuffix, nil
}

func digest(data []byte) contracts.Sha256 {
	sum := sha256.Sum256(data)
	return contracts.Sha256(hex.EncodeToString(sum[:]))
}

// deterministic writes the entries of a map in key order, which a checked expression's maps (positions, types,
// references) need to give one expression one digest.
var deterministic = proto.MarshalOptions{Deterministic: true}

// payload is a checked expression as a bundle holds it: the base64 bytes of a google.protobuf.Any holding a
// cel.expr.CheckedExpr, and the SHA-256 of those bytes (FR-012). The encoding is deterministic, so one
// expression gives one digest.
func payload(ast *cel.Ast) (*contracts.CompiledExpression, error) {
	checked, err := cel.AstToCheckedExpr(ast)
	if err != nil {
		return nil, err
	}
	// cel-go builds the v1alpha1 message, which has the wire format of cel.expr.CheckedExpr, the one the contract
	// names, so the bytes are read into that.
	wire, err := deterministic.Marshal(checked)
	if err != nil {
		return nil, err
	}
	current := &exprpb.CheckedExpr{}
	if err := proto.Unmarshal(wire, current); err != nil {
		return nil, err
	}
	packed := &anypb.Any{}
	if err := anypb.MarshalFrom(packed, current, deterministic); err != nil {
		return nil, err
	}
	raw, err := deterministic.Marshal(packed)
	if err != nil {
		return nil, err
	}
	return &contracts.CompiledExpression{Payload: raw, Sha256: digest(raw)}, nil
}

// Build is the bundle of a compiled list as the bytes to publish: JSON of Cel.Bundle.RulesBundle, checked
// against the published schema before it is returned, so the tool never writes a bundle its own contract
// refuses. profileDigest is the digest of the manifest the list was compiled against, and checker the tool.
func Build(compiled *policy.Compiled, profileDigest string, checker contracts.Checker, list List) ([]byte, error) {
	output, found := outputTypes[list.Kind]
	if !found || checker.CelGo == nil {
		return nil, errors.New("the bundle can't name the list's kind or the tool's cel-go version")
	}
	built := contracts.RulesBundle{
		ProfileSha256: contracts.Sha256(profileDigest),
		Checker:       contracts.BundleChecker{Engine: string(checker.Engine), Version: checker.Version, CelGo: *checker.CelGo},
		RuleList: contracts.CompiledRuleList{
			File: contracts.RuleListFile(list.File), SourceSha256: digest(list.Source),
			Scope: contracts.ScopeName(list.Scope), Kind: list.Kind, OutputType: output,
		},
	}
	var err error
	if built.Output, err = expression(compiled.Output); err != nil {
		return nil, err
	}
	if compiled.Explanation != nil {
		explanation, err := expression(compiled.Explanation)
		if err != nil {
			return nil, err
		}
		built.Explanation = &explanation
	}
	return encode(built)
}

func expression(ast *cel.Ast) (contracts.CompiledExpression, error) {
	built, err := payload(ast)
	if err != nil {
		return contracts.CompiledExpression{}, err
	}
	return *built, nil
}

func encode(built contracts.RulesBundle) ([]byte, error) {
	var out bytes.Buffer
	encoder := json.NewEncoder(&out)
	encoder.SetEscapeHTML(false)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(built); err != nil {
		return nil, err
	}
	pointer, ok, err := profile.ValidateSchema(profile.BundleSchema, out.Bytes())
	if err != nil {
		return nil, err
	}
	if !ok {
		return nil, fmt.Errorf("the bundle breaks its contract Cel.Bundle (at %q): check --file, the list's path relative to its origin's root", pointer)
	}
	return out.Bytes(), nil
}
