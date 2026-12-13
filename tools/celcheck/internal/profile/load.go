// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Package profile loads and verifies a rule scope's environment profile manifest and builds the CEL environment
// from it (spec 002, FR-015, FR-016, FR-038). A manifest is checked in this order, and the environment is built
// only from a Verified value, which Load alone returns: the size, the JSON, the canonical subset and digest, the
// extensions and options against the tool's inventory, the contract, and the descriptor set's SHA-256.
package profile

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

const (
	// MaxArtifactBytes is the largest manifest or descriptor set the tool reads: 4 MiB (FR-048).
	MaxArtifactBytes = 4_194_304
	// MaxJSONDepth is the deepest JSON nesting the tool reads; the manifest object is level 1 (FR-048).
	MaxJSONDepth = 64

	manifestSuffix  = ".profile.json"
	manifestVersion = 1
)

var sha256Hex = regexp.MustCompile(`^[0-9a-f]{64}$`)

// Verified is a scope's profile after every check of Load: its manifest, its descriptor set's bytes, which match
// the manifest's SHA-256, its profile digest, and the manifest's path as the caller gave it.
type Verified struct {
	Manifest      contracts.EnvironmentProfile
	DescriptorSet []byte
	Digest        string
	Path          string
}

// Load reads and verifies the manifest at path, and the descriptor set beside it. It returns a *Refusal for a
// manifest the tool refuses, and any other error for a file it can't read.
func Load(path string) (*Verified, error) {
	scope, ok := strings.CutSuffix(filepath.Base(path), manifestSuffix)
	if !ok || scope == "" {
		return nil, fmt.Errorf("%s isn't a %s file", path, manifestSuffix)
	}
	r := reporter{path: path, scope: scope}
	data, err := r.read(path)
	if err != nil {
		return nil, err
	}
	_, digest, err := Canonical(data)
	if err != nil {
		return nil, r.canonicalRefusal(err)
	}
	manifest, err := r.checkedManifest(data)
	if err != nil {
		return nil, err
	}
	set, err := r.descriptorSet(path, manifest)
	if err != nil {
		return nil, err
	}
	return &Verified{Manifest: *manifest, DescriptorSet: set, Digest: digest, Path: path}, nil
}

// checkedManifest decodes the manifest and refuses what the tool can't set, then what breaks the contract. The
// inventory goes first, so that an extension version or option the tool can't set gets its own finding.
func (r reporter) checkedManifest(data []byte) (*contracts.EnvironmentProfile, error) {
	manifest, err := r.decode(data)
	if err != nil {
		return nil, err
	}
	if err := r.inventory(manifest); err != nil {
		return nil, err
	}
	if err := r.schema(data, profileSchema, "the manifest breaks its contract Cel.Profile"); err != nil {
		return nil, err
	}
	if err := r.contract(manifest); err != nil {
		return nil, err
	}
	return manifest, nil
}

// descriptorSet reads the descriptor set beside the manifest and refuses bytes whose SHA-256 isn't the
// manifest's.
func (r reporter) descriptorSet(path string, manifest *contracts.EnvironmentProfile) ([]byte, error) {
	set, err := r.read(filepath.Join(filepath.Dir(path), manifest.DescriptorSet.File))
	if err != nil {
		return nil, err
	}
	sum := sha256.Sum256(set)
	if hex.EncodeToString(sum[:]) != string(manifest.DescriptorSet.Sha256) {
		return nil, r.refuse("cel.descriptor_set.mismatch", "",
			fmt.Sprintf("the descriptor set %s has a SHA-256 that differs from the one the manifest records, so its types can't be trusted", manifest.DescriptorSet.File))
	}
	return set, nil
}

// read returns the file at path, up to the bound. A file past it is refused with cel.limit.exceeded.
func (r reporter) read(path string) ([]byte, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	data, err := io.ReadAll(io.LimitReader(file, MaxArtifactBytes+1))
	if closeErr := file.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return nil, err
	}
	if len(data) > MaxArtifactBytes {
		return nil, r.refuse("cel.limit.exceeded", "",
			fmt.Sprintf("%s is larger than %d bytes, the fixed bound MAX_ARTIFACT_BYTES (FR-048)", filepath.Base(path), MaxArtifactBytes))
	}
	return data, nil
}

func (r reporter) canonicalRefusal(err error) error {
	var found *outside
	switch {
	case errors.As(err, &found):
		return r.refuse("cel.profile.not_canonical", found.pointer,
			fmt.Sprintf("the profile manifest holds %s. Its canonical JSON (RFC 8785) may hold only ASCII strings and integers no larger in magnitude than 2^53 - 1, so that every adapter writes the same bytes (FR-009)", found.reason))
	case errors.Is(err, errTooDeep):
		return r.refuse("cel.limit.exceeded", "",
			fmt.Sprintf("the profile manifest is nested deeper than %d levels, the fixed bound MAX_JSON_DEPTH (FR-048)", MaxJSONDepth))
	}
	return r.refuse("cel.profile.invalid", "", err.Error())
}

// schema refuses data that breaks the published schema at ref, naming the first instance that does. An error of
// the validator itself, which no data can cause, is an infrastructure error.
func (r reporter) schema(data []byte, ref, what string) error {
	at, ok, err := validateSchema(ref, data)
	if err != nil {
		return err
	}
	if !ok {
		return r.refuse("cel.profile.invalid", at, what)
	}
	return nil
}

// decode reads the manifest into the generated type, refusing a field the type has no place for.
func (r reporter) decode(data []byte) (*contracts.EnvironmentProfile, error) {
	decoder := json.NewDecoder(strings.NewReader(string(data)))
	decoder.DisallowUnknownFields()
	manifest := &contracts.EnvironmentProfile{}
	if err := decoder.Decode(manifest); err != nil {
		return nil, r.refuse("cel.profile.invalid", "", "the manifest breaks its contract Cel.Profile: "+err.Error())
	}
	return manifest, nil
}

// contract checks what the schema can't say: the manifest's version and name against the file's, and the
// descriptor set as a file beside the manifest.
func (r reporter) contract(manifest *contracts.EnvironmentProfile) error {
	file := manifest.DescriptorSet.File
	switch {
	case manifest.ManifestVersion != manifestVersion:
		return r.refuse("cel.profile.invalid", "/manifest_version", "the manifest version isn't 1")
	case string(manifest.Name) != r.scope:
		return r.refuse("cel.profile.invalid", "/name", "the manifest names another scope")
	case file == "" || filepath.Base(file) != file || file == "." || file == "..":
		return r.refuse("cel.profile.invalid", "/descriptor_set/file", "the descriptor set isn't a file beside the manifest")
	case !sha256Hex.MatchString(string(manifest.DescriptorSet.Sha256)):
		return r.refuse("cel.profile.invalid", "/descriptor_set/sha256", "the descriptor set's SHA-256 isn't 64 lowercase hex digits")
	}
	return nil
}
