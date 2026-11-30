package cs2sh

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"iter"
	"net/url"
)

// This file is the runtime half of the endpoint layer. The generated
// endpoints_gen.go holds one operation per IR operation and thin methods that
// pass it here; nothing in this file knows an endpoint by name.

// operation is one IR operation as the runtime needs it.
type operation struct {
	id     string // IR id, for messages
	method string // "GET" or "POST"
	path   string
	auth   bool // send the bearer key; false only for GET /health

	// constants are body fields every request carries (raw_response:false on
	// structured live calls), except a cursor-only request.
	constants []bodyConstant
	// cursorField is the params field that, when set, is sent alone (R25).
	cursorField string
	// chunk is set for item-list POSTs that are split and merged.
	chunk *chunkSpec
}

// bodyConstant is one constant body field; value is its JSON text.
type bodyConstant struct {
	key   string
	value string
}

// chunkSpec is an operation's chunking metadata.
type chunkSpec struct {
	size        int    // items per request
	itemsField  string // the body field holding the item list
	missingCode string // per-item code synthesized for an all-missing 404 fold
	invalidCode string // per-item code synthesized for an all-invalid 400 fold
}

// callGet sends op as a GET with query q and decodes the response into a new
// T. It returns a nil response on any error.
func callGet[T any](ctx context.Context, c *Client, op *operation, q url.Values) (*T, error) {
	var resp T
	if err := c.do(ctx, request{method: op.method, path: op.path, query: q, auth: op.auth}, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

// callPost sends op as a POST of params (see [operation.body]) and decodes the
// response into a new T. It returns a nil response on any error.
func callPost[T any](ctx context.Context, c *Client, op *operation, params any, cursor string) (*T, error) {
	body, err := op.body(params, cursor)
	if err != nil {
		return nil, err
	}
	var resp T
	if err := c.do(ctx, request{method: op.method, path: op.path, body: body, auth: op.auth}, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

// body builds the JSON body of one request: {cursorField: cursor} alone when
// cursor is set (the server rejects a cursor with any other field), otherwise
// params with op's constants added.
func (op *operation) body(params any, cursor string) ([]byte, error) {
	if cursor != "" && op.cursorField != "" {
		return op.cursorBody(cursor)
	}
	b, err := json.Marshal(params)
	if err != nil {
		return nil, fmt.Errorf("cs2sh: %s: marshal request body: %w", op.id, err)
	}
	return addConstants(b, op.constants), nil
}

// cursorBody is the body of a continuation request.
func (op *operation) cursorBody(cursor string) ([]byte, error) {
	b, err := json.Marshal(map[string]string{op.cursorField: cursor})
	if err != nil {
		return nil, fmt.Errorf("cs2sh: %s: marshal cursor: %w", op.id, err)
	}
	return b, nil
}

// addConstants appends constant fields to a marshaled JSON object. The
// constants are never params fields, so no key repeats.
func addConstants(obj []byte, constants []bodyConstant) []byte {
	if len(constants) == 0 {
		return obj
	}
	obj = bytes.TrimSpace(obj)
	var b bytes.Buffer
	b.Write(obj[:len(obj)-1]) // drop the closing brace
	empty := len(bytes.TrimSpace(obj[1:len(obj)-1])) == 0
	for _, k := range constants {
		if !empty {
			b.WriteByte(',')
		}
		empty = false
		key, _ := json.Marshal(k.key)
		b.Write(key)
		b.WriteByte(':')
		b.WriteString(k.value)
	}
	b.WriteByte('}')
	return b.Bytes()
}

// pagesOf returns a lazy iterator over the pages of a paginated operation.
// The first request sends params (or the cursor alone when cursor is set);
// while next returns a non-nil cursor, the following request sends that cursor
// alone to the same path. Nothing is sent for a page the loop does not reach,
// and there is no wait between pages. An error ends the sequence after it is
// yielded.
func pagesOf[T any](ctx context.Context, c *Client, op *operation, params any, cursor string, next func(*T) *string) iter.Seq2[*T, error] {
	return func(yield func(*T, error) bool) {
		body, err := op.body(params, cursor)
		if err != nil {
			yield(nil, err)
			return
		}
		for {
			var resp T
			if err := c.do(ctx, request{method: op.method, path: op.path, body: body, auth: op.auth}, &resp); err != nil {
				yield(nil, err)
				return
			}
			if !yield(&resp, nil) {
				return
			}
			nc := next(&resp)
			if nc == nil {
				return
			}
			if body, err = op.cursorBody(*nc); err != nil {
				yield(nil, err)
				return
			}
		}
	}
}

// rowsOf flattens a page iterator into its rows, in page order. A page is
// fetched only when the loop reaches its first row.
func rowsOf[T, R any](pages iter.Seq2[*T, error], rows func(*T) []R) iter.Seq2[R, error] {
	return func(yield func(R, error) bool) {
		for page, err := range pages {
			if err != nil {
				var zero R
				yield(zero, err)
				return
			}
			for _, row := range rows(page) {
				if !yield(row, nil) {
					return
				}
			}
		}
	}
}
