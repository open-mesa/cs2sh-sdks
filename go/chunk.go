package cs2sh

import (
	"context"
	"encoding/json"
	"reflect"
	"strings"
)

// normalizeItems trims each name, drops empty ones, and removes duplicates,
// keeping first-seen order (R6). A list that normalizes to empty makes
// [callChunked] fail with [ErrNoItems] before any I/O.
func normalizeItems(items []string) []string {
	seen := make(map[string]struct{}, len(items))
	out := make([]string, 0, len(items))
	for _, it := range items {
		t := strings.TrimSpace(it)
		if t == "" {
			continue
		}
		if _, ok := seen[t]; ok {
			continue
		}
		seen[t] = struct{}{}
		out = append(out, t)
	}
	return out
}

// chunkItems splits xs into consecutive slices of at most size items. A
// non-positive size falls back to defaultChunkSize. The slices share xs's
// backing array, which is safe because callers only read them.
func chunkItems(xs []string, size int) [][]string {
	if size <= 0 {
		size = defaultChunkSize
	}
	if len(xs) == 0 {
		return nil
	}
	chunks := make([][]string, 0, (len(xs)+size-1)/size)
	for i := 0; i < len(xs); i += size {
		chunks = append(chunks, xs[i:min(i+size, len(xs))])
	}
	return chunks
}

// chunkResult is a pointer to a chunked operation's response type. The
// generated mergeChunk folds a later chunk's items and errors into the
// receiver (R8 to R10); chunkErrors exposes its errors slice for folding.
type chunkResult[T any] interface {
	*T
	mergeChunk(src *T)
	chunkErrors() *[]ItemError
}

// callChunked sends op once per chunk of the normalized items, one request
// after another, and merges the responses.
//
// The merged response takes every top-level field from the first successful
// chunk, merges items with the generated mergeChunk, and concatenates errors in
// chunk order. A chunk that fails with a foldable error (an all-invalid 400 or
// an all-missing 404, R11) contributes its per-item errors instead of failing
// the call. Any other error stops the loop and is returned with the merge of
// the chunks handled so far, or a nil response when none succeeded. When no
// chunk succeeds and one folded, the first folded chunk's error is returned
// with a nil response (R12). The merged response's Meta is the last 2xx
// chunk's (R13).
func callChunked[T any, P chunkResult[T]](ctx context.Context, c *Client, op *operation, items []string, bodyFor func(items []string) any) (*T, error) {
	norm := normalizeItems(items)
	if len(norm) == 0 {
		return nil, ErrNoItems
	}
	var (
		acc       P
		pending   []ItemError // folded errors seen before the first success
		firstFold error
	)
	for _, chunk := range chunkItems(norm, op.chunk.size) {
		resp, err := callPost[T](ctx, c, op, bodyFor(chunk), "")
		if err == nil {
			p := P(resp)
			if acc == nil {
				acc = p
				if len(pending) > 0 {
					errs := acc.chunkErrors()
					*errs = append(pending, *errs...)
					pending = nil
				}
				continue
			}
			acc.mergeChunk(resp)
			setMetaFrom(acc, p)
			continue
		}
		itemErrs, foldable := foldChunkError(err, op.chunk, chunk)
		if !foldable {
			return (*T)(acc), err
		}
		if firstFold == nil {
			firstFold = err
		}
		if acc == nil {
			pending = append(pending, itemErrs...)
		} else {
			errs := acc.chunkErrors()
			*errs = append(*errs, itemErrs...)
		}
	}
	if acc == nil {
		return nil, firstFold
	}
	return (*T)(acc), nil
}

// setMetaFrom copies src's response meta onto dst.
func setMetaFrom(dst, src any) {
	d, ok := dst.(metaCarrier)
	s, ok2 := src.(metaCarrier)
	if ok && ok2 {
		d.setMeta(s.Meta())
	}
}

