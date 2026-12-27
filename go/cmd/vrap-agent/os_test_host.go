//go:build !windows

// Pengganti fungsi Windows, supaya alur agent yang sama bisa diuji di Linux. Tidak ikut rilis.
package main

import (
	"context"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"syscall"
)

const (
	agentName  = "vrap-agent"
	resticName = "restic"
)

func programDir() string                           { return os.Getenv("VRAP_AGENT_TEST_DIR") }
func dataDir() string                              { return filepath.Join(programDir(), "data") }
func stagingDir() string                           { return filepath.Join(programDir(), "staging") }
func requireAdmin() error                          { return nil }
func baseEnv() []string                            { return []string{"PATH=/usr/bin", "HOME=" + dataDir(), "TMPDIR=" + dataDir()} }
func grantAccess(context.Context, config) error    { return nil }
func schedule(int) error                           { return nil }
func unschedule() error                            { return nil }
func sqlHost(instance string, _ url.Values) string { return instance }

func secureDirs(string) error {
	return errors.Join(os.MkdirAll(dataDir(), 0o700), os.MkdirAll(stagingDir(), 0o700))
}

func freeSpace(dir string) (int64, error) {
	var s syscall.Statfs_t
	err := syscall.Statfs(dir, &s)
	return int64(s.Bavail) * int64(s.Bsize), err
}

func secureTarget(string) error { return nil }

func snapshotDir(dir string) (string, func() error, error) {
	return dir, func() error { return nil }, nil
}

func lock(path string) (func(), error) {
	f, err := os.OpenFile(path, os.O_RDWR|os.O_CREATE, 0o600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		f.Close()
		return nil, err
	}
	return func() { f.Close() }, nil
}
