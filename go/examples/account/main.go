// Command account reads what the calling key can do: plan, key type, limits,
// and live allowance.
package main

import (
	"context"
	"fmt"
	"os"
	"sort"

	cs2sh "github.com/open-mesa/cs2sh-sdks/go"
)

func main() {
	if os.Getenv("CS2SH_API_KEY") == "" {
		fmt.Println("set CS2SH_API_KEY to run this example")
		return
	}
	client := cs2sh.New() // reads CS2SH_API_KEY

	acct, err := client.Account(context.Background())
	if err != nil {
		if cs2sh.IsNotFound(err) {
			fmt.Println("GET /v1/account is not deployed on this server yet")
			return
		}
		fmt.Println("error:", err)
		return
	}

	fmt.Printf("plan = %s\n", acct.Plan)
	fmt.Printf("key  = %s  expires_at=%s\n", acct.Key.Type, cs2sh.DerefOr(acct.Key.ExpiresAt, "-"))
	if rps := acct.Limits.RequestsPerSecond; rps != nil {
		fmt.Printf("requests_per_second = %g\n", *rps)
	} else {
		fmt.Println("requests_per_second = unlimited")
	}
	for _, name := range sortedKeys(acct.Limits.LiveRequestsPerMinute) {
		left := "-"
		if a, ok := acct.Live[name]; ok {
			left = fmt.Sprintf("%d left until %s", a.Remaining, a.ResetsAt)
		}
		fmt.Printf("  live %-24s %g/min  %s\n", name, acct.Limits.LiveRequestsPerMinute[name], left)
	}
	if d := acct.LiveDemo; d != nil {
		fmt.Printf("live demo allowance: %d of %d left, %g/min\n", d.Remaining, d.Limit, d.RequestsPerMinute)
	}
	fmt.Printf("%d endpoints listed\n", len(acct.Endpoints))
}

func sortedKeys(m map[string]float64) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}
