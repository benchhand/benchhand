// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Package bundle writes a compiled rule list into its own rules bundle and judges a bundle as the host does
// (spec 002, FR-012, FR-020, FR-024, FR-045, FR-046, FR-048). A file is read and written only through a
// folder handle confined to the caller's root, so a path that resolves outside it, by a link or a .. segment, is
// refused with cel.path.outside_root.
package bundle

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

const (
	// MaxSourceBytes is the largest rule-list source the tool reads: the fixed 4 MiB text-read cap (FR-048).
	MaxSourceBytes = 4_194_304
	// MaxBundleBytes is the largest bundle the tool reads or writes: a fixed 4 MiB (FR-048).
	MaxBundleBytes = 4_194_304
	// MaxJSONDepth is the deepest JSON nesting the tool reads in a bundle (FR-048).
	MaxJSONDepth = 64

	// ListSuffix and BundleSuffix are the file-name endings of a rule list and of its bundle.
	ListSuffix   = ".celpolicy"
	BundleSuffix = ".celbundle.json"

	codeOutside = "cel.path.outside_root"
	codeLimit   = "cel.limit.exceeded"
)

// Location names one file for a refusal and for the confined open: Path as the caller gave it, the Root it must
// stay inside (the folder of Path when empty), and the Scope the finding is about.
type Location struct {
	Root  string
	Path  string
	Scope string
}

func (l Location) refuse(code, message string) *profile.Refusal {
	path, scope := l.Path, l.Scope
	return &profile.Refusal{Findings: []contracts.Finding{{
		Code:     contracts.FindingCode(code),
		Severity: contracts.FindingSeverityError,
		HostPath: &path,
		Message:  message,
		Subject:  &scope,
	}}}
}

func (l Location) outside(why string) *profile.Refusal {
	return l.refuse(codeOutside, fmt.Sprintf("the path %s %s", l.Path, why))
}

func (l Location) tooLarge(bound string, limit int64, what string) *profile.Refusal {
	return l.refuse(codeLimit, fmt.Sprintf("%s is larger than %d bytes, the fixed bound %s (FR-048)", what, limit, bound))
}

// confined turns the error of an operation on a confined folder into a refusal when it names an escape.
func (l Location) confined(err error) error {
	if err != nil && strings.Contains(err.Error(), "path escapes from parent") {
		return l.outside("resolves outside its root")
	}
	return err
}

// openRoot opens the root and returns it with the path relative to it.
func (l Location) openRoot() (*os.Root, string, error) {
	path, err := filepath.Abs(l.Path)
	if err != nil {
		return nil, "", err
	}
	root := l.Root
	if root == "" {
		root = filepath.Dir(path)
	}
	if root, err = filepath.Abs(root); err != nil {
		return nil, "", err
	}
	rel, err := filepath.Rel(root, path)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
		return nil, "", l.outside("is outside its root")
	}
	handle, err := os.OpenRoot(root)
	if err != nil {
		return nil, "", err
	}
	return handle, rel, nil
}

// ReadFile reads the regular file at the location, up to limit bytes. A file past the limit is refused with
// cel.limit.exceeded naming bound, and one that isn't regular or resolves outside the root with
// cel.path.outside_root. A file that doesn't exist gives an error for which errors.Is(err, fs.ErrNotExist) holds.
func ReadFile(l Location, limit int64, bound, what string) ([]byte, error) {
	root, rel, err := l.openRoot()
	if err != nil {
		return nil, err
	}
	defer func() { _ = root.Close() }()
	file, err := root.Open(rel)
	if err != nil {
		return nil, l.confined(err)
	}
	defer func() { _ = file.Close() }()
	info, err := file.Stat()
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, l.outside("isn't a regular file")
	}
	data, err := io.ReadAll(io.LimitReader(file, limit+1))
	if err != nil {
		return nil, err
	}
	if int64(len(data)) > limit {
		return nil, l.tooLarge(bound, limit, what)
	}
	return data, nil
}

// ReadStdin reads a source given on standard input, up to the bound of a source.
func ReadStdin(stdin io.Reader, l Location) ([]byte, error) {
	data, err := io.ReadAll(io.LimitReader(stdin, MaxSourceBytes+1))
	if err != nil {
		return nil, err
	}
	if len(data) > MaxSourceBytes {
		return nil, l.tooLarge("MAX_SOURCE_BYTES", MaxSourceBytes, "the source")
	}
	return data, nil
}

// IsMissing reports whether err says the file isn't there.
func IsMissing(err error) bool {
	return errors.Is(err, os.ErrNotExist)
}
