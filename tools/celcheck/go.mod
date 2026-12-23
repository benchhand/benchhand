module github.com/benchhand/benchhand/tools/celcheck

go 1.27.5

// The tool's own requirements (spec 002, plan.md, Primary Dependencies), each licence checked when it was
// added: cel-go and its policy module, one version each (Apache-2.0), protobuf (BSD-3-Clause),
// json-canonicalization, RFC 8785 by its author (Apache-2.0), santhosh-tekuri/jsonschema, which checks a
// profile against its published schema (Apache-2.0), yaml, which builds the node tree that the policy compiler
// reads (MIT with Apache-2.0), and go-toml, which reads a rule list's TOML with the place of each node (MIT, added
// in M2.14).
//
// cel-go's requirements: Apache-2.0 (cel.dev/expr, genproto) and BSD-3-Clause (antlr, golang.org/x).
require (
	cel.dev/cel-go v0.33.4
	cel.dev/cel-go/policy v0.33.3
	cel.dev/expr v0.25.1
	github.com/cyberphone/json-canonicalization v0.0.0-20261011152517-32a48195b9b2
	github.com/pelletier/go-toml/v2 v2.2.3
	github.com/santhosh-tekuri/jsonschema/v6 v6.0.3
	go.yaml.in/yaml/v3 v3.0.6
	google.golang.org/protobuf v1.36.12
)

require (
	github.com/antlr4-go/antlr/v4 v4.13.1 // indirect
	golang.org/x/exp v0.0.0-20240823005443-9b4947da3948 // indirect
	golang.org/x/text v0.22.0 // indirect
	google.golang.org/genproto/googleapis/api v0.0.0-20250311190419-81fb87f6b8bf // indirect
	google.golang.org/genproto/googleapis/rpc v0.0.0-20250311190419-81fb87f6b8bf // indirect
)
