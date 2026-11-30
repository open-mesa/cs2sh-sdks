package cs2sh

import (
	"context"
	"sync"
	"time"
)

// Test seams for the retry loop. They are unexported options defined in a
// _test.go file, so in-package tests (including the conformance runner) can
// replace the sleeper, clock, and jitter without any of it reaching the public
// API or the built package.

// withSleeper replaces the wait between retries.
func withSleeper(f func(ctx context.Context, d time.Duration) error) Option {
	return func(c *Client) { c.sleep = f }
}

// withClock replaces the clock used to resolve an HTTP-date Retry-After.
func withClock(f func() time.Time) Option {
	return func(c *Client) { c.now = f }
}

// withJitter replaces the full-jitter draw; it receives the window's upper
// bound and returns the delay.
func withJitter(f func(limit time.Duration) time.Duration) Option {
	return func(c *Client) { c.jitter = f }
}

// maxJitter always draws the top of the window, making backoff deterministic.
func maxJitter(limit time.Duration) time.Duration { return limit }

// sleepRecorder is a fake sleeper that records each requested delay and
// returns at once, honoring a cancelled context like the real one.
type sleepRecorder struct {
	mu     sync.Mutex
	delays []time.Duration
}

func (s *sleepRecorder) sleep(ctx context.Context, d time.Duration) error {
	s.mu.Lock()
	s.delays = append(s.delays, d)
	s.mu.Unlock()
	return ctx.Err()
}

func (s *sleepRecorder) Delays() []time.Duration {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]time.Duration(nil), s.delays...)
}
