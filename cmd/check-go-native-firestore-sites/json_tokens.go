package main

import (
	"bytes"
	jsonv1 "encoding/json"
	"encoding/json/jsontext"
	"encoding/json/v2"
	"errors"
	"io"
	"reflect"
)

// jsontext owns stream state. Its supported semantic conversion retains the
// legacy Token/More diagnostics without a legacy decoder or a copied parser.
func manifestToken(dec *jsontext.Decoder) (jsonv1.Token, error) {
	token, err := dec.ReadToken()
	if err != nil {
		// A separator can remain unread when the next property name is absent.
		// Only an unfinished token (not a trailing comma plus whitespace) has
		// the legacy Token unexpected-EOF diagnostic.
		pending := bytes.Trim(dec.UnreadBuffer(), " \n\r\t")
		kind, length := dec.StackIndex(dec.StackDepth())
		value := pending
		if len(value) > 0 && value[0] == ':' {
			value = bytes.Trim(value[1:], " \n\r\t")
		}
		if kind == '{' && length%2 == 1 && len(pending) > 0 && pending[0] == ':' && len(value) > 0 && value[0] == '}' {
			// Legacy Token reports a missing object value rather than the
			// semantic decoder's beginning-of-value message. This private
			// command exposes only text; retain native syntax cause/offset.
			cause := manifestSyntaxError(dec, err)
			var syntax *jsonv1.SyntaxError
			if errors.As(cause, &syntax) {
				return nil, &manifestMissingValueError{cause: syntax}
			}
		}

		if errors.Is(err, io.ErrUnexpectedEOF) && kind == '{' && length%2 == 1 {
			value := pending
			if len(value) > 0 && value[0] == ':' {
				value = bytes.Trim(value[1:], " \n\r\t")
			}
			// Legacy Token returns EOF after a complete name when its colon
			// or value has not started, rather than a saved syntax error.
			if len(value) == 0 {
				return nil, io.EOF
			}
		}

		if len(pending) > 0 && pending[0] == ',' {
			pending = bytes.Trim(pending[1:], " \n\r\t")
		}
		if errors.Is(err, io.ErrUnexpectedEOF) && len(pending) > 0 {
			return nil, io.ErrUnexpectedEOF
		}
		return nil, manifestSyntaxError(dec, err)
	}
	switch token.Kind() {
	case '{', '}', '[', ']':
		return jsonv1.Delim(token.Kind()), nil
	case '"':
		return token.String(), nil
	case '0':
		number, err := token.Float()
		if err != nil {
			return nil, &jsonv1.UnmarshalTypeError{Value: "number " + token.String(), Type: reflect.TypeFor[float64](), Offset: dec.InputOffset()}
		}
		return number, nil
	case 't':
		return true, nil
	case 'f':
		return false, nil
	default:
		return nil, nil
	}
}

func manifestMore(dec *jsontext.Decoder) bool {
	switch dec.PeekKind() {
	case '}', ']', 0:
		return false
	default:
		return true
	}
}

func manifestSyntaxError(dec *jsontext.Decoder, err error) error {
	var syntax *jsontext.SyntacticError
	if !errors.As(err, &syntax) {
		return err
	}
	var discard jsonv1.RawMessage
	return json.UnmarshalDecode(dec, &discard, jsonv1.DefaultOptionsV1())
}

// Keep the private Token diagnostic without manufacturing encoding/json's
// unexported SyntaxError message or retaining an active legacy decoder.
type manifestMissingValueError struct{ cause *jsonv1.SyntaxError }

func (e *manifestMissingValueError) Error() string { return "missing value after object key" }
func (e *manifestMissingValueError) Unwrap() error { return e.cause }
