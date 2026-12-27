package main

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"strings"
)

// Aturan yang sama dengan vrap/folders.py di agent Linux.
var defaultExclude = []string{".cache", "__pycache__", "node_modules", ".Trash*", "$RECYCLE.BIN", "System Volume Information", "Thumbs.db", "~$*"}

type folder struct {
	Name string `json:"name"`
	Path string `json:"path"`
}

type decoy struct {
	Name    string `json:"name"`
	Content string `json:"content"`
}

// list: bendera yang boleh diulang, misalnya --files A --files B.
type list []string

func (l *list) String() string     { return strings.Join(*l, ", ") }
func (l *list) Set(v string) error { *l = append(*l, v); return nil }

// sources: pengaturan sebelum 0.16 punya satu folder tanpa nama.
func (c config) sources() []folder {
	if len(c.Folders) == 0 {
		return []folder{{Path: c.FilesDir}}
	}
	return c.Folders
}

var unsafeName = regexp.MustCompile(`[^\pL\pN_.-]+`)

func label(dir string, taken []folder) string {
	base := strings.Trim(unsafeName.ReplaceAllString(filepath.Base(dir), "-"), "-.")
	if filepath.Dir(dir) == dir || base == "" { // seluruh disk: D:\ menjadi "D"
		if base = strings.Trim(unsafeName.ReplaceAllString(filepath.VolumeName(dir), ""), "-."); base == "" {
			base = "root"
		}
	}
	for n, name := 2, base; ; n++ {
		used := false
		for _, f := range taken {
			used = used || strings.EqualFold(f.Name, name)
		}
		if !used {
			return name
		}
		name = fmt.Sprintf("%s-%d", base, n)
	}
}

func excluded(rel string, patterns []string) bool {
	rel = strings.ToLower(filepath.ToSlash(rel))
	for _, p := range patterns {
		p = strings.ToLower(filepath.ToSlash(p))
		if strings.Contains(p, "/") {
			if rel == p || strings.HasSuffix(rel, "/"+p) {
				return true
			}
		} else if ok, _ := path.Match(p, path.Base(rel)); ok {
			return true
		}
	}
	return false
}

// chooseFolders menambahkan folder baru setelah diperiksa terhadap yang sudah ada.
func chooseFolders(paths []string, have []folder) ([]folder, error) {
	out := append([]folder{}, have...)
	for _, raw := range paths {
		p, err := filepath.Abs(raw)
		if err != nil {
			return nil, err
		}
		if real, err := filepath.EvalSymlinks(p); err == nil {
			p = real
		}
		if st, err := os.Stat(p); err != nil || !st.IsDir() {
			return nil, fmt.Errorf("folder does not exist: %s", p)
		}
		if inside(p, programDir()) || inside(programDir(), p) {
			return nil, fmt.Errorf("%s contains the agent's own files in %s; choose the folders inside it instead", p, programDir())
		}
		for _, f := range out {
			if inside(p, f.Path) || inside(f.Path, p) {
				return nil, fmt.Errorf("%s and %s overlap; one of them is enough", p, f.Path)
			}
		}
		out = append(out, folder{label(p, out), p})
	}
	return out, nil
}

func folderSize(dir string, exclude []string) (total int64) {
	filepath.WalkDir(dir, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			if d != nil && d.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		if rel, _ := filepath.Rel(dir, p); rel != "." && excluded(rel, exclude) {
			if d.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		if st, err := d.Info(); err == nil && d.Type().IsRegular() {
			total += st.Size()
		}
		return nil
	})
	return
}

func gb(n int64) string {
	if n >= 1e8 {
		return fmt.Sprintf("%.1f GB", float64(n)/1e9)
	}
	return fmt.Sprintf("%.1f MB", float64(n)/1e6)
}

func showFolders(c config) {
	for _, f := range c.sources() {
		fmt.Printf("Folder: %s  (%s)\n", f.Path, gb(folderSize(f.Path, c.Exclude)))
	}
	if len(c.Exclude) > 0 {
		fmt.Println("Left out:", strings.Join(c.Exclude, ", "))
	}
}

func placeDecoys(c config, dirs []folder) error {
	for _, f := range dirs {
		if err := writeCanary(filepath.Join(f.Path, filepath.Base(c.Decoy.Name)), c.Decoy.Content); err != nil {
			return err
		}
	}
	return nil
}

