package cs2sh

import (
	"bytes"
	"encoding/json"
	"errors"
	"sort"
)

// Unknown-field preservation (R22).
//
// encoding/json drops object keys a struct does not declare. Every generated
// response object therefore has an Extra map, and every response root type has
// an UnmarshalJSON that decodes in two passes over the same bytes:
//
//  1. a plain decode of the known fields (no custom unmarshaler below the
//     root, so nested values cost nothing extra), then
//  2. one linear walk of the raw JSON, guided by the generated walkExtra
//     methods, that copies each key the type does not know into the Extra map
//     of the object it belongs to.
//
// The walk only allocates when it finds an unknown key. MarshalJSON on every
// response object writes Extra back after the known fields, in key order.
// A nested type decoded on its own with json.Unmarshal does not fill Extra;
// decodeNested does.

var errExtraScan = errors.New("cs2sh: malformed JSON while collecting unknown fields")

// extraWalker is a pointer to a generated response object.
type extraWalker[T any] interface {
	*T
	walkExtra(s *extraScanner) (bool, error)
}

// unmarshalWithExtra decodes data into plain (the receiver converted to a
// method-less type) and then collects unknown fields into w.
func unmarshalWithExtra(data []byte, plain any, w interface {
	walkExtra(s *extraScanner) (bool, error)
}) error {
	if err := json.Unmarshal(data, plain); err != nil {
		return err
	}
	_, err := w.walkExtra(&extraScanner{data: data})
	return err
}

// decodeNested decodes a nested response object on its own, Extra included.
func decodeNested[T any, P extraWalker[T]](data []byte, v P) error {
	if err := json.Unmarshal(data, v); err != nil {
		return err
	}
	_, err := v.walkExtra(&extraScanner{data: data})
	return err
}

