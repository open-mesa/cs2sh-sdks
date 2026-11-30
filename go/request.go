package cs2sh

import (
	"bytes"
	"encoding/json"
)

// OneOrMany is a request value the API accepts either as one value or as a
// list, such as market_hash_name on CSFloat live listings. Build it with
// [One] or [Many]; it is sent exactly as built, a value or a JSON array.
type OneOrMany[T any] struct {
	values []T
	many   bool
}

// One returns a OneOrMany sent as the single value v.
func One[T any](v T) *OneOrMany[T] {
	return &OneOrMany[T]{values: []T{v}}
}

// Many returns a OneOrMany sent as a JSON array of vs, even when vs holds one
// value. With no values it returns nil, so the parameter is left out: an empty
// list counts as unset (R3), and the server rejects an empty array.
func Many[T any](vs ...T) *OneOrMany[T] {
	if len(vs) == 0 {
		return nil
	}
	return &OneOrMany[T]{values: append([]T{}, vs...), many: true}
}

// Values returns the value or values, in order.
func (o OneOrMany[T]) Values() []T { return append([]T(nil), o.values...) }

// IsList reports whether o is sent as a JSON array.
func (o OneOrMany[T]) IsList() bool { return o.many || len(o.values) != 1 }

// MarshalJSON writes the single value, or a JSON array.
func (o OneOrMany[T]) MarshalJSON() ([]byte, error) {
	if !o.IsList() {
		return json.Marshal(o.values[0])
	}
	if o.values == nil {
		return []byte("[]"), nil
	}
	return json.Marshal(o.values)
}

// UnmarshalJSON reads a single value or a JSON array.
func (o *OneOrMany[T]) UnmarshalJSON(data []byte) error {
	if t := bytes.TrimSpace(data); len(t) > 0 && t[0] == '[' {
		var vs []T
		if err := json.Unmarshal(t, &vs); err != nil {
			return err
		}
		*o = OneOrMany[T]{values: vs, many: true}
		return nil
	}
	var v T
	if err := json.Unmarshal(data, &v); err != nil {
		return err
	}
	*o = OneOrMany[T]{values: []T{v}}
	return nil
}
