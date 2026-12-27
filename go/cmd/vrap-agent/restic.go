package main

import (
	"context"
	_ "embed"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

//go:embed embed/restic
var resticBinary []byte

//go:embed embed/licenses.txt
var licenses string

// restic menjalankan Restic. Rahasia lewat environment, bukan argumen, agar tidak terlihat di daftar proses.
func restic(c config, dir string, timeout time.Duration, args ...string) (string, error) {
	ctx, cancel := context.Background(), context.CancelFunc(func() {})
	if timeout > 0 {
		ctx, cancel = context.WithTimeout(ctx, timeout)
	}
	defer cancel()
	cmd := exec.CommandContext(ctx, resticPath(), append([]string{"--no-cache", "--cacert", filepath.Join(dataDir(), "server.crt")}, args...)...)
	cmd.Dir = dir
	cmd.Env = append(baseEnv(), "RESTIC_REPOSITORY="+c.Repo, "RESTIC_PASSWORD="+c.Key,
		"RESTIC_REST_USERNAME="+c.User, "RESTIC_REST_PASSWORD="+c.Password)
	var out, errs strings.Builder
	cmd.Stdout, cmd.Stderr = &out, &errs
	if err := cmd.Run(); err != nil {
		msg := strings.TrimSpace(errs.String())
		if strings.Contains(msg, "401") {
			return "", errors.New("the server refused this agent. Either its storage limit is reached, or a new enrollment file was made. Ask your VRAP administrator")
		}
		if len(msg) > 500 {
			msg = msg[len(msg)-500:]
		}
		return "", errors.New("restic " + args[0] + ": " + err.Error() + ": " + msg)
	}
	return out.String(), nil
}

func resticPath() string { return filepath.Join(programDir(), resticName) }

// installFiles menaruh program dan Restic, lalu membuat folder data yang hanya bisa dibaca administrator.
func installFiles(sqlService string) error {
	if err := os.MkdirAll(programDir(), 0o755); err != nil {
		return err
	}
	if err := secureDirs(sqlService); err != nil {
		return err
	}
	if err := os.WriteFile(resticPath(), resticBinary, 0o755); err != nil {
		return err
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	target := filepath.Join(programDir(), agentName)
	if a, err := os.Stat(self); err == nil {
		if b, err := os.Stat(target); err == nil && os.SameFile(a, b) {
			return nil // sudah dijalankan dari lokasi terpasang
		}
	}
	raw, err := os.ReadFile(self)
	if err != nil {
		return err
	}
	return os.WriteFile(target, raw, 0o755)
}
