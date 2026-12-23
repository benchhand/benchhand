// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package policy

import (
	"bytes"
	"errors"
	"fmt"
	"sort"
	"strings"

	toml "github.com/pelletier/go-toml/v2"
	"github.com/pelletier/go-toml/v2/unstable"
	"go.yaml.in/yaml/v3"
)

// A rule list is a TOML file, and cel-go's policy parser reads YAML only. So the tool turns the list's TOML
// document into the YAML node tree that the parser reads, and keeps the TOML place of each node (ADR-0020,
// amendment of 2026-12-22): the walker of the restricted profile reads the tree whose nodes carry the TOML line and
// column, and the policy compiler reads the YAML text of the same tree, whose lines `places` maps back to the
// list's own.

// tomlList is a rule list read from TOML.
type tomlList struct {
	// doc is the document of the list: a YAML node tree whose line and column of each node are the TOML ones.
	doc *yaml.Node
	// text is the YAML text of doc, which the policy parser reads, and places maps its lines back to the list's.
	text   []byte
	places places
}

// tomlRefusal is a list the TOML parser refuses: the 1-based line of the error, 0 when it names none.
type tomlRefusal struct{ line, column int }

func (tomlRefusal) Error() string { return "the list isn't valid TOML" }

// parseTOML reads source as a TOML rule list. A text that isn't TOML gives a *tomlRefusal, and any other error is
// the tool's own.
func parseTOML(source []byte) (*tomlList, error) {
	built := newBuilder(source)
	if err := validTOML(source); err != nil {
		var refusal *tomlRefusal
		if errors.As(err, &refusal) && refusal.line == 0 && built.read() == nil && built.repeated != nil {
			// the decoder names no place for a repeated key or table header, so the place is the second one's
			return nil, &tomlRefusal{line: built.repeated.Line, column: built.repeated.Column}
		}
		return nil, err
	}
	if err := built.read(); err != nil {
		return nil, err
	}
	text, err := yamlText(built.root)
	if err != nil {
		return nil, err
	}
	var parsed yaml.Node
	if err := yaml.Unmarshal(text, &parsed); err != nil {
		return nil, fmt.Errorf("the YAML of the list isn't readable: %w", err)
	}
	mapped := places{}
	mapped.add(built.root, parsed.Content[0], built.shapes, bytes.Split(text, []byte("\n")))
	doc := &yaml.Node{Kind: yaml.DocumentNode, Line: 1, Column: 1, Content: []*yaml.Node{built.root}}
	return &tomlList{doc: doc, text: text, places: mapped}, nil
}

// validTOML refuses text that isn't one TOML document, at the line the TOML decoder names. The decoder's own message
// can quote the list, so it is never relayed (FR-049).
func validTOML(source []byte) error {
	var ignored map[string]any
	err := toml.Unmarshal(source, &ignored)
	if err == nil {
		return nil
	}
	var decode *toml.DecodeError
	if errors.As(err, &decode) {
		line, column := decode.Position()
		return &tomlRefusal{line: line, column: column}
	}
	return &tomlRefusal{}
}

// yamlText is the YAML text of the tree: a string with a line break as a literal block, any other as the encoder
// writes it, plain when that reads as the same string and quoted when it doesn't, so no text of the list reads as
// another type, and an expression sits where the YAML lists the prototype wrote had it.
func yamlText(root *yaml.Node) ([]byte, error) {
	copied := cloneForYAML(root, false)
	var out bytes.Buffer
	encoder := yaml.NewEncoder(&out)
	encoder.SetIndent(2)
	if err := encoder.Encode(copied); err != nil {
		return nil, err
	}
	if err := encoder.Close(); err != nil {
		return nil, err
	}
	return out.Bytes(), nil
}

// cloneForYAML copies the tree with the styles of the YAML text. A key stays plain.
func cloneForYAML(node *yaml.Node, key bool) *yaml.Node {
	copied := &yaml.Node{Kind: node.Kind, Tag: node.Tag, Value: node.Value}
	if node.Kind == yaml.ScalarNode && node.Tag == "!!str" && !key && strings.Contains(node.Value, "\n") {
		copied.Style = yaml.LiteralStyle
	}
	for i, child := range node.Content {
		copied.Content = append(copied.Content, cloneForYAML(child, node.Kind == yaml.MappingNode && i%2 == 0))
	}
	return copied
}

// scalarShape is how a TOML string was written: the length of its delimiter, and for a multi-line string whether
// the line break after the opening delimiter was dropped.
type scalarShape struct {
	delimiter    int
	multiline    bool
	firstDropped bool
}

