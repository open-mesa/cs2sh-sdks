package cs2sh

import (
	"context"
	"encoding/json"
)

// LiveResult is what [LiveResource.Follow] returns: the structured response
// of the operation that owns the followed path (for example
// *LiveListingDetailResponse for /v1/live/csfloat/listing_detail), or
// *LiveOptionsResponse for an /options path. Switch on its concrete type.
type LiveResult interface {
	Meta() ResponseMeta
	isLiveResult()
}

// liveRoute is one path live.follow accepts (generated in endpoints_gen.go).
type liveRoute struct {
	op      *operation
	options bool              // an /options path: the body is sent unchanged
	result  func() LiveResult // a new, empty result of the path's type
}

// Follow sends a ready-made live query, such as a listing's DetailQuery or
// StoreQuery, a search row's ListingsQuery, or an option's Query: it POSTs
// q.Body to q.Path.
//
// For a live data path it adds raw_response:false and returns that
// operation's structured response; a body holding cursor is sent as the
// cursor alone. For an /options path it sends the body unchanged and returns
// a *LiveOptionsResponse. Any other path is a usage error ([ErrUsage]) before
// any I/O.
func (r *LiveResource) Follow(ctx context.Context, q LiveFollowQuery) (LiveResult, error) {
	route, ok := liveRoutes[q.Path]
	if !ok {
		return nil, newUsageError("live follow: %q is not a live data or options path", q.Path)
	}
	body, err := route.body(q.Body)
	if err != nil {
		return nil, err
	}
	out := route.result()
	if err := r.c.do(ctx, request{method: route.op.method, path: route.op.path, body: body, auth: route.op.auth}, out); err != nil {
		return nil, err
	}
	return out, nil
}

// body is the request body for a followed query (R27).
func (rt liveRoute) body(fields map[string]json.RawMessage) ([]byte, error) {
	if fields == nil {
		fields = map[string]json.RawMessage{}
	}
	if !rt.options && rt.op.cursorField != "" {
		if raw, ok := fields[rt.op.cursorField]; ok && string(raw) != "null" {
			return json.Marshal(map[string]json.RawMessage{rt.op.cursorField: raw})
		}
	}
	if rt.options {
		return json.Marshal(fields)
	}
	// The operation's constants replace any value the caller's body holds for
	// the same key: appending them would send the key twice, which the
	// gateway rejects as invalid JSON.
	merged := make(map[string]json.RawMessage, len(fields)+len(rt.op.constants))
	for k, v := range fields {
		merged[k] = v
	}
	for _, k := range rt.op.constants {
		merged[k.key] = json.RawMessage(k.value)
	}
	return json.Marshal(merged)
}
