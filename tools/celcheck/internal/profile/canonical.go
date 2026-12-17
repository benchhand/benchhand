// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package profile

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"regexp"
	"strconv"
	"strings"

	"github.com/cyberphone/json-canonicalization/go/src/webpki.org/jsoncanonicalizer"
)

// maxSafeInteger is the largest magnitude of an integer in a manifest: I-JSON's safe range, which RFC 8785
// (Appendix B, note 1) recommends. 2^53 itself is refused, since a double can't tell it from 2^53 + 1.
const maxSafeInteger = 1<<53 - 1

var plainInteger = regexp.MustCompile(`^-?(0|[1-9][0-9]*)$`)

// outside is the first value outside the subset of manifests whose canonical bytes every adapter writes alike
// (FR-009): a float, a non-ASCII string or key, or an integer beyond ±(2^53 - 1).
type outside struct {
	pointer string
	reason  string
}

func (o *outside) Error() string { return o.reason }

var (
	errNotJSON      = errors.New("the manifest isn't JSON")
	errRepeatedKey  = errors.New("the manifest repeats a key in one object")
	errTooDeep      = errors.New("the manifest is nested too deep")
	errTrailingData = errors.New("the manifest holds data after its document")
)

// scan reads data as the one JSON document of a manifest and returns the first reason to refuse it, in
// document order: an `*outside` for a value outside the canonical subset, errTooDeep past maxDepth levels,
// errRepeatedKey, or errNotJSON.
func scan(data []byte, maxDepth int) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	if err := scanValue(decoder, nil, 0, maxDepth); err != nil {
		return err
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return errTrailingData
	}
	return nil
}

func scanValue(decoder *json.Decoder, path []string, depth, maxDepth int) error {
	token, err := decoder.Token()
	if err != nil {
		return errNotJSON
	}
	switch value := token.(type) {
	case json.Delim:
		if depth+1 > maxDepth {
			return errTooDeep
		}
		if value == '{' {
			return scanObject(decoder, path, depth+1, maxDepth)
		}
		return scanArray(decoder, path, depth+1, maxDepth)
	case string:
		return scanString(value, path)
	case json.Number:
		return scanNumber(value, path)
	}
	return nil
}

func scanObject(decoder *json.Decoder, path []string, depth, maxDepth int) error {
	seen := map[string]bool{}
	for decoder.More() {
		token, err := decoder.Token()
		key, isString := token.(string)
		if err != nil || !isString {
			return errNotJSON
		}
		if seen[key] {
			return errRepeatedKey
		}
		seen[key] = true
		member := append(path[:len(path):len(path)], key)
		if !isASCII(key) {
			return &outside{pointer(member), "an object key that isn't ASCII"}
		}
		if err := scanValue(decoder, member, depth, maxDepth); err != nil {
			return err
		}
	}
	return closeContainer(decoder)
}

func scanArray(decoder *json.Decoder, path []string, depth, maxDepth int) error {
	for index := 0; decoder.More(); index++ {
		member := append(path[:len(path):len(path)], strconv.Itoa(index))
		if err := scanValue(decoder, member, depth, maxDepth); err != nil {
			return err
		}
	}
	return closeContainer(decoder)
}

func closeContainer(decoder *json.Decoder) error {
	if _, err := decoder.Token(); err != nil {
		return errNotJSON
	}
	return nil
}

func scanString(value string, path []string) error {
	if !isASCII(value) {
		return &outside{pointer(path), "a string that isn't ASCII"}
	}
	return nil
}

func scanNumber(value json.Number, path []string) error {
	text := value.String()
	if !plainInteger.MatchString(text) {
		return &outside{pointer(path), "a number that isn't an integer"}
	}
	n, err := strconv.ParseInt(text, 10, 64)
	if err != nil || n > maxSafeInteger || n < -maxSafeInteger {
		return &outside{pointer(path), "an integer larger in magnitude than 2^53 - 1"}
	}
	return nil
}

func isASCII(text string) bool {
	for i := 0; i < len(text); i++ {
		if text[i] >= 0x80 {
			return false
		}
	}
	return true
}

// pointer is the RFC 6901 JSON Pointer of path.
func pointer(path []string) string {
	var out strings.Builder
	for _, segment := range path {
		out.WriteByte('/')
		out.WriteString(strings.NewReplacer("~", "~0", "/", "~1").Replace(segment))
	}
	return out.String()
}

// Canonical returns the RFC 8785 bytes of the manifest data, with no trailing newline, and their profile digest:
// the SHA-256 of those bytes as 64 lowercase hex digits (FR-009, FR-010). It refuses a manifest outside the
// subset that scan describes, so no adapter writes other bytes for it.
func Canonical(data []byte) (canonical []byte, digest string, err error) {
	if err := scan(data, MaxJSONDepth); err != nil {
		return nil, "", err
	}
	canonical, err = jsoncanonicalizer.Transform(data)
	if err != nil {
		return nil, "", errNotJSON
	}
	sum := sha256.Sum256(canonical)
	return canonical, hex.EncodeToString(sum[:]), nil
}
