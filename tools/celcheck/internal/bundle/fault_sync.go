// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

//go:build celcheck_fault_sync

package bundle

import (
	"os"
	"syscall"
)

// A build for the host's tests alone, which no release uses: the destination folder's sync after the rename fails
// with EIO, as a failing disk would, so a test sees the host refuse a publish whose durability is unknown.
func init() {
	syncFolder = func(*os.File) error { return syscall.EIO }
}
