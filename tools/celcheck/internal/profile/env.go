// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package profile

import (
	"fmt"
	"slices"
	"strconv"

	"cel.dev/cel-go/cel"
	"cel.dev/cel-go/common/env"
	"cel.dev/cel-go/ext"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/descriptorpb"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

var primitives = map[contracts.PrimitiveType]*cel.Type{
	contracts.PrimitiveTypeBool:      cel.BoolType,
	contracts.PrimitiveTypeInt:       cel.IntType,
	contracts.PrimitiveTypeUint:      cel.UintType,
	contracts.PrimitiveTypeDouble:    cel.DoubleType,
	contracts.PrimitiveTypeString:    cel.StringType,
	contracts.PrimitiveTypeBytes:     cel.BytesType,
	contracts.PrimitiveTypeDuration:  cel.DurationType,
	contracts.PrimitiveTypeTimestamp: cel.TimestampType,
	contracts.PrimitiveTypeNullType:  cel.NullType,
	contracts.PrimitiveTypeDyn:       cel.DynType,
}

// NewEnv builds the CEL environment of a verified profile: the scope's descriptor set, its variables, its
// container, the manifest's extensions at their versions through cel-go's extension factory, and the checker
// options set explicitly. It appends no extension of its own (FR-015). cel-go's checker does the homogeneous
// aggregate literals option's false by default, and Load has refused a manifest that asks for true.
func NewEnv(v *Verified) (*cel.Env, error) {
	r := reporter{path: v.Path, scope: string(v.Manifest.Name)}
	set := &descriptorpb.FileDescriptorSet{}
	if err := proto.Unmarshal(v.DescriptorSet, set); err != nil {
		return nil, r.refuse("cel.profile.invalid", "/descriptor_set", "the descriptor set isn't a FileDescriptorSet")
	}
	options := []cel.EnvOption{
		cel.TypeDescs(set),
		cel.Container(string(v.Manifest.Container)),
		cel.CrossTypeNumericComparisons(v.Manifest.Options.CrossTypeNumericComparisons),
		cel.FromConfig(extensionConfig(v.Manifest), ext.ExtensionOptionFactory),
	}
	for _, variable := range v.Manifest.Variables {
		options = append(options, cel.Variable(string(variable.Name), variableType(variable.Type)))
	}
	built, err := cel.NewEnv(options...)
	if err != nil {
		return nil, r.refuse("cel.profile.invalid", "", "the checker can't build the environment the manifest names")
	}
	if err := r.knownTypes(built, v.Manifest.Variables); err != nil {
		return nil, err
	}
	return built, nil
}

func extensionConfig(manifest contracts.EnvironmentProfile) *env.Config {
	config := &env.Config{Name: string(manifest.Name)}
	for _, extension := range manifest.Extensions {
		config.Extensions = append(config.Extensions,
			&env.Extension{Name: string(extension.Name), Version: strconv.FormatInt(extension.Version, 10)})
	}
	return config
}

func variableType(name string) *cel.Type {
	if primitive, found := primitives[contracts.PrimitiveType(name)]; found {
		return primitive
	}
	return cel.ObjectType(name)
}

// knownTypes refuses a variable whose type is neither a CEL primitive nor a message of the descriptor set.
func (r reporter) knownTypes(built *cel.Env, variables []contracts.VariableDeclaration) error {
	var findings []contracts.Finding
	for i, variable := range variables {
		if _, primitive := primitives[contracts.PrimitiveType(variable.Type)]; primitive {
			continue
		}
		if _, found := built.CELTypeProvider().FindStructType(variable.Type); !found {
			message := fmt.Sprintf("variable %s has a type that is neither a CEL primitive nor a message of the scope's descriptor set",
				shown(string(variable.Name), "a variable"))
			findings = append(findings, r.finding("cel.profile.unknown_type", fmt.Sprintf("/variables/%d/type", i), message))
		}
	}
	if len(findings) > 0 {
		return &Refusal{Findings: slices.Clone(findings)}
	}
	return nil
}
