module github.com/benchhand/benchhand-next/tools/celcheck

go 1.27.5

// The tool's own requirements (spec 002, plan.md, Primary Dependencies), each licence checked when it was
// added: cel-go and its policy module, one version each (Apache-2.0), protobuf (BSD-3-Clause) and
// json-canonicalization, RFC 8785 by its author (Apache-2.0). Those still marked indirect lose the mark when
// the compile commands import them.
require (
	cel.dev/cel-go v0.33.4
	cel.dev/cel-go/policy v0.33.3 // indirect
	github.com/cyberphone/json-canonicalization v0.0.0-20261011152517-32a48195b9b2 // indirect
	google.golang.org/protobuf v1.36.12 // indirect
)

// cel-go's requirements: Apache-2.0 (cel.dev/expr, genproto), BSD-3-Clause (antlr, golang.org/x) and
// MIT with Apache-2.0 (yaml).
require (
	cel.dev/expr v0.25.1 // indirect
	github.com/antlr4-go/antlr/v4 v4.13.1 // indirect
	go.yaml.in/yaml/v3 v3.0.4 // indirect
	golang.org/x/exp v0.0.0-20240823005443-9b4947da3948 // indirect
	golang.org/x/text v0.22.0 // indirect
	google.golang.org/genproto/googleapis/api v0.0.0-20250311190419-81fb87f6b8bf // indirect
	google.golang.org/genproto/googleapis/rpc v0.0.0-20250311190419-81fb87f6b8bf // indirect
)
