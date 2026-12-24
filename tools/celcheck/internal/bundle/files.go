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
	"runtime"
	"strings"
	"syscall"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand/tools/celcheck/internal/profile"
)

const (
	// MaxSourceBytes is the largest rule-list source the tool reads: the fixed 4 MiB text-read cap (FR-048).
	MaxSourceBytes = 4_194_304
	// MaxBundleBytes is the largest bundle the tool reads or writes: a fixed 4 MiB (FR-048).
	MaxBundleBytes = 4_194_304
	// MaxJSONDepth is the deepest JSON nesting the tool reads in a bundle (FR-048).
	MaxJSONDepth = 64

	// ListSuffix and BundleSuffix are the file-name endings of a rule list and of its bundle.
	ListSuffix   = ".cel.toml"
	BundleSuffix = ".celbundle.json"

	codeOutside = "cel.path.outside_root"
	codeLimit   = "cel.limit.exceeded"
)

// Location names one file for a refusal and for the confined open: Path as the caller gave it, the Root it must
// stay inside (the folder of Path when empty), and the Scope the finding is about. RootFD, when it isn't 0, is a
// descriptor of Root's folder that the caller opened and checked and the process inherited: the root is then that
// folder, and Root's path only places Path in it, so a root moved and left behind as a link to another tree
// meanwhile can't take the file there. 0, standard input, is never a folder's.
type Location struct {
	Root   string
	RootFD int
	Path   string
	Scope  string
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
	handle, err := l.rootHandle(root)
	if err != nil {
		return nil, "", err
	}
	return handle, rel, nil
}

// rootHandle opens the root folder: the inherited descriptor's folder when RootFD names one, else root by its path.
// The descriptor is opened through the process's own descriptor table, which names the open folder, wherever it is
// now, and never its old path; the folder opened must be the descriptor's, or the open is refused.
func (l Location) rootHandle(root string) (*os.Root, error) {
	if l.RootFD == 0 {
		return os.OpenRoot(root)
	}
	// The caller owns the descriptor and closes it itself. An os.File made from it would close it again when the
	// garbage collector reaches that file, by then maybe closing a number another open has reused. So the file is
	// made from a duplicate, which is this function's own and which it closes.
	duplicate, err := syscall.Dup(l.RootFD)
	if err != nil {
		return nil, fmt.Errorf("the root descriptor %d isn't open: %w", l.RootFD, err)
	}
	inherited := os.NewFile(uintptr(duplicate), root)
	defer func() { _ = inherited.Close() }()
	held, err := inherited.Stat()
	if err != nil {
		return nil, err
	}
	handle, err := os.OpenRoot(descriptorPath(l.RootFD))
	if err != nil {
		return nil, err
	}
	opened, err := handle.Stat(".")
	if err != nil || !os.SameFile(held, opened) {
		_ = handle.Close()
		return nil, errors.Join(err, fmt.Errorf("the root descriptor %d didn't open its own folder", l.RootFD))
	}
	return handle, nil
}

// descriptorPath is the path of descriptor fd in the process's own descriptor table: /proc/self/fd on Linux, whose
// entry opens the very file the descriptor holds, and /dev/fd elsewhere.
func descriptorPath(fd int) string {
	if runtime.GOOS == "linux" {
		return fmt.Sprintf("/proc/self/fd/%d", fd)
	}
	return fmt.Sprintf("/dev/fd/%d", fd)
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