// foldChunkError reports whether err is a per-chunk failure to fold into the
// merged errors (R11) and, if so, its per-item errors: details.errors, or one
// synthesized entry per item of the chunk with the operation's missing or
// invalid code and the server message.
func foldChunkError(err error, spec *chunkSpec, chunk []string) ([]ItemError, bool) {
	apiErr, ok := AsAPIError(err)
	if !ok {
		return nil, false
	}
	var code string
	switch {
	case apiErr.Status == foldValidationStatus && apiErr.Code == foldValidationError &&
		(hasDetailErrors(apiErr) || strings.Contains(apiErr.Message, foldValidationMarker)):
		code = spec.invalidCode
	case apiErr.Status == foldNotFoundStatus && apiErr.Code == foldNotFoundError &&
		(hasDetailErrors(apiErr) || strings.Contains(apiErr.Message, foldNotFoundMarker)):
		code = spec.missingCode
	default:
		return nil, false
	}
	itemErrs := detailErrors(apiErr)
	if len(itemErrs) == 0 {
		itemErrs = make([]ItemError, 0, len(chunk))
		for _, it := range chunk {
			itemErrs = append(itemErrs, ItemError{Item: it, Code: ItemErrorCode(code), Message: apiErr.Message})
		}
	}
	return itemErrs, true
}

// hasDetailErrors reports whether apiErr carries a non-empty details.errors
// array.
func hasDetailErrors(apiErr *APIError) bool {
	arr, ok := apiErr.detailsObject()["errors"].([]any)
	return ok && len(arr) > 0
}

// detailErrors decodes details.errors into item errors, unknown fields
// included. Entries that are not item-error objects are skipped.
func detailErrors(apiErr *APIError) []ItemError {
	var wrapper struct {
		Errors []json.RawMessage `json:"errors"`
	}
	if json.Unmarshal(apiErr.Details, &wrapper) != nil {
		return nil
	}
	out := make([]ItemError, 0, len(wrapper.Errors))
	for _, raw := range wrapper.Errors {
		var e ItemError
		if decodeNested(raw, &e) == nil {
			out = append(out, e)
		}
	}
	return out
}

// mergeOverwrite copies every entry of src into dst, a later entry replacing
// an earlier one on a key collision (R9). It allocates dst when needed.
func mergeOverwrite[E any](dst, src map[string]E) map[string]E {
	if len(src) == 0 {
		return dst
	}
	if dst == nil {
		dst = make(map[string]E, len(src))
	}
	for k, v := range src {
		dst[k] = v
	}
	return dst
}

// mergeVariants merges src into dst for variant-bearing items (R10). On a key
// collision, when the earlier entry's base series is empty (a phase-only
// chunk) the later entry replaces every field except variants; then the two
// variants maps are unioned, the earlier entry winning a shared variant key.
func mergeVariants[E, V any](dst, src map[string]E, baseEmpty func(*E) bool, variants func(*E) *map[string]V) map[string]E {
	if len(src) == 0 {
		return dst
	}
	if dst == nil {
		dst = make(map[string]E, len(src))
	}
	for k, later := range src {
		earlier, ok := dst[k]
		if !ok {
			dst[k] = later
			continue
		}
		merged := earlier
		if baseEmpty(&earlier) {
			merged = later
		}
		*variants(&merged) = unionEarlierWins(*variants(&earlier), *variants(&later))
		dst[k] = merged
	}
	return dst
}

// unionEarlierWins adds the keys of later that earlier lacks to earlier.
func unionEarlierWins[V any](earlier, later map[string]V) map[string]V {
	if len(later) == 0 {
		return earlier
	}
	if earlier == nil {
		return later
	}
	for k, v := range later {
		if _, ok := earlier[k]; !ok {
			earlier[k] = v
		}
	}
	return earlier
}

// isZero reports whether v is its type's zero value. A decoded empty object
// ({}) is zero: its pointers are nil and its Extra map was never allocated.
func isZero[T any](v T) bool {
	return reflect.ValueOf(&v).Elem().IsZero()
}
