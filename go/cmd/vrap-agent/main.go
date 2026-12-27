// vrap-agent untuk Windows: backup folder, dan SQL Server bila ada, terenkripsi, ke server VRAP.
// Hanya membaca data klien. Tidak ada remote shell dan tidak ada perintah hapus backup.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"time"
)

var version = "dev"

type config struct {
	Client   string   `json:"client"`
	Tables   []string `json:"tables"`
	Repo     string   `json:"repo"`
	Key      string   `json:"key"`
	User     string   `json:"user"`
	Password string   `json:"password"`
	FilesDir string   `json:"files_dir,omitempty"` // sebelum 0.16: satu folder tanpa nama
	Folders  []folder `json:"folders,omitempty"`
	Exclude  []string `json:"exclude,omitempty"`
	Decoy    decoy    `json:"decoy"`
	Database string   `json:"database,omitempty"`
	Instance string   `json:"instance,omitempty"`
	SQLUser  string   `json:"sql_user,omitempty"`
	SQLPass  string   `json:"sql_password,omitempty"`
}

type enrollment struct {
	config
	Version    int    `json:"version"`
	Engine     string `json:"engine"`
	CACert     string `json:"cacert"`
	EveryHours int    `json:"every_hours"`
	Canary     decoy  `json:"canary"`
}

type lastRun struct {
	Time     float64  `json:"time"`
	OK       bool     `json:"ok"`
	Snapshot string   `json:"snapshot,omitempty"`
	Error    string   `json:"error,omitempty"`
	Skipped  int      `json:"skipped,omitempty"`
	Missed   []string `json:"missed,omitempty"`
}

func main() {
	if err := dispatch(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "Error:", err)
		os.Exit(1)
	}
}

func dispatch(args []string) error {
	cmd := ""
	if len(args) > 0 {
		cmd = args[0]
	}
	switch cmd {
	case "setup":
		return setup(args[1:])
	case "backup":
		return backup()
	case "folders":
		return changeFolders(args[1:])
	case "restore":
		return restore(args[1:])
	case "status":
		return status()
	case "uninstall":
		return uninstall()
	case "licenses":
		fmt.Print(licenses)
		return nil
	}
	fmt.Printf("vrap-agent %s\n\n"+
		"  vrap-agent setup --enroll FILE --files FOLDER [--files FOLDER ...]\n"+
		"                         with SQL Server also: --database NAME [--instance NAME]\n"+
		"  vrap-agent backup      run a backup now\n"+
		"  vrap-agent folders     show or change what is backed up: --add, --remove, --exclude, --include\n"+
		"  vrap-agent restore     list backups; add ID --to NEW_FOLDER to restore\n"+
		"  vrap-agent status      result of the last backup\n"+
		"  vrap-agent uninstall   remove the schedule and keys from this machine\n"+
		"  vrap-agent licenses    component licenses\n", version)
	if cmd != "" && cmd != "help" && cmd != "--help" {
		return fmt.Errorf("unknown command: %s", cmd)
	}
	return nil
}

func load() (c config, err error) {
	raw, err := os.ReadFile(filepath.Join(dataDir(), "agent.json"))
	if errors.Is(err, fs.ErrNotExist) {
		return c, errors.New("the agent is not set up yet; run: vrap-agent setup")
	}
	if errors.Is(err, fs.ErrPermission) {
		return c, errors.New("permission denied; run as Administrator")
	}
	if err == nil {
		err = json.Unmarshal(raw, &c)
	}
	return c, err
}

