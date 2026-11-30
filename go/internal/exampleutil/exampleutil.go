package exampleutil

import (
	"os"
	"path/filepath"
	"strconv"
)

// OutputPath redirects example files when the E2E harness sets an output dir.
func OutputPath(filename string) (string, error) {
	dir := os.Getenv("CS2SH_EXAMPLE_OUTPUT_DIR")
	if dir == "" {
		return filename, nil
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	return filepath.Join(dir, filename), nil
}

// WatchIterations returns the harness iteration cap, or zero for unbounded.
func WatchIterations() int {
	raw := os.Getenv("CS2SH_WATCH_ITERATIONS")
	if raw == "" {
		return 0
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n <= 0 {
		return 0
	}
	return n
}
