// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package lint

import (
	"fmt"
	"strings"

	"google.golang.org/protobuf/types/descriptorpb"
)

// fieldKind is what a scope's descriptor says of one field.
type fieldKind int

const (
	// kindOther is a field with no presence to test: repeated, map and message-typed fields.
	kindOther fieldKind = iota
	// kindOptional is a proto3 optional field or a wrapper-typed (nullable) field of the contract.
	kindOptional
	// kindRequired is a singular scalar that is neither: it reads its zero when absent.
	kindRequired
)

// wrapperPrefix starts the type name of the messages a nullable scalar of the contract is typed by (ADR-0020).
const (
	wrapperPrefix = ".google.protobuf."
	wrapperSuffix = "Value"
)

var wrapperNames = map[string]bool{
	"Bool": true, "Bytes": true, "Double": true, "Float": true, "Int32": true,
	"Int64": true, "String": true, "UInt32": true, "UInt64": true,
}

// Fields indexes the messages of a scope's descriptor set by full name.
type Fields struct {
	messages map[string]*descriptorpb.DescriptorProto
}

// NewFields indexes every message of the set, nested ones included.
func NewFields(set *descriptorpb.FileDescriptorSet) *Fields {
	index := &Fields{messages: map[string]*descriptorpb.DescriptorProto{}}
	for _, file := range set.GetFile() {
		prefix := file.GetPackage()
		for _, message := range file.GetMessageType() {
			index.add(prefix, message)
		}
	}
	return index
}

func (f *Fields) add(prefix string, message *descriptorpb.DescriptorProto) {
	name := message.GetName()
	if prefix != "" {
		name = prefix + "." + name
	}
	f.messages[name] = message
	for _, nested := range message.GetNestedType() {
		f.add(name, nested)
	}
}

// kind is the kind of field name of the message. A message or field the set doesn't hold is an error, so that
// the lint refuses what it can't classify.
func (f *Fields) kind(message, name string) (fieldKind, error) {
	holder, found := f.messages[message]
	if !found {
		return kindOther, fmt.Errorf("the scope's descriptor set holds no message %s", message)
	}
	for _, field := range holder.GetField() {
		if field.GetName() == name {
			return classify(field), nil
		}
	}
	return kindOther, fmt.Errorf("the message %s has no field %s in the scope's descriptor set", message, name)
}

func classify(field *descriptorpb.FieldDescriptorProto) fieldKind {
	if field.GetLabel() == descriptorpb.FieldDescriptorProto_LABEL_REPEATED {
		return kindOther
	}
	if isWrapper(field.GetTypeName()) || field.GetProto3Optional() {
		return kindOptional
	}
	switch field.GetType() {
	case descriptorpb.FieldDescriptorProto_TYPE_MESSAGE, descriptorpb.FieldDescriptorProto_TYPE_GROUP:
		return kindOther
	}
	return kindRequired
}

func isWrapper(typeName string) bool {
	name, found := strings.CutPrefix(typeName, wrapperPrefix)
	if !found {
		return false
	}
	name, found = strings.CutSuffix(name, wrapperSuffix)
	return found && wrapperNames[name]
}
