// vrap-mssql berjalan DI DALAM sandbox lab: nyalakan SQL Server kosong, pulihkan .bak, periksa isinya.
// Keluarannya sama bentuknya dengan vrap/lab_inner.py.
package main

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/json"
	"fmt"
	"math"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	_ "github.com/microsoft/go-mssqldb"

	"vrap/mssql"
)

type check struct {
	Name   string `json:"name"`
	SQL    string `json:"sql"`
	Expect any    `json:"expect"`
	Lo     *int64 `json:"lo"`
	Hi     *int64 `json:"hi"`
}
type outcome struct {
	Name   string `json:"name"`
	Expect string `json:"expect"`
	Got    string `json:"got"`
	OK     bool   `json:"ok"`
}
type output struct {
	Steps  map[string]float64 `json:"steps"`
	Checks []outcome          `json:"checks"`
	Error  string             `json:"error,omitempty"`
}

const dataDir = "/var/opt/mssql"

func main() {
	out := output{Steps: map[string]float64{}, Checks: []outcome{}}
	if err := run(&out); err != nil {
		out.Error = clip(err.Error(), 800)
	}
	json.NewEncoder(os.Stdout).Encode(out)
}

func clip(s string, n int) string {
	if r := []rune(s); len(r) > n {
		return string(r[:n])
	}
	return s
}

func run(out *output) error {
	var policy struct {
		Checks []check `json:"checks"`
		PID    string  `json:"mssql_pid"`
	}
	raw, err := os.ReadFile("/policy.json")
	if err == nil {
		err = json.Unmarshal(raw, &policy)
	}
	if err != nil {
		return fmt.Errorf("policy: %w", err)
	}
	step := func(name string, fn func() error) error {
		t := time.Now()
		err := fn()
		out.Steps[name] = math.Round(time.Since(t).Seconds()*100) / 100
		if err != nil {
			return fmt.Errorf("%s: %w", name, err)
		}
		return nil
	}
	ctx := context.Background()
	password := "Aa1-" + rand.Text() // hanya hidup selama sandbox ini
	var db *sql.DB
	if err := step("start", func() (err error) { db, err = start(ctx, password, policy.PID); return }); err != nil {
		return err
	}
	defer db.Close()
	if err := step("restore", func() error {
		// Lokasi asli (misalnya D:\Data) diabaikan; semua file masuk folder sementara lab.
		return mssql.Restore(ctx, db, "restored", "/data/db.bak", func(n int, _ string) string {
			return filepath.Join(dataDir, "data", fmt.Sprintf("lab%d", n))
		})
	}); err != nil {
		return err
	}
	// Memeriksa semua halaman data dan indeks, bukan hanya tabel yang dihitung.
	if err := step("checkdb", func() error {
		_, err := db.ExecContext(ctx, "DBCC CHECKDB(restored) WITH NO_INFOMSGS, ALL_ERRORMSGS")
		return err
	}); err != nil {
		return err
	}
	// Koneksi baru: USE hilang setiap kali driver memakai ulang koneksi, jadi database ditentukan saat masuk.
	restored, err := open(password, "restored")
	if err != nil {
		return err
	}
	defer restored.Close()
	for _, c := range policy.Checks {
		out.Checks = append(out.Checks, runCheck(ctx, restored, c))
	}
	return nil
}

func open(password, database string) (*sql.DB, error) {
	u := url.URL{Scheme: "sqlserver", User: url.UserPassword("sa", password), Host: "127.0.0.1:1433",
		RawQuery: "encrypt=disable&dial+timeout=2&connection+timeout=0&database=" + database}
	return sql.Open("sqlserver", u.String())
}

func start(ctx context.Context, password, pid string) (*sql.DB, error) {
	log, err := os.Create("/tmp/sqlservr.log")
	if err != nil {
		return nil, err
	}
	cmd := exec.Command("/opt/mssql/bin/sqlservr")
	cmd.Env = append(os.Environ(), "ACCEPT_EULA=Y", "MSSQL_PID="+pid, "MSSQL_SA_PASSWORD="+password, "MSSQL_IP_ADDRESS=127.0.0.1")
	cmd.Stdout, cmd.Stderr = log, log
	if err := cmd.Start(); err != nil {
		return nil, err
	}
	died := make(chan error, 1)
	go func() { died <- cmd.Wait() }()
	db, err := open(password, "master")
	if err != nil {
		return nil, err
	}
	for deadline := time.Now().Add(3 * time.Minute); ; {
		// Port terbuka sebelum pemulihan database sistem selesai, jadi tunggu semuanya ONLINE.
		var pending int
		c, cancel := context.WithTimeout(ctx, 5*time.Second)
		err := db.QueryRowContext(c, "SELECT COUNT(*) FROM sys.databases WHERE state <> 0").Scan(&pending)
		cancel()
		if err == nil && pending == 0 {
			return db, nil
		}
		select {
		case <-died:
			tail, _ := os.ReadFile("/tmp/sqlservr.log")
			return nil, fmt.Errorf("SQL Server stopped: %s", tail[max(0, len(tail)-600):])
		case <-time.After(300 * time.Millisecond):
		}
		if time.Now().After(deadline) {
			return nil, fmt.Errorf("SQL Server was not ready within 3 minutes: %v", err)
		}
	}
}

func runCheck(ctx context.Context, db *sql.DB, c check) outcome {
	o := outcome{Name: c.Name, Expect: fmt.Sprint(c.Expect)}
	if f, ok := c.Expect.(float64); ok {
		o.Expect = strconv.FormatFloat(f, 'f', -1, 64)
	}
	var got sql.NullString
	if err := db.QueryRowContext(ctx, c.SQL).Scan(&got); err != nil {
		o.Got = "ERROR: " + clip(err.Error(), 300)
		return o
	}
	o.Got = strings.TrimSpace(got.String)
	if c.Lo != nil && c.Hi != nil {
		n, err := strconv.ParseInt(o.Got, 10, 64)
		o.OK = err == nil && *c.Lo <= n && n <= *c.Hi
	} else {
		o.OK = o.Got == o.Expect
	}
	return o
}
