// rap-agent untuk Windows: backup SQL Server dan file, terenkripsi, ke server RAP.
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
	FilesDir string   `json:"files_dir"`
	Database string   `json:"database"`
	Instance string   `json:"instance"`
	SQLUser  string   `json:"sql_user,omitempty"`
	SQLPass  string   `json:"sql_password,omitempty"`
}

type enrollment struct {
	config
	Version    int    `json:"version"`
	Engine     string `json:"engine"`
	CACert     string `json:"cacert"`
	EveryHours int    `json:"every_hours"`
	Canary     struct{ Name, Content string }
}

type lastRun struct {
	Time     float64 `json:"time"`
	OK       bool    `json:"ok"`
	Snapshot string  `json:"snapshot,omitempty"`
	Error    string  `json:"error,omitempty"`
}

func main() {
	if err := dispatch(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "Kesalahan:", err)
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
	fmt.Printf("rap-agent %s\n\n"+
		"  rap-agent setup --enroll FILE --files FOLDER --database NAMA [--instance NAMA]\n"+
		"  rap-agent backup      jalankan backup sekarang\n"+
		"  rap-agent restore     daftar backup; tambahkan ID --to FOLDER_BARU --database NAMA_BARU untuk memulihkan\n"+
		"  rap-agent status      hasil backup terakhir\n"+
		"  rap-agent uninstall   hapus jadwal dan kunci dari mesin ini\n"+
		"  rap-agent licenses    lisensi komponen\n", version)
	if cmd != "" && cmd != "help" && cmd != "--help" {
		return fmt.Errorf("perintah tidak dikenal: %s", cmd)
	}
	return nil
}

func load() (c config, err error) {
	raw, err := os.ReadFile(filepath.Join(dataDir(), "agent.json"))
	if errors.Is(err, fs.ErrNotExist) {
		return c, errors.New("agent belum disiapkan; jalankan: rap-agent setup")
	}
	if errors.Is(err, fs.ErrPermission) {
		return c, errors.New("butuh hak akses; jalankan sebagai Administrator")
	}
	if err == nil {
		err = json.Unmarshal(raw, &c)
	}
	return c, err
}

func setup(args []string) error {
	f := flag.NewFlagSet("setup", flag.ContinueOnError)
	enroll := f.String("enroll", "", "file dari rap-server add-client")
	files := f.String("files", "", "folder yang dicadangkan")
	database := f.String("database", "", "database SQL Server")
	instance := f.String("instance", "", "nama instance, misalnya SQLEXPRESS (kosong = bawaan)")
	login := f.String("sql-login", "", "file dua baris (pengguna, sandi) bila tidak memakai login Windows")
	every := f.Int("every-hours", 0, "jarak antar backup dalam jam, 1 sampai 24 (bawaan: ditentukan server)")
	if err := f.Parse(args); err != nil {
		return err
	}
	if *enroll == "" || *files == "" || *database == "" || f.NArg() > 0 {
		return errors.New("--enroll, --files, dan --database wajib diisi")
	}
	if err := requireAdmin(); err != nil {
		return err
	}
	if _, err := os.Stat(filepath.Join(dataDir(), "agent.json")); err == nil {
		return errors.New("agent sudah pernah disiapkan")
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
		return errors.New("--every-hours harus 1 sampai 24")
	}
	c := e.config
	if c.FilesDir, err = filepath.Abs(*files); err != nil {
		return err
	}
	if st, err := os.Stat(c.FilesDir); err != nil || !st.IsDir() {
		return fmt.Errorf("folder tidak ada: %s", c.FilesDir)
	}
	if inside(c.FilesDir, dataDir()) || inside(dataDir(), c.FilesDir) {
		return errors.New("folder yang dicadangkan tidak boleh memuat folder agent")
	}
	c.Database, c.Instance = *database, *instance
	if err := readLogin(&c, *login); err != nil {
		return err
	}
	service, err := checkDatabase(c)
	if err != nil {
		return err
	}
	if err := installFiles(service); err != nil {
		return fmt.Errorf("memasang agent: %w", err)
	}
	if err := os.WriteFile(filepath.Join(dataDir(), "server.crt"), []byte(e.CACert), 0o600); err != nil {
		return err
	}
	if _, err := restic(c, "", 90*time.Second, "cat", "config", "--no-lock"); err != nil {
		return fmt.Errorf("tidak bisa terhubung ke server: %w", err)
	}
	canary := filepath.Join(c.FilesDir, filepath.Base(e.Canary.Name))
	if err := writeCanary(canary, e.Canary.Content); err != nil {
		return err
	}
	if err := writeJSON(filepath.Join(dataDir(), "agent.json"), c); err != nil {
		return err
	}
	if err := schedule(*every); err != nil {
		os.Remove(filepath.Join(dataDir(), "agent.json"))
		return fmt.Errorf("membuat jadwal: %w", err)
	}
	when := "tiap malam sekitar 01.00"
	if *every < 24 {
		when = fmt.Sprintf("tiap %d jam", *every)
	}
	fmt.Printf("Agent %s siap, terpasang di %s.\nFile umpan: %s (jangan diubah atau dihapus).\n"+
		"Backup berjalan otomatis %s. Coba sekarang: rap-agent backup\n", c.Client, programDir(), canary, when)
	return nil
}