// builder turns TOML expressions into the node tree.
type builder struct {
	source []byte
	starts []int
	root   *yaml.Node
	shapes map[*yaml.Node]scalarShape
	// repeated is the place of the first key, or table header, of the list that names a key or table it already
	// defined, if there is one.
	repeated *yaml.Node
	// defined holds each table a header or a dotted key defined, which no later header may define again; a table a
	// longer header only implied isn't in it.
	defined map[*yaml.Node]bool
}

func newBuilder(source []byte) *builder {
	starts := []int{0}
	for i, b := range source {
		if b == '\n' {
			starts = append(starts, i+1)
		}
	}
	return &builder{
		source:  source,
		starts:  starts,
		root:    &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map", Line: 1, Column: 1},
		shapes:  map[*yaml.Node]scalarShape{},
		defined: map[*yaml.Node]bool{},
	}
}

// position is the 1-based line and column of a byte offset.
func (b *builder) position(offset uint32) (int, int) {
	line := sort.Search(len(b.starts), func(i int) bool { return b.starts[i] > int(offset) })
	return line, int(offset) - b.starts[line-1] + 1
}

func (b *builder) read() error {
	var parser unstable.Parser
	parser.Reset(b.source)
	current := b.root
	for parser.NextExpression() {
		expression := parser.Expression()
		switch expression.Kind {
		case unstable.Table:
			current = b.table(b.root, expression, false)
		case unstable.ArrayTable:
			current = b.table(b.root, expression, true)
		case unstable.KeyValue:
			b.assign(current, expression.Key(), expression.Value())
		case unstable.Comment, unstable.Invalid, unstable.Key, unstable.Array, unstable.InlineTable, unstable.String,
			unstable.Bool, unstable.Float, unstable.Integer, unstable.LocalDate, unstable.LocalTime,
			unstable.LocalDateTime, unstable.DateTime:
		}
	}
	return parser.Error()
}

func (b *builder) keyNode(key *unstable.Node) *yaml.Node {
	line, column := b.position(key.Raw.Offset)
	return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: string(key.Data), Line: line, Column: column}
}

// table finds or makes the table a header names, and returns it: for an array of tables, a new element of its array.
func (b *builder) table(root *yaml.Node, header *unstable.Node, array bool) *yaml.Node {
	keys := b.keys(header.Key())
	start := b.headerStart(keys[0], array)
	current := root
	for i, key := range keys {
		last := i == len(keys)-1
		at := key
		if last {
			at = start
			b.redefines(lookup(current, key.Value), start, array)
		}
		current = b.step(current, key, at, last && array)
	}
	b.defined[current] = true
	return current
}

// redefines records the header at start as the first repeated place when the value its last key names already
// exists and the header can't define it: a table one defined before, or a value that isn't a table, for a table
// header; anything but an array of tables, for an array-of-tables header.
func (b *builder) redefines(existing, start *yaml.Node, array bool) {
	if existing == nil || b.repeated != nil {
		return
	}
	if array && existing.Kind == yaml.SequenceNode {
		return
	}
	if !array && existing.Kind == yaml.MappingNode && !b.defined[existing] {
		return
	}
	b.repeated = start
}

func (b *builder) keys(iterator unstable.Iterator) []*yaml.Node {
	var keys []*yaml.Node
	for iterator.Next() {
		keys = append(keys, b.keyNode(iterator.Node()))
	}
	return keys
}

// step descends from a table by one key: into the table or the last element of the array of tables it names. A key
// the table lacks is made, as a table, or as an array of tables with a new first element when newElement is set.
func (b *builder) step(parent, key, start *yaml.Node, newElement bool) *yaml.Node {
	value := lookup(parent, key.Value)
	switch {
	case newElement && value == nil:
		sequence := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq", Line: key.Line, Column: key.Column}
		parent.Content = append(parent.Content, key, sequence)
		return b.appendElement(sequence, start)
	case newElement:
		return b.appendElement(value, start)
	case value == nil:
		table := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map", Line: start.Line, Column: start.Column}
		parent.Content = append(parent.Content, key, table)
		return table
	case value.Kind == yaml.SequenceNode && len(value.Content) > 0:
		return value.Content[len(value.Content)-1]
	}
	return value
}