// marshalWithExtra marshals v (a method-less copy of a response object) and
// appends extra's keys, sorted, before the closing brace.
func marshalWithExtra(v any, extra map[string]json.RawMessage) ([]byte, error) {
	b, err := json.Marshal(v)
	if err != nil || len(extra) == 0 {
		return b, err
	}
	keys := make([]string, 0, len(extra))
	for k := range extra {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	var buf bytes.Buffer
	buf.Grow(len(b) + 32*len(keys))
	buf.Write(b[:len(b)-1])
	first := len(b) == 2 // the known fields marshaled to {}
	for _, k := range keys {
		if !first {
			buf.WriteByte(',')
		}
		first = false
		kb, err := json.Marshal(k)
		if err != nil {
			return nil, err
		}
		buf.Write(kb)
		buf.WriteByte(':')
		if raw := extra[k]; len(raw) > 0 {
			buf.Write(raw)
		} else {
			buf.WriteString("null")
		}
	}
	buf.WriteByte('}')
	return buf.Bytes(), nil
}

// walkSlice walks a JSON array whose elements decoded into xs.
func walkSlice[T any, P extraWalker[T]](s *extraScanner, xs []T) (bool, error) {
	return s.array(func(i int) (bool, error) {
		if i >= len(xs) {
			return false, s.skip()
		}
		return P(&xs[i]).walkExtra(s)
	})
}

// walkMap walks a JSON object whose values decoded into m. An entry whose
// subtree gained Extra fields is written back, since map values are copies.
func walkMap[T any, P extraWalker[T]](s *extraScanner, m map[string]T) (bool, error) {
	return s.object(func(key []byte) (bool, error) {
		e, ok := m[string(key)]
		if !ok {
			return false, s.skip()
		}
		changed, err := P(&e).walkExtra(s)
		if changed {
			m[string(key)] = e
		}
		return changed, err
	})
}

// extraScanner is a minimal cursor over JSON that encoding/json has already
// validated. It finds object keys and value boundaries; it never decodes
// values.
type extraScanner struct {
	data []byte
	pos  int
}

func (s *extraScanner) ws() {
	for s.pos < len(s.data) {
		switch s.data[s.pos] {
		case ' ', '\t', '\n', '\r':
			s.pos++
		default:
			return
		}
	}
}

func (s *extraScanner) peek() byte {
	if s.pos < len(s.data) {
		return s.data[s.pos]
	}
	return 0
}

// object walks the object at the cursor, calling field with each decoded key
// and the cursor on its value; field must consume the value. A value that is
// not an object (null, for a nil pointer) is skipped. It reports whether any
// field call reported a change.
func (s *extraScanner) object(field func(key []byte) (bool, error)) (bool, error) {
	s.ws()
	if s.peek() != '{' {
		return false, s.skip()
	}
	s.pos++
	s.ws()
	if s.peek() == '}' {
		s.pos++
		return false, nil
	}
	changed := false
	for {
		s.ws()
		key, err := s.str()
		if err != nil {
			return changed, err
		}
		s.ws()
		if s.peek() != ':' {
			return changed, errExtraScan
		}
		s.pos++
		s.ws()
		c, err := field(key)
		if err != nil {
			return changed, err
		}
		changed = changed || c
		s.ws()
		switch s.peek() {
		case ',':
			s.pos++
		case '}':
			s.pos++
			return changed, nil
		default:
			return changed, errExtraScan
		}
	}
}

// array walks the array at the cursor, calling elem with each index and the
// cursor on that element; elem must consume it. A non-array is skipped.
func (s *extraScanner) array(elem func(i int) (bool, error)) (bool, error) {
	s.ws()
	if s.peek() != '[' {
		return false, s.skip()
	}
	s.pos++
	s.ws()
	if s.peek() == ']' {
		s.pos++
		return false, nil
	}
	changed := false
	for i := 0; ; i++ {
		s.ws()
		c, err := elem(i)
		if err != nil {
			return changed, err
		}
		changed = changed || c
		s.ws()
		switch s.peek() {
		case ',':
			s.pos++
		case ']':
			s.pos++
			return changed, nil
		default:
			return changed, errExtraScan
		}
	}
}

// capture copies the value at the cursor into (*extra)[key].
func (s *extraScanner) capture(extra *map[string]json.RawMessage, key []byte) (bool, error) {
	s.ws()
	start := s.pos
	if err := s.skip(); err != nil {
		return false, err
	}
	raw := make(json.RawMessage, s.pos-start)
	copy(raw, s.data[start:s.pos])
	if *extra == nil {
		*extra = make(map[string]json.RawMessage)
	}
	(*extra)[string(key)] = raw
	return true, nil
}

// str reads the string at the cursor and returns its decoded bytes. Without
// escapes the result aliases the input.
func (s *extraScanner) str() ([]byte, error) {
	if s.peek() != '"' {
		return nil, errExtraScan
	}
	start := s.pos
	escaped, err := s.skipString()
	if err != nil {
		return nil, err
	}
	if !escaped {
		return s.data[start+1 : s.pos-1], nil
	}
	var out string
	if err := json.Unmarshal(s.data[start:s.pos], &out); err != nil {
		return nil, err
	}
	return []byte(out), nil
}

// skipString moves past the string at the cursor and reports whether it holds
// an escape.
func (s *extraScanner) skipString() (bool, error) {
	escaped := false
	for i := s.pos + 1; i < len(s.data); i++ {
		switch s.data[i] {
		case '\\':
			escaped = true
			i++
		case '"':
			s.pos = i + 1
			return escaped, nil
		}
	}
	return escaped, errExtraScan
}

// skip moves past one value of any kind.
func (s *extraScanner) skip() error {
	s.ws()
	if s.pos >= len(s.data) {
		return errExtraScan
	}
	switch s.data[s.pos] {
	case '"':
		_, err := s.skipString()
		return err
	case '{', '[':
		depth := 0
		for s.pos < len(s.data) {
			switch s.data[s.pos] {
			case '"':
				if _, err := s.skipString(); err != nil {
					return err
				}
				continue
			case '{', '[':
				depth++
			case '}', ']':
				depth--
				if depth == 0 {
					s.pos++
					return nil
				}
			}
			s.pos++
		}
		return errExtraScan
	default: // number, true, false, null
		for s.pos < len(s.data) {
			switch s.data[s.pos] {
			case ',', '}', ']', ' ', '\t', '\n', '\r':
				return nil
			}
			s.pos++
		}
		return nil
	}
}