func readEnrollment(path string) (e enrollment, err error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return e, fmt.Errorf("file pendaftaran tidak bisa dibaca: %w", err)
	}
	if err := json.Unmarshal(raw, &e); err != nil {
		return e, fmt.Errorf("file pendaftaran rusak: %w", err)
	}
	if e.Version != 1 || e.Engine != "mssql" {
		return e, errors.New("file pendaftaran ini bukan untuk SQL Server; daftarkan dengan: rap-server add-client NAMA --engine mssql")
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
		return errors.New("file --sql-login harus berisi dua baris: pengguna dan sandi")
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
			return fmt.Errorf("%s sudah ada dan bukan file umpan", path)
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
		return errors.New("backup lain masih berjalan")
	}
	defer unlock()
	r := lastRun{Time: float64(time.Now().Unix())}
	r.Snapshot, err = runBackup(c)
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
		return fmt.Errorf("backup gagal: %w", err)
	}
	fmt.Println("Backup terkirim:", r.Snapshot[:8])
	return nil
}

func runBackup(c config) (id string, err error) {
	stage := stagingDir()
	if err := clearDir(stage); err != nil { // sisa proses yang terputus
		return "", err
	}
	defer func() { err = errors.Join(err, clearDir(stage)) }()
	counts, err := dumpDatabase(c, filepath.Join(stage, "db.bak"))
	if err != nil {
		return "", fmt.Errorf("SQL Server: %w", err)
	}
	hashes := map[string]string{}
	if hashes["db.bak"], err = hashFile(filepath.Join(stage, "db.bak")); err != nil {
		return "", err
	}
	source, release, err := snapshotDir(c.FilesDir)
	if err != nil {
		return "", fmt.Errorf("snapshot VSS: %w", err)
	}
	err = copyTree(source, filepath.Join(stage, "files"), hashes)
	if err = errors.Join(err, release()); err != nil {
		return "", fmt.Errorf("menyalin file: %w", err)
	}
	err = writeJSON(filepath.Join(stage, "manifest.json"), map[string]any{
		"client": c.Client, "created": float64(time.Now().Unix()), "row_counts": counts, "sha256": hashes})
	if err != nil {
		return "", err
	}
	// Proses terputus atau penyerang bisa meninggalkan kunci yang memblokir semua backup berikutnya.
	// Aman dihapus: tiap repo hanya punya satu penulis, dan server membaca tanpa kunci.
	if _, err := restic(c, "", 0, "unlock", "--remove-all"); err != nil {
		return "", err
	}
	out, err := restic(c, stage, 0, "backup", "--json", "--host", c.Client, ".")
	if err != nil {
		return "", err
	}
	lines := strings.Split(strings.TrimSpace(out), "\n")
	var last struct {
		ID string `json:"snapshot_id"`
	}
	if err := json.Unmarshal([]byte(lines[len(lines)-1]), &last); err != nil || len(last.ID) < 8 {
		return "", fmt.Errorf("jawaban restic tidak dikenal: %.200s", lines[len(lines)-1])
	}
	return last.ID, nil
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

// copyTree menyalin file biasa dan mencatat hash dari byte yang disalin. Tautan tidak diikuti.
func copyTree(src, dst string, hashes map[string]string) error {
	return filepath.WalkDir(src, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, err := filepath.Rel(src, path)
		if err != nil {
			return err
		}
		to := filepath.Join(dst, rel)
		if d.IsDir() {
			return os.MkdirAll(to, 0o700)
		}
		if !d.Type().IsRegular() {
			return nil
		}
		in, err := os.Open(path)
		if err != nil {
			return err
		}
		defer in.Close()
		out, err := os.OpenFile(to, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
		if err != nil {
			return err
		}
		h := sha256.New()
		_, err = io.Copy(io.MultiWriter(out, h), in)
		hashes["files/"+filepath.ToSlash(rel)] = hex.EncodeToString(h.Sum(nil))
		return errors.Join(err, out.Close())
	})
}

func status() error {
	c, err := load()
	if err != nil {
		return err
	}
	fmt.Printf("Klien   : %s\nServer  : %s\nDatabase: %s\nFolder  : %s\n", c.Client, c.Repo, c.Database, c.FilesDir)
	raw, err := os.ReadFile(filepath.Join(dataDir(), "last.json"))
	if errors.Is(err, fs.ErrNotExist) {
		fmt.Println("Backup terakhir: belum pernah")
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
		return fmt.Errorf("backup terakhir %s GAGAL: %s", when, r.Error)
	}
	fmt.Printf("Backup terakhir: %s BERHASIL %s\n", when, r.Snapshot[:8])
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
	fmt.Printf("Jadwal dan kunci sudah dihapus. Backup di server tetap ada.\nHapus folder %s dan file umpan secara manual.\n", programDir())
	return nil
}