func setup(args []string) error {
	f := flag.NewFlagSet("setup", flag.ContinueOnError)
	enroll := f.String("enroll", "", "file from vrap-server add-client")
	var files, exclude list
	f.Var(&files, "files", "folder to back up; repeat for more folders")
	f.Var(&exclude, "exclude", "leave out files or folders with this name, for example *.iso; repeat for more")
	everything := f.Bool("no-default-excludes", false, "also back up caches and trash")
	database := f.String("database", "", "SQL Server database")
	instance := f.String("instance", "", "instance name, for example SQLEXPRESS (empty = default)")
	login := f.String("sql-login", "", "two-line file (user, password) when not using Windows login")
	every := f.Int("every-hours", 0, "hours between backups, 1 to 24 (default: set by the server)")
	if err := f.Parse(args); err != nil {
		return err
	}
	if f.NArg() > 0 {
		return fmt.Errorf("unknown argument: %s (use --files again for each folder, and quotes around names with spaces)", f.Arg(0))
	}
	if *enroll == "" || len(files) == 0 {
		return errors.New("--enroll and --files are required")
	}
	if err := requireAdmin(); err != nil {
		return err
	}
	if _, err := os.Stat(filepath.Join(dataDir(), "agent.json")); err == nil {
		return errors.New("the agent is already set up; change folders with: vrap-agent folders")
	}
	e, err := readEnrollment(*enroll)
	if err != nil {
		return err
	}
	if *every == 0 {
		*every = e.EveryHours
	}
	if *every == 0 { // file pendaftaran dari server lama
		*every = 24
	}
	if *every < 1 || *every > 24 {
		return errors.New("--every-hours must be 1 to 24")
	}
	if e.Engine == "mssql" && *database == "" {
		return errors.New("this client was registered with SQL Server; add --database")
	}
	if e.Engine != "mssql" && *database+*instance+*login != "" {
		return errors.New("this client was registered for folders only; register it with SQL Server to back up a database")
	}
	c := e.config
	c.Decoy = e.Canary
	if c.Folders, err = chooseFolders(files, nil); err != nil {
		return err
	}
	if e.Engine != "mssql" && !*everything { // folder aplikasi yang punya database disalin utuh
		c.Exclude = append(c.Exclude, defaultExclude...)
	}
	c.Exclude = append(c.Exclude, exclude...)
	service := ""
	if *database != "" {
		c.Database, c.Instance = *database, *instance
		if err := readLogin(&c, *login); err != nil {
			return err
		}
		if service, err = checkDatabase(c); err != nil {
			return err
		}
	}
	if err := installFiles(service); err != nil {
		return fmt.Errorf("installing the agent: %w", err)
	}
	if err := os.WriteFile(filepath.Join(dataDir(), "server.crt"), []byte(e.CACert), 0o600); err != nil {
		return err
	}
	if _, err := restic(c, "", 90*time.Second, "cat", "config", "--no-lock"); err != nil {
		return fmt.Errorf("cannot connect to the server: %w", err)
	}
	if err := placeDecoys(c, c.Folders); err != nil {
		return err
	}
	if err := writeJSON(filepath.Join(dataDir(), "agent.json"), c); err != nil {
		return err
	}
	if err := schedule(*every); err != nil {
		os.Remove(filepath.Join(dataDir(), "agent.json"))
		return fmt.Errorf("creating the schedule: %w", err)
	}
	when := "every night around 01:00"
	if *every < 24 {
		when = fmt.Sprintf("every %d hour(s)", *every)
	}
	fmt.Printf("Agent %s ready, installed in %s.\n", c.Client, programDir())
	showFolders(c)
	fmt.Printf("Decoy file in each folder: %s (do not change or delete it).\nAutomatic backups: %s. Try it now: vrap-agent backup\n", filepath.Base(c.Decoy.Name), when)
	return nil
}

func readEnrollment(path string) (e enrollment, err error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return e, fmt.Errorf("cannot read the enrollment file: %w", err)
	}
	if err := json.Unmarshal(raw, &e); err != nil {
		return e, fmt.Errorf("damaged enrollment file: %w", err)
	}
	if e.Version != 1 || e.Engine != "mssql" && e.Engine != "files" {
		return e, errors.New("this enrollment file is for PostgreSQL on Linux; for Windows add the client as folders only, or with SQL Server")
	}
	return e, nil
}

func readLogin(c *config, path string) error {
	if path == "" {
		return nil
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	u, p, ok := strings.Cut(strings.TrimSpace(strings.ReplaceAll(string(raw), "\r", "")), "\n")
	if !ok {
		return errors.New("the --sql-login file needs two lines: user and password")
	}
	c.SQLUser, c.SQLPass = u, p
	return nil
}

func inside(child, parent string) bool {
	rel, err := filepath.Rel(parent, child)
	return err == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator))
}

func writeCanary(path, content string) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if errors.Is(err, fs.ErrExist) {
		old, err := os.ReadFile(path)
		if err != nil || string(old) != content {
			return fmt.Errorf("%s already exists and is not the decoy file", path)
		}
		return nil
	}
	if err != nil {
		return err
	}
	_, err = f.WriteString(content)
	return errors.Join(err, f.Close())
}

func writeJSON(path string, v any) error {
	raw, err := json.MarshalIndent(v, "", " ")
	if err != nil {
		return err
	}
	if err := os.WriteFile(path+".tmp", raw, 0o600); err != nil {
		return err
	}
	return os.Rename(path+".tmp", path)
}

func backup() error {
	c, err := load()
	if err != nil {
		return err
	}
	unlock, err := lock(filepath.Join(dataDir(), "backup.lock"))
	if err != nil {
		return errors.New("another backup is still running")
	}
	defer unlock()
	r := lastRun{Time: float64(time.Now().Unix())}
	var left []string
	r.Snapshot, left, err = runBackup(c)
	r.Skipped, r.Missed = len(left), left[:min(len(left), 20)]
	if r.OK = err == nil; !r.OK {
		r.Error = err.Error()
		if len(r.Error) > 600 {
			r.Error = strings.ToValidUTF8(r.Error[len(r.Error)-600:], "")
		}
	}
	if werr := writeJSON(filepath.Join(dataDir(), "last.json"), r); err == nil {
		err = werr
	}
	if err != nil {
		return fmt.Errorf("backup failed: %w", err)
	}
	fmt.Println("Backup sent:", r.Snapshot[:8])
	tellSkipped(r)
	return nil
}

func tellSkipped(r lastRun) {
	if r.Skipped > 0 {
		fmt.Printf("WARNING: %d files could not be read and are NOT in this backup, for example:\n  %s\n", r.Skipped, strings.Join(r.Missed[:min(len(r.Missed), 5)], "\n  "))
	}
}

