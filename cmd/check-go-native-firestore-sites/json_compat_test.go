package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"reflect"
	"strings"
	"testing"
)

// Frozen pre-migration decoder and policy path from origin/main424a2a6e.
func frozenUniqueJSON(d *json.Decoder) error {
	t, err := d.Token()
	if err != nil {
		return err
	}
	delimiter, ok := t.(json.Delim)
	if !ok {
		return nil
	}
	switch delimiter {
	case '{':
		seen := map[string]bool{}
		for d.More() {
			k, err := d.Token()
			if err != nil {
				return err
			}
			key, ok := k.(string)
			if !ok {
				return fmt.Errorf("invalid object key")
			}
			if seen[key] {
				return fmt.Errorf("duplicate JSON key %q", key)
			}
			seen[key] = true
			if err := frozenUniqueJSON(d); err != nil {
				return err
			}
		}
	case '[':
		for d.More() {
			if err := frozenUniqueJSON(d); err != nil {
				return err
			}
		}
	default:
		return fmt.Errorf("unexpected JSON delimiter")
	}
	_, err = d.Token()
	return err
}

func frozenLoadManifest(data []byte) (manifest, error) {
	var m manifest
	d := json.NewDecoder(bytes.NewReader(data))
	if err := frozenUniqueJSON(d); err != nil {
		return m, err
	}
	if _, err := d.Token(); err != io.EOF {
		return m, fmt.Errorf("manifest must contain one JSON value")
	}
	d = json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	if err := d.Decode(&m); err != nil {
		return m, err
	}
	if m.Version != 1 || m.Repositories == nil {
		return m, fmt.Errorf("manifest requires version 1 and repositories object")
	}
	for name, r := range m.Repositories {
		if !repositoryName.MatchString(name) || strings.Contains(name, "..") {
			return m, fmt.Errorf("invalid repository %q", name)
		}
		if r.Sites == nil {
			return m, fmt.Errorf("%s requires explicit sites array", name)
		}
		seen := map[string]bool{}
		for _, s := range r.Sites {
			if !safePath(s.File) || !strings.HasSuffix(s.File, ".go") || !nativeImport(s.Import) || !digest.MatchString(s.SHA256) {
				return m, fmt.Errorf("invalid native site in %s: %q", name, s.File)
			}
			switch s.Class {
			case "secured-factory", "deliberate-native-owner", "read-only-native-owner", "test-only":
			default:
				return m, fmt.Errorf("invalid class for %s", s.File)
			}
			if s.Class == "test-only" && !strings.HasSuffix(s.File, "_test.go") {
				return m, fmt.Errorf("test-only must name a test file: %s", s.File)
			}
			if strings.TrimSpace(s.Owner) == "" || strings.TrimSpace(s.Rationale) == "" || !reviewReference(s.Review) || !strings.HasPrefix(s.Test, "https://github.com/") {
				return m, fmt.Errorf("site %s requires owner, rationale, review URL or artifact digest, and GitHub test reference", s.File)
			}
			key := s.File + "\x00" + s.Import
			if seen[key] {
				return m, fmt.Errorf("duplicate site: %s", s.File)
			}
			seen[key] = true
		}
	}
	return m, nil
}

