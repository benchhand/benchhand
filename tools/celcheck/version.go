// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"errors"
	"runtime/debug"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

// toolVersion is the version of this tool, the version of its checker in a profile manifest's checkers of record
// and in a bundle (research R3). A change to the tool's behaviour bumps it, and the scope file's pin
// (contracts/cel/scopes.yaml) with it; a test holds the two equal.
const toolVersion = "0.1.0"

const celGoModule = "cel.dev/cel-go"

// checker is the checker this binary is, as Cel.Profile.Checker writes it. Its cel_go is the cel-go version the
// binary was built with, read from the build, so it can't differ from go.mod.
func checker() (contracts.Checker, error) {
	info, ok := debug.ReadBuildInfo()
	if !ok {
		return contracts.Checker{}, errors.New("the binary carries no build information")
	}
	for _, dependency := range info.Deps {
		if dependency.Path == celGoModule {
			celGo := contracts.Version(dependency.Version)
			return contracts.Checker{
				Engine:  contracts.CheckerEngineBenchhandCelcheck,
				Version: toolVersion,
				CelGo:   &celGo,
			}, nil
		}
	}
	return contracts.Checker{}, errors.New("the binary carries no " + celGoModule + " version")
}
