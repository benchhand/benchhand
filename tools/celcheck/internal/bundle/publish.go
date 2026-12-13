// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package bundle

import (
	"crypto/rand"
	"encoding/hex"
	"os"
	"path/filepath"
	"strings"
)

// beforeRename is a test's seam between the write of the temporary file and its rename: it gets the opened
// destination folder and the temporary file's name, and an error it returns stops the publish as a crash would.
var beforeRename func(folder *os.Root, temporary string) error

// syncFolder makes the folder's entries durable; a test swaps it to see when it runs.
var syncFolder = func(folder *os.File) error { return folder.Sync() }

// RefuseSource refuses a bundle path that is the list's own file, before anything is published: a bundle never
// replaces its source (FR-046). A list on standard input has no file to replace.
func RefuseSource(l Location, list string) error {
	if list == "-" {
		return nil
	}
	target, err := filepath.Abs(l.Path)
	if err != nil {
		return err
	}
	source, err := filepath.Abs(list)
	if err != nil {
		return err
	}
	same := target == source
	if !same {
		targetInfo, targetErr := os.Stat(target)
		sourceInfo, sourceErr := os.Stat(source)
		same = targetErr == nil && sourceErr == nil && os.SameFile(targetInfo, sourceInfo)
	}
	if same {
		return l.outside("is the list's own file, which a bundle never replaces")
	}
	return nil
}

// Publish writes data as the bundle at the location, whole: the destination folder is opened confined to the
// root (and made when it is missing), a temporary file is written and synced in it, and renamed to the bundle's
// name relative to that opened folder, so a reader sees the old bundle or the new one and never a partial one,
// and the rename can't land outside the root whatever happens to the folder's path meanwhile. It never replaces
// a file that isn't a regular file, and only a file named *.celbundle.json (FR-046).
func Publish(l Location, data []byte) (err error) {
	if len(data) > MaxBundleBytes {
		return l.tooLarge("MAX_ARTIFACT_BYTES", MaxBundleBytes, "the bundle")
	}
	if !strings.HasSuffix(filepath.Base(l.Path), BundleSuffix) {
		return l.outside("isn't a bundle file name: a bundle's name ends in " + BundleSuffix)
	}
	root, rel, err := l.openRoot()
	if err != nil {
		return err
	}
	defer func() { _ = root.Close() }()
	folder, name, err := l.destination(root, rel)
	if err != nil {
		return err
	}
	defer func() { _ = folder.Close() }()
	if info, err := folder.Lstat(name); err == nil && !info.Mode().IsRegular() {
		return l.outside("is a file that isn't a regular file, which a bundle never replaces")
	}
	return l.replace(folder, name, data)
}

// destination opens the destination folder of rel inside root, making it when it is missing.
func (l Location) destination(root *os.Root, rel string) (*os.Root, string, error) {
	dir, name := filepath.Split(rel)
	if dir == "" {
		dir = "."
	}
	if err := root.MkdirAll(dir, 0o755); err != nil {
		return nil, "", l.confined(err)
	}
	folder, err := root.OpenRoot(dir)
	if err != nil {
		return nil, "", l.confined(err)
	}
	return folder, name, nil
}

// replace writes data to a temporary file of the folder and renames it to name, and removes the temporary file
// when anything fails.
func (l Location) replace(folder *os.Root, name string, data []byte) (err error) {
	suffix := make([]byte, 6)
	if _, err := rand.Read(suffix); err != nil {
		return err
	}
	temporary := "." + name + "." + hex.EncodeToString(suffix) + ".tmp"
	file, err := folder.OpenFile(temporary, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		return l.confined(err)
	}
	defer func() {
		if err != nil {
			_ = folder.Remove(temporary)
		}
	}()
	_, err = file.Write(data)
	if err == nil {
		err = file.Sync()
	}
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	if err == nil && beforeRename != nil {
		err = beforeRename(folder, temporary)
	}
	if err != nil {
		return err
	}
	if err := folder.Rename(temporary, name); err != nil {
		return l.confined(err)
	}
	return l.syncFolder(folder)
}

// syncFolder syncs the destination folder after the rename, so the new entry survives a crash (ADR-0026 section 2).
// The bundle is in place already, but without the sync its durability is unknown, so the publish isn't reported
// as done.
func (l Location) syncFolder(folder *os.Root) error {
	handle, err := folder.Open(".")
	if err != nil {
		return l.confined(err)
	}
	err = syncFolder(handle)
	if closeErr := handle.Close(); err == nil {
		err = closeErr
	}
	return err
}