func changeFolders(args []string) error {
	f := flag.NewFlagSet("folders", flag.ContinueOnError)
	var add, remove, exclude, include list
	f.Var(&add, "add", "folder to add; repeat for more")
	f.Var(&remove, "remove", "folder to stop backing up; repeat for more")
	f.Var(&exclude, "exclude", "also leave out this name")
	f.Var(&include, "include", "stop leaving out this name")
	if err := f.Parse(args); err != nil {
		return err
	}
	if f.NArg() > 0 {
		return fmt.Errorf("unknown argument: %s", f.Arg(0))
	}
	c, err := load()
	if err != nil {
		return err
	}
	if len(add)+len(remove)+len(exclude)+len(include) == 0 {
		showFolders(c)
		return nil
	}
	if err := requireAdmin(); err != nil {
		return err
	}
	if c.Decoy.Name == "" {
		return errors.New("this agent was set up by an older version; run uninstall, make a new enrollment file, and run setup again")
	}
	keep := []folder{}
	for _, x := range c.Folders {
		gone := false
		for _, r := range remove {
			p, err := filepath.Abs(r)
			gone = gone || err == nil && samePath(p, x.Path)
		}
		if !gone {
			keep = append(keep, x)
		}
	}
	if len(keep)+len(remove) != len(c.Folders) {
		return errors.New("--remove needs a folder that is on the list; see: vrap-agent folders")
	}
	all, err := chooseFolders(add, keep)
	if err != nil {
		return err
	}
	if len(all) == 0 {
		return errors.New("at least one folder must stay")
	}
	left := []string{}
	for _, x := range c.Exclude {
		if !contains(include, x) {
			left = append(left, x)
		}
	}
	if len(left)+len(include) != len(c.Exclude) {
		return errors.New("--include needs a name that is left out now; see: vrap-agent folders")
	}
	for _, x := range exclude {
		if !contains(left, x) {
			left = append(left, x)
		}
	}
	if err := placeDecoys(c, all[len(keep):]); err != nil {
		return err
	}
	c.Folders, c.Exclude = all, left
	if err := writeJSON(filepath.Join(dataDir(), "agent.json"), c); err != nil {
		return err
	}
	showFolders(c)
	if len(remove) > 0 {
		fmt.Println("Files from a removed folder will look like missing files, so the next backup may be marked suspect. Accept it in the dashboard.\n" +
			"You can delete the decoy file in the removed folder.")
	}
	return nil
}

func contains(l []string, v string) bool {
	for _, x := range l {
		if x == v {
			return true
		}
	}
	return false
}

func samePath(a, b string) bool { return inside(a, b) && inside(b, a) }

// writeError memisahkan disk staging yang penuh (selalu menggagalkan) dari file klien yang tidak terbaca.
type writeError struct{ error }

type sink struct{ w io.Writer }

func (s sink) Write(p []byte) (int, error) {
	n, err := s.w.Write(p)
	if err != nil {
		err = writeError{err}
	}
	return n, err
}

// copyTree menyalin file biasa dan mencatat hash dari byte yang disalin. Tautan tidak diikuti.
// Yang tidak terbaca dilaporkan lewat hasilnya; bila strict, yang pertama langsung menggagalkan backup.
func copyTree(src, dst, prefix string, exclude []string, strict bool, hashes map[string]string) (left []string, err error) {
	type stamp struct {
		path string
		info fs.FileInfo
	}
	var dirs []stamp
	skip := func(rel string, err error) error {
		var w writeError
		if errors.Is(err, fs.ErrNotExist) {
			return nil // dihapus aplikasi saat sedang disalin
		}
		if strict || rel == "." || errors.As(err, &w) {
			return err
		}
		left = append(left, prefix+filepath.ToSlash(rel))
		return nil
	}
	err = filepath.WalkDir(src, func(p string, d fs.DirEntry, werr error) error {
		rel, err := filepath.Rel(src, p)
		if err != nil {
			return err
		}
		if werr != nil {
			if err := skip(rel, werr); err != nil {
				return err
			}
			if d != nil && d.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		if rel != "." && excluded(rel, exclude) {
			if d.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		to := filepath.Join(dst, rel)
		info, err := d.Info()
		if err != nil {
			return skip(rel, err)
		}
		if d.IsDir() {
			dirs = append(dirs, stamp{to, info})
			return os.MkdirAll(to, 0o700)
		}
		if !d.Type().IsRegular() {
			return nil
		}
		in, err := os.Open(p)
		if err != nil {
			return skip(rel, err)
		}
		defer in.Close()
		out, err := os.OpenFile(to, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
		if err != nil {
			return err
		}
		h := sha256.New()
		_, err = io.Copy(io.MultiWriter(sink{out}, h), in)
		if cerr := out.Close(); cerr != nil {
			err = errors.Join(err, writeError{cerr})
		}
		if err != nil {
			return errors.Join(skip(rel, err), os.Remove(to))
		}
		hashes["files/"+prefix+filepath.ToSlash(rel)] = hex.EncodeToString(h.Sum(nil))
		return os.Chtimes(to, info.ModTime(), info.ModTime())
	})
	for i := len(dirs) - 1; i >= 0 && err == nil; i-- { // terakhir, karena menyalin isinya mengubah waktu folder
		err = os.Chtimes(dirs[i].path, dirs[i].info.ModTime(), dirs[i].info.ModTime())
	}
	return left, err
}
