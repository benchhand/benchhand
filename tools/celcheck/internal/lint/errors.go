// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package lint

import "errors"

var errNotChecked = errors.New("the presence lint reads a checked expression, and this one isn't checked")