func TestManifestLegacyJSONParity(t *testing.T) {
	base := `{"version":1,"repositories":{"acme/app":{"sites":[{"file":"x.go","import":"cloud.google.com/go/firestore","sha256":"` + strings.Repeat("a", 64) + `","class":"secured-factory","owner":"雪<>&","rationale":"reviewed","review":"https://github.com/acme/app/pull/1","test":"https://github.com/acme/app/blob/main/x_test.go"}]}}}`
	cases := []string{base, " {\"version\":1,\"repositories\":{}} \n", `null`, `{}`, `[]`, `1`, `1e1000`, `true`, `"x"`, ``, `{"version":1.0,"repositories":{}}`, `{"version":1e0,"repositories":{}}`, `{"version":null,"repositories":{}}`, `{"VERSION":1,"REPOSITORIES":{}}`, `{"version":0,"VERSION":1,"repositories":{}}`, `{"version":1,"version":1,"repositories":{}}`, `{"version":1,"\u0076ersion":1,"repositories":{}}`, `{"version":1,"repositories":{"x":{"sites":[],"sites":[]}}}`, `{"version":1,"repositories":{},"extra":{"a":1,"a":2}}`, `{"version":1,"repositories":{},"extra":{"雪":1,"\u96ea":2}}`, `{"version":1,"repositories":{},"extra":{"a":1e1000}}`, `{"version":1,"repositories":{},"extra":{"x":[],"y":true}}`, `{"version":1,"repositories":{"acme/app":{"sites":[],"unknown":true}}}`, `{"version":1,"repositories":null}`, `{"version":1,"repositories":{"acme/app":{"sites":null}}}`, `{"version":1,"repositories":{"acme/app":{"sites":[]}}}`}
	cases = append(cases, strings.Replace(base, "雪<>&", string([]byte{255}), 1), strings.Replace(base, "雪<>&", `\ud800`, 1), strings.Replace(base, `"file":"x.go"`, `"file":"x.go","unknown":true`, 1), strings.Replace(base, `"owner":"雪<>&"`, `"owner":"first","owner":"last"`, 1))

	cases = append(cases, `{"version":1,"repositories":{},"extra":{"\ufffd":1,"`+string([]byte{255})+`":2}}`, `{"version":1,"repositories":{},"extra":{"\ud800":1,"\ufffd":2}}`)
	for _, doc := range []string{`{"unknown":[null,true,false,1e2,{"x":"雪\u96ea","y":[]}]}`, `{"x":{} ,`, `{"x"`, `{"x":`, `{"x": }`, `{"x" 1}`, `{"x":tru}`, `{"x":01}`, `{"x":1e}`, `{"x":1,}`, `[1,]`, `{"x":]}`, `{"x":1 "y":2}`, `{"x":[}`, `{"x": "bad\q"}`} {
		cases = append(cases, doc)
		for i := 0; i < len(doc); i++ {
			cases = append(cases, doc[:i])
		}
	}

	for _, space := range []string{"\v", "\f", "\u00a0", "\u2003", "\n\t\r "} {
		cases = append(cases, `{"x"`+space+`}`, `{"x":`+space+`}`, `{"x"`+space+`:}`, `{"x":`+space, `{"x"`+space)
	}
	for _, tail := range []string{`{}`, `null`, `,`, `x`, ` ]`, " \n\t"} {
		cases = append(cases, base+tail)
	}
	for i := 0; i < len(base); i++ {
		cases = append(cases, base[:i])
	}
	for i, raw := range cases {
		t.Run(fmt.Sprint(i), func(t *testing.T) {
			want, we := frozenLoadManifest([]byte(raw))
			got, ge := loadManifest([]byte(raw))
			if !reflect.DeepEqual(got, want) || !sameManifestDiagnostic(ge, we) {
				t.Fatalf("input %q: got %#v / %T %#v; want %#v / %T %#v", raw, got, ge, ge, want, we, we)
			}
		})
	}
}

func sameManifestDiagnostic(got, want error) bool {
	if reflect.DeepEqual(got, want) {
		return true
	}
	// The private command's sole approved representation exception retains the
	// exact displayed text and syntax offset, and exposes the native cause.
	var adapted *manifestMissingValueError
	var oldSyntax, nativeSyntax *json.SyntaxError
	return errors.As(got, &adapted) && errors.As(want, &oldSyntax) && errors.As(got, &nativeSyntax) && got.Error() == want.Error() && nativeSyntax.Offset == oldSyntax.Offset && adapted.Unwrap() == nativeSyntax
}

func TestManifestMissingValueCLIDiagnostic(t *testing.T) {
	root := fixture(t)
	write(t, root, "sites.json", `{"x": }`)
	var out, diagnostic bytes.Buffer
	if code := run([]string{"--root", root, "--repository", repo, "--manifest", "sites.json"}, &out, &diagnostic); code != 2 || out.Len() != 0 || diagnostic.String() != "missing value after object key\n" {
		t.Fatalf("CLI = %d / %q / %q", code, out.String(), diagnostic.String())
	}
}
