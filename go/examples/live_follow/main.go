// Command live_follow makes a structured live CSFloat listings call through
// an option's query, then follows a listing's detail query.
//
// Live responses carry ready-made follow-up queries ({path, body}): each
// option of an *Options call has a Query, and each listing has a DetailQuery.
// client.Live.Follow(ctx, query) sends one and returns the matching
// structured response, so a caller never builds those bodies by hand.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"os"
	"strings"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
)

const item = "AK-47 | Redline (Field-Tested)"

func main() {
	if os.Getenv("CS2SH_API_KEY") == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}
	if err := run(context.Background(), cs2sh.New()); err != nil {
		switch {
		case cs2sh.IsNotFound(err):
			fmt.Println("/v1/live is not deployed on this server yet")
		case cs2sh.IsForbidden(err):
			fmt.Println("live calls were rejected for this key:", err)
		default:
			fmt.Println("error:", err)
		}
	}
}

func run(ctx context.Context, client *cs2sh.Client) error {
	options, err := client.Live.CSFloat.ListingsOptions(ctx, cs2sh.LiveCSFloatListingsOptionsParams{Field: "listing_type"})
	if err != nil {
		return err
	}
	labels := make([]string, 0, len(options.Options))
	var buyNow *cs2sh.LiveOption
	for i, o := range options.Options {
		labels = append(labels, o.Label)
		if o.Label == "buy_now" {
			buyNow = &options.Options[i]
		}
	}
	fmt.Println("listing_type choices:", strings.Join(labels, ", "))
	if buyNow == nil {
		fmt.Println("no buy_now option offered")
		return nil
	}

	// The option's query selects buy_now; add the item and follow it.
	name, err := json.Marshal(item)
	if err != nil {
		return err
	}
	query := cs2sh.LiveFollowQuery{Path: buyNow.Query.Path, Body: maps.Clone(buyNow.Query.Body)}
	if query.Body == nil {
		query.Body = map[string]json.RawMessage{}
	}
	query.Body["market_hash_name"] = name
	res, err := client.Live.Follow(ctx, query)
	if err != nil {
		return err
	}
	listings, ok := res.(*cs2sh.LiveListingsResponse)
	if !ok {
		fmt.Printf("unexpected response: %T\n", res)
		return nil
	}
	rows := listings.Data.Listings
	fmt.Printf("%d live buy_now listings for %q\n", len(rows), item)
	for _, l := range rows[:min(5, len(rows))] {
		fmt.Printf("  %s  %v %s  float=%v\n", cs2sh.Deref(l.ID), cs2sh.Deref(l.Price), cs2sh.Deref(l.Currency), cs2sh.Deref(l.Item.Float))
	}

	for _, l := range rows {
		if l.DetailQuery == nil {
			continue
		}
		detail, err := client.Live.Follow(ctx, *l.DetailQuery)
		if err != nil {
			return err
		}
		if d, ok := detail.(*cs2sh.LiveListingDetailResponse); ok {
			fmt.Printf("followed detail_query for listing %s: %s\n", cs2sh.Deref(l.ID), d.Operation)
		}
		break
	}
	return nil
}