// headerStart is the place of a table header's opening bracket, as a node named only by its first key. A header
// begins its line, after any indentation, and its first key is on the same line, after any spaces inside the
// brackets, as in [ rule ].
func (b *builder) headerStart(first *yaml.Node, array bool) *yaml.Node {
	brackets := []byte("[")
	if array {
		brackets = []byte("[[")
	}
	line := b.source[b.starts[first.Line-1]:]
	indent := len(line) - len(bytes.TrimLeft(line, " \t"))
	column := first.Column
	if indent+1 < first.Column && bytes.HasPrefix(line[indent:], brackets) {
		column = indent + 1
	}
	return &yaml.Node{Line: first.Line, Column: column}
}

func (b *builder) appendElement(sequence, start *yaml.Node) *yaml.Node {
	element := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map", Line: start.Line, Column: start.Column}
	sequence.Content = append(sequence.Content, element)
	return element
}

func lookup(table *yaml.Node, name string) *yaml.Node {
	for i := 0; i+1 < len(table.Content); i += 2 {
		if table.Content[i].Value == name {
			return table.Content[i+1]
		}
	}
	return nil
}

// assign sets the dotted key of a key-value pair in table to the value.
func (b *builder) assign(table *yaml.Node, key unstable.Iterator, value *unstable.Node) {
	keys := b.keys(key)
	for _, part := range keys[:len(keys)-1] {
		table = b.step(table, part, part, false)
		b.defined[table] = true
	}
	last := keys[len(keys)-1]
	if lookup(table, last.Value) != nil && b.repeated == nil {
		b.repeated = last
	}
	table.Content = append(table.Content, last, b.value(value))
}

func (b *builder) value(node *unstable.Node) *yaml.Node {
	line, column := b.position(node.Raw.Offset)
	switch node.Kind {
	case unstable.String:
		return b.text(node, line, column)
	case unstable.Array:
		sequence := &yaml.Node{Kind: yaml.SequenceNode, Tag: "!!seq", Line: line, Column: column}
		for children := node.Children(); children.Next(); {
			sequence.Content = append(sequence.Content, b.value(children.Node()))
		}
		return sequence
	case unstable.InlineTable:
		table := &yaml.Node{Kind: yaml.MappingNode, Tag: "!!map", Line: line, Column: column}
		for children := node.Children(); children.Next(); {
			pair := children.Node()
			b.assign(table, pair.Key(), pair.Value())
		}
		return table
	case unstable.Bool:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!bool", Value: string(node.Data), Line: line, Column: column}
	case unstable.Integer:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!int", Value: string(node.Data), Line: line, Column: column}
	case unstable.Float:
		return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!float", Value: string(node.Data), Line: line, Column: column}
	case unstable.Comment, unstable.Invalid, unstable.Key, unstable.Table, unstable.ArrayTable, unstable.KeyValue,
		unstable.LocalDate, unstable.LocalTime, unstable.LocalDateTime, unstable.DateTime:
	}
	return &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!timestamp", Value: string(node.Data), Line: line, Column: column}
}

// text is a TOML string as a YAML string, with the shape it was written in.
func (b *builder) text(node *unstable.Node, line, column int) *yaml.Node {
	// A carriage return before a line break of a multi-line string isn't part of the text the policy compiler reads.
	value := strings.ReplaceAll(string(node.Data), "\r\n", "\n")
	scalar := &yaml.Node{Kind: yaml.ScalarNode, Tag: "!!str", Value: value, Line: line, Column: column}
	raw := b.source[node.Raw.Offset:]
	shape := scalarShape{delimiter: 1}
	if bytes.HasPrefix(raw, []byte(`"""`)) || bytes.HasPrefix(raw, []byte("'''")) {
		shape = scalarShape{delimiter: 3, multiline: true, firstDropped: bytes.HasPrefix(raw[3:], []byte("\n")) || bytes.HasPrefix(raw[3:], []byte("\r\n"))}
	}
	b.shapes[scalar] = shape
	return scalar
}

// choices is the place of the first key of each choice of the match block, in order. A list the walker accepts
// has a match sequence of mappings, each with at least an output.
func (l *tomlList) choices() []location {
	var found []location
	for _, rule := range mappingValues(l.doc.Content[0], "rule") {
		for _, match := range mappingValues(rule, "match") {
			for _, choice := range match.Content {
				if len(choice.Content) > 0 {
					found = append(found, location{choice.Content[0].Line, choice.Content[0].Column})
				}
			}
		}
	}
	return found
}

func mappingValues(node *yaml.Node, name string) []*yaml.Node {
	if node.Kind != yaml.MappingNode {
		return nil
	}
	if value := lookup(node, name); value != nil {
		return []*yaml.Node{value}
	}
	return nil
}