func runBackup(c config) (id string, left []string, err error) {
	stage := stagingDir()
	if err := clearDir(stage); err != nil { // sisa proses yang terputus
		return "", nil, err
	}
	defer func() { err = errors.Join(err, clearDir(stage)) }()
	var need int64
	for _, f := range c.sources() {
		need += folderSize(f.Path, c.Exclude)
	}
	if free, ferr := freeSpace(stage); ferr == nil && float64(need)*1.05 > float64(free) {
		return "", nil, fmt.Errorf("not enough free space for the temporary copy: %s needed, %s free in %s", gb(need), gb(free), stage)
	}
	counts, hashes := map[string][2]int64{}, map[string]string{}
	if c.Database != "" {
		if counts, err = dumpDatabase(c, filepath.Join(stage, "db.bak")); err != nil {
			return "", nil, fmt.Errorf("SQL Server: %w", err)
		}
		if hashes["db.bak"], err = hashFile(filepath.Join(stage, "db.bak")); err != nil {
			return "", nil, err
		}
	}
	for _, f := range c.sources() {
		prefix := ""
		if f.Name != "" {
			prefix = f.Name + "/"
		}
		source, release, err := snapshotDir(f.Path)
		if err != nil {
			return "", nil, fmt.Errorf("VSS snapshot of %s: %w", f.Path, err)
		}
		// Bersama database, satu file yang tidak terbaca bisa merusak aplikasinya, jadi backup digagalkan.
		missed, err := copyTree(source, filepath.Join(stage, "files", f.Name), prefix, c.Exclude, c.Database != "", hashes)
		if err = errors.Join(err, release()); err != nil {
			return "", nil, fmt.Errorf("copying %s: %w", f.Path, err)
		}
		left = append(left, missed...)
	}
	err = writeJSON(filepath.Join(stage, "manifest.json"), map[string]any{
		"client": c.Client, "created": float64(time.Now().Unix()), "row_counts": counts, "sha256": hashes, "skipped": append([]string{}, left[:min(len(left), 1000)]...)})
	if err != nil {
		return "", nil, err
	}
	// Proses terputus atau penyerang bisa meninggalkan kunci yang memblokir semua backup berikutnya.
	// Aman dihapus: tiap repo hanya punya satu penulis, dan server membaca tanpa kunci.
	if _, err := restic(c, "", 0, "unlock", "--remove-all"); err != nil {
		return "", nil, err
	}
	out, err := restic(c, stage, 0, "backup", "--json", "--host", c.Client, ".")
	if err != nil {
		return "", nil, err
	}
	lines := strings.Split(strings.TrimSpace(out), "\n")
	var last struct {
		ID string `json:"snapshot_id"`
	}
	if err := json.Unmarshal([]byte(lines[len(lines)-1]), &last); err != nil || len(last.ID) < 8 {
		return "", nil, fmt.Errorf("unknown restic response: %.200s", lines[len(lines)-1])
	}
	return last.ID, left, nil
}

func clearDir(dir string) error {
	// Foldernya dipertahankan karena izin tulis untuk SQL Server menempel di sana.
	entries, err := os.ReadDir(dir)
	for _, e := range entries {
		err = errors.Join(err, os.RemoveAll(filepath.Join(dir, e.Name())))
	}
	return err
}

func hashFile(path string) (string, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	_, err = io.Copy(h, f)
	return hex.EncodeToString(h.Sum(nil)), err
}

func copyFile(src, dst string) error {
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()
	out, err := os.OpenFile(dst, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		return err
	}
	_, err = io.Copy(out, in)
	return errors.Join(err, out.Close())
}

func status() error {
	c, err := load()
	if err != nil {
		return err
	}
	fmt.Printf("Client: %s\nServer: %s\n", c.Client, c.Repo)
	if c.Database != "" {
		fmt.Println("Database:", c.Database)
	}
	showFolders(c)
	raw, err := os.ReadFile(filepath.Join(dataDir(), "last.json"))
	if errors.Is(err, fs.ErrNotExist) {
		fmt.Println("Last backup: never")
		return nil
	}
	var r lastRun
	if err == nil {
		err = json.Unmarshal(raw, &r)
	}
	if err != nil {
		return err
	}
	when := time.Unix(int64(r.Time), 0).UTC().Format("2006-01-02 15:04:05 UTC")
	if !r.OK {
		return fmt.Errorf("last backup %s FAILED: %s", when, r.Error)
	}
	fmt.Printf("Last backup: %s OK %s\n", when, r.Snapshot[:8])
	tellSkipped(r)
	return nil
}

func uninstall() error {
	if err := requireAdmin(); err != nil {
		return err
	}
	if err := unschedule(); err != nil {
		return err
	}
	if err := os.RemoveAll(dataDir()); err != nil {
		return err
	}
	fmt.Printf("The schedule and keys were removed. Backups on the server were kept.\nDelete the folder %s and the decoy files yourself.\n", programDir())
	return nil
}
