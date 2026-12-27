package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"

	"vrap/mssql"
)

var (
	snapshotID = regexp.MustCompile(`^[0-9a-f]{8,64}$`)
	newDBName  = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_.-]{0,99}$`) // dipakai juga sebagai nama file
)

// restore mengembalikan satu backup ke folder dan database BARU. Data yang sudah ada tidak pernah ditimpa.
func restore(args []string) error {
	id := ""
	if len(args) > 0 && !strings.HasPrefix(args[0], "-") {
		id, args = args[0], args[1:]
	}
	f := flag.NewFlagSet("restore", flag.ContinueOnError)
	to := f.String("to", "", "new folder; must not exist yet")
	database := f.String("database", "", "new database name; must not exist yet")
	enroll := f.String("enroll", "", "enrollment file, for a replacement machine that is not set up yet")
	instance := f.String("instance", "", "SQL Server instance name, together with --enroll")
	login := f.String("sql-login", "", "two-line file (user, password) when not using Windows login")
	if err := f.Parse(args); err != nil {
		return err
	}
	if f.NArg() > 0 {
		return fmt.Errorf("unknown argument: %s (put the ID right after restore)", f.Arg(0))
	}
	if err := requireAdmin(); err != nil {
		return err
	}
	c, err := restoreConfig(*enroll, *instance, *login)
	if err != nil {
		return err
	}
	if id == "" {
		return listBackups(c)
	}
	if !snapshotID.MatchString(id) {
		return errors.New("invalid backup ID; example: 757a9c88")
	}
	if *to == "" {
		return errors.New("--to is required: a new folder for the restored data")
	}
	target, err := filepath.Abs(*to)
	if err != nil {
		return err
	}
	if _, err := os.Lstat(target); err == nil {
		return fmt.Errorf("%s already exists; choose a new folder", target)
	}
	if st, err := os.Stat(filepath.Dir(target)); err != nil || !st.IsDir() {
		return fmt.Errorf("parent folder does not exist: %s", filepath.Dir(target))
	}
	var db *sql.DB
	if *database != "" { // diperiksa sebelum mengunduh
		if !newDBName.MatchString(*database) {
			return errors.New("database names may only use letters, digits, dots, underscores and hyphens")
		}
		if db, err = connect(c, "master"); err != nil {
			return err
		}
		defer db.Close()
		if err := canCreate(db, *database); err != nil {
			return err
		}
	}
	// Folder staging dipakai bersama backup, jadi keduanya tidak boleh berjalan bersamaan.
	unlock, err := lock(filepath.Join(dataDir(), "backup.lock"))
	if err != nil {
		return errors.New("a backup is running; try again when it has finished")
	}
	defer unlock()
	if err := os.Mkdir(target, 0o700); err != nil {
		return err
	}
	if err := secureTarget(target); err != nil {
		return errors.Join(err, os.Remove(target))
	}
	fmt.Println("Downloading backup", id, "...")
	if _, err := restic(c, "", 0, "restore", id, "--no-lock", "--target", target); err != nil {
		return errors.Join(fmt.Errorf("restore failed: %w", err), os.RemoveAll(target)) // dibuat oleh perintah ini
	}
	counts, files, err := checkManifest(target)
	if err != nil {
		return fmt.Errorf("%w\nThe result was left in %s and no database was created. Use another clean point if there is one", err, target)
	}
	fmt.Printf("Files   : %d files in %s, all matching the backup record\n", files, filepath.Join(target, "files"))
	bak := filepath.Join(target, "db.bak")
	_, noBak := os.Stat(bak)
	if noBak != nil && db != nil {
		return fmt.Errorf("this backup has no database; the files are in %s", target)
	}
	if noBak != nil {
		// hanya folder
	} else if db == nil {
		fmt.Printf("Database: not restored (add --database NEW_NAME); the backup is at %s\n", bak)
	} else {
		fmt.Println("Restoring database", *database, "...")
		if err := restoreDatabase(c, db, *database, bak, counts); err != nil {
			return fmt.Errorf("restoring the database failed: %w\nThe files and db.bak are still in %s", err, target)
		}
	}
	fmt.Println("Done. Existing data was not touched. Check the result, then point the application to it.")
	return nil
}

func restoreConfig(enroll, instance, login string) (c config, err error) {
	if enroll == "" {
		if instance != "" || login != "" {
			return c, errors.New("--instance and --sql-login only work together with --enroll")
		}
		return load()
	}
	if _, err := os.Stat(filepath.Join(dataDir(), "agent.json")); err == nil {
		return c, errors.New("the agent on this machine is already set up; run without --enroll")
	}
	e, err := readEnrollment(enroll)
	if err != nil {
		return c, err
	}
	c = e.config
	if e.Engine == "files" {
		if instance != "" || login != "" {
			return c, errors.New("this client has folders only; --instance and --sql-login do not apply")
		}
		if err := installFiles(""); err != nil {
			return c, fmt.Errorf("installing the agent: %w", err)
		}
		return c, os.WriteFile(filepath.Join(dataDir(), "server.crt"), []byte(e.CACert), 0o600)
	}
	c.Instance = instance
	if err := readLogin(&c, login); err != nil {
		return c, err
	}
	db, err := connect(c, "master")
	if err != nil {
		return c, err
	}
	defer db.Close()
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	service, err := sqlService(ctx, db)
	if err != nil {
		return c, err
	}
	if err := installFiles(service); err != nil {
		return c, fmt.Errorf("installing the agent: %w", err)
	}
	return c, os.WriteFile(filepath.Join(dataDir(), "server.crt"), []byte(e.CACert), 0o600)
}

func listBackups(c config) error {
	out, err := restic(c, "", 2*time.Minute, "snapshots", "--json", "--no-lock")
	if err != nil {
		return err
	}
	var list []struct {
		Time time.Time `json:"time"`
		ID   string    `json:"id"`
	}
	if err := json.Unmarshal([]byte(out), &list); err != nil {
		return err
	}
	sort.Slice(list, func(i, j int) bool { return list[i].Time.Before(list[j].Time) })
	fmt.Println("ID        CREATED")
	for _, s := range list {
		fmt.Printf("%.8s  %s\n", s.ID, s.Time.UTC().Format("2006-01-02 15:04:05 UTC"))
	}
	if len(list) == 0 {
		fmt.Println("(no backups yet)")
	}
	fmt.Print("\nUse the clean recovery point ID from the dashboard or `vrap-server status`; it is not always the latest:\n" +
		"vrap-agent restore ID --to D:\\Restored\nWith SQL Server, add --database NEW_NAME.\n")
	return nil
}

// checkManifest mencocokkan hasil unduhan dengan catatan yang dibuat saat backup.
func checkManifest(root string) (counts map[string][2]int64, files int, err error) {
	var m struct {
		Counts map[string][2]int64 `json:"row_counts"`
		Hashes map[string]string   `json:"sha256"`
	}
	raw, err := os.ReadFile(filepath.Join(root, "manifest.json"))
	if err == nil {
		err = json.Unmarshal(raw, &m)
	}
	if err != nil {
		return nil, 0, fmt.Errorf("invalid manifest: %w", err)
	}
	var bad []string
	err = filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil || !d.Type().IsRegular() {
			return err
		}
		rel, err := filepath.Rel(root, path)
		if err != nil {
			return err
		}
		if rel = filepath.ToSlash(rel); rel == "manifest.json" {
			return nil
		}
		h, err := hashFile(path)
		if err != nil {
			return err
		}
		if m.Hashes[rel] != h {
			bad = append(bad, rel)
		}
		delete(m.Hashes, rel)
		if strings.HasPrefix(rel, "files/") {
			files++
		}
		return nil
	})
	if err != nil {
		return nil, 0, err
	}
	for rel := range m.Hashes {
		bad = append(bad, rel)
	}
	if len(bad) > 0 {
		sort.Strings(bad)
		return nil, 0, fmt.Errorf("%d files do not match the backup record, for example: %s", len(bad), bad[0])
	}
	return m.Counts, files, nil
}

func canCreate(db *sql.DB, name string) error {
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	var exists, allowed bool
	err := db.QueryRowContext(ctx, "SELECT CAST(CASE WHEN DB_ID(@p1) IS NULL THEN 0 ELSE 1 END AS bit), "+
		"CAST(CASE WHEN IS_SRVROLEMEMBER('sysadmin') = 1 THEN 1 ELSE 0 END AS bit)", name).Scan(&exists, &allowed)
	if err != nil {
		return fmt.Errorf("cannot sign in to SQL Server: %w", err)
	}
	if exists {
		return fmt.Errorf("database %s already exists; choose a new name", name)
	}
	if !allowed {
		return errors.New("SQL Server sysadmin is required; run this with a Windows account that is a sysadmin")
	}
	return nil
}

func restoreDatabase(c config, db *sql.DB, name, bak string, counts map[string][2]int64) (err error) {
	ctx := context.Background()
	// Layanan SQL Server hanya boleh membaca folder staging, bukan folder hasil.
	stage := stagingDir()
	if err := clearDir(stage); err != nil {
		return err
	}
	defer func() { err = errors.Join(err, clearDir(stage)) }()
	copied := filepath.Join(stage, "restore.bak")
	if err := copyFile(bak, copied); err != nil {
		return err
	}
	var data, log string
	if err := db.QueryRowContext(ctx, "SELECT CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS nvarchar(4000)), "+
		"CAST(SERVERPROPERTY('InstanceDefaultLogPath') AS nvarchar(4000))").Scan(&data, &log); err != nil {
		return err
	}
	// Database ini belum ada saat diperiksa, jadi yang tersisa bila gagal pasti buatan perintah ini.
	defer func() {
		if err != nil {
			_, derr := db.ExecContext(ctx, "IF DB_ID("+mssql.Literal(name)+") IS NOT NULL DROP DATABASE "+mssql.Quote1(name))
			err = errors.Join(err, derr)
		}
	}()
	if err := mssql.Restore(ctx, db, name, copied, func(n int, kind string) string {
		if kind == "L" {
			return fmt.Sprintf("%s%s_%d.ldf", log, name, n)
		}
		return fmt.Sprintf("%s%s_%d.mdf", data, name, n)
	}); err != nil {
		return err
	}
	if _, err := db.ExecContext(ctx, "DBCC CHECKDB("+mssql.Quote1(name)+") WITH NO_INFOMSGS, ALL_ERRORMSGS"); err != nil {
		return err
	}
	var got []string
	for t, want := range counts {
		var n int64
		if err := db.QueryRowContext(ctx, "SELECT COUNT_BIG(*) FROM "+mssql.Quote1(name)+"."+tableIn(t)).Scan(&n); err != nil {
			return err
		}
		if n < want[0] || n > want[1] {
			return fmt.Errorf("table %s has %d rows, expected %d to %d", t, n, want[0], want[1])
		}
		got = append(got, fmt.Sprintf("%s %d rows", t, n))
	}
	sort.Strings(got)
	fmt.Printf("Database: %s, %s\n", name, strings.Join(got, ", "))
	return nil
}

// tableIn: tanpa skema, nama tiga bagian ditulis database..tabel.
func tableIn(table string) string {
	if strings.Contains(table, ".") {
		return mssql.Quote(table)
	}
	return "." + mssql.Quote1(table)
}
