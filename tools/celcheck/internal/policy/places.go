// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package policy

import (
	"bytes"

	"go.yaml.in/yaml/v3"
)

// place is where a node of the YAML text came from: the TOML line of the node, and the first column of its text in
// each, so that a column in the text maps to the list's own.
type place struct {
	line       int
	yamlColumn int
	tomlColumn int
}

// places maps a line of the YAML text, which the policy compiler reads, to the list's TOML. A line holds the
// place of the last scalar written on it, so a value, not its key, is what an expression's finding names.
type places map[int]place

// add records each scalar of yamlNode against the scalar of tomlNode that it came from. lines are the lines of the
// YAML text, whose indent a block scalar's lines are measured from.
func (p places) add(tomlNode, yamlNode *yaml.Node, shapes map[*yaml.Node]scalarShape, lines [][]byte) {
	if tomlNode.Kind != yamlNode.Kind || len(tomlNode.Content) != len(yamlNode.Content) {
		return
	}
	if tomlNode.Kind == yaml.ScalarNode {
		p.scalar(tomlNode, yamlNode, shapes[tomlNode], lines)
		return
	}
	for i := range tomlNode.Content {
		p.add(tomlNode.Content[i], yamlNode.Content[i], shapes, lines)
	}
}

func (p places) scalar(tomlNode, yamlNode *yaml.Node, shape scalarShape, lines [][]byte) {
	yamlColumn := yamlNode.Column
	if yamlNode.Style&(yaml.DoubleQuotedStyle|yaml.SingleQuotedStyle) != 0 {
		yamlColumn++
	}
	p[yamlNode.Line] = place{line: tomlNode.Line, yamlColumn: yamlColumn, tomlColumn: tomlNode.Column + shape.delimiter}
	if yamlNode.Style&yaml.LiteralStyle == 0 || !shape.multiline {
		return
	}
	// A block scalar's text lines follow its header, and a multi-line TOML string's follow its opening line.
	first := tomlNode.Line
	if shape.firstDropped {
		first++
	}
	for offset := 0; yamlNode.Line+1+offset <= len(lines); offset++ {
		row := yamlNode.Line + 1 + offset
		indent := len(lines[row-1]) - len(bytes.TrimLeft(lines[row-1], " "))
		p[row] = place{line: first + offset, yamlColumn: indent + 1, tomlColumn: 1}
		if offset+1 >= bytes.Count([]byte(tomlNode.Value), []byte("\n"))+1 {
			break
		}
	}
}

// at is the TOML line and column of a position in the YAML text. A position on a line that holds no scalar is
// placed at the nearest line above that does.
func (p places) at(line, column int) (int, int) {
	for row := line; row >= 1; row-- {
		if found, ok := p[row]; ok {
			if row != line {
				return found.line, found.tomlColumn
			}
			return found.line, max(column-found.yamlColumn+found.tomlColumn, 1)
		}
	}
	return 1, 1
}
