"""Sisi klien: kembalikan satu backup ke folder dan database BARU. Data yang sudah ada tidak pernah ditimpa."""
import json, os, re, shutil, subprocess, tempfile
from pathlib import Path

from .agent import quote_ident, sha256
from .repo import restic
from .report import ts


def listing(remote):
    auth = {k: remote[k] for k in ("user", "password", "cacert")}
    from datetime import datetime
    out = []
    for s in json.loads(restic(remote["repo"], remote["key"], "snapshots", "--json", "--no-lock", timeout=120, **auth).stdout) or []:
        t = re.sub(r"(\.\d{1,6})\d*", r"\1", s["time"]).replace("Z", "+00:00")  # Python 3.10 hanya menerima mikrodetik
        t = re.sub(r"\.(\d+)", lambda m: "." + m[1].ljust(6, "0"), t)
        out.append((datetime.fromisoformat(t).timestamp(), s["id"][:8]))
    return [f"{i}  {ts(t)}" for t, i in sorted(out)]


def check_manifest(root):
    """Cocokkan hasil unduhan dengan catatan saat backup dibuat. Mengembalikan (jumlah baris, daftar masalah)."""
    try:
        m = json.loads((root / "manifest.json").read_text())
        want, counts = dict(m["sha256"]), dict(m["row_counts"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {}, [f"manifest tidak valid: {e!r}"]
    got = {str(p.relative_to(root)): sha256(p) for p in root.rglob("*")
           if p.is_file() and not p.is_symlink() and p != root / "manifest.json"}
    return counts, sorted(k for k in want.keys() | got.keys() if want.get(k) != got.get(k))


class Database:
    """Membuat database baru sebagai pengguna postgres (bawaan bila dijalankan dengan sudo) atau lewat --admin-dsn."""

    def __init__(self, name, owner, dsn):
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,62}", name):
            raise ValueError("nama database hanya boleh huruf, angka, titik, garis bawah, dan tanda hubung")
        if dsn and "://" in dsn:
            raise ValueError('tulis --admin-dsn seperti "host=127.0.0.1 user=postgres"')
        self.name, self.owner, self.dsn = name, owner, dsn or ""
        self.env = dict(os.environ)
        self.run = []
        if not dsn and os.geteuid() == 0:
            self.run = ["runuser", "-u", "postgres", "--"]
            self.env.pop("PGPASSFILE", None)  # milik root, tidak terbaca oleh postgres
        if self.sql("SELECT 1 FROM pg_database WHERE datname = " + self.literal(name)):
            raise ValueError(f"database {name} sudah ada; pilih nama baru")
        if owner and not self.sql("SELECT 1 FROM pg_roles WHERE rolname = " + self.literal(owner)):
            raise ValueError(f"pengguna database {owner} tidak ada; buat dulu, atau pilih --owner lain")

    @staticmethod
    def literal(s):
        return "'" + s.replace("'", "''") + "'"

    def sql(self, q, db="postgres"):
        r = subprocess.run([*self.run, "psql", "-XAtqw", "-v", "ON_ERROR_STOP=1", "-d", f"{self.dsn} dbname={db}", "-c", q],
                           env=self.env, cwd="/", capture_output=True, text=True)
        if r.returncode:
            raise ValueError("PostgreSQL: " + r.stderr.strip()[-400:])
        return r.stdout.strip()

    def restore(self, dump, counts):
        name = '"' + self.name + '"'
        self.sql(f"CREATE DATABASE {name} TEMPLATE template0" + (f" OWNER {quote_ident(self.owner)}" if self.owner else ""))
        try:
            with open(dump, "rb") as f:  # lewat stdin: folder hasil hanya bisa dibaca root
                r = subprocess.run([*self.run, "pg_restore", "--exit-on-error", "--no-owner", "--no-acl", "-w",
                                    *([f"--role={self.owner}"] if self.owner else []), "-d", f"{self.dsn} dbname={self.name}"],
                                   stdin=f, env=self.env, cwd="/", stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if r.returncode:
                hint = "\nPostgreSQL di mesin ini lebih lama dari asal backup; pasang versi yang sama atau lebih baru." \
                    if "unsupported version" in r.stderr else ""
                raise ValueError("pg_restore: " + r.stderr.strip()[-600:] + hint)
            for t, n in counts.items():
                got = self.sql(f"SELECT count(*) FROM {quote_ident(t)}", self.name)
                if got != str(n):
                    raise ValueError(f"tabel {t} berisi {got} baris, seharusnya {n}")
        except BaseException:
            self.sql(f"DROP DATABASE IF EXISTS {name}")  # dibuat oleh perintah ini, jadi aman dihapus
            raise


def recover(remote, snapshot, target, database=None, owner=None, admin_dsn=None, say=print):
    if not re.fullmatch(r"[0-9a-f]{8,64}", snapshot):
        raise ValueError("ID backup tidak valid; contoh: 757a9c88")
    target = Path(os.path.abspath(target))
    if target.exists() or target.is_symlink():
        raise ValueError(f"{target} sudah ada; pilih folder baru")
    if not target.parent.is_dir():
        raise ValueError(f"folder induk tidak ada: {target.parent}")
    db = Database(database, owner, admin_dsn) if database else None  # diperiksa sebelum mengunduh
    target.mkdir(mode=0o700)
    try:
        say(f"Mengunduh backup {snapshot} ...")
        restic(remote["repo"], remote["key"], "restore", snapshot, "--no-lock", "--target", str(target),
               **{k: remote[k] for k in ("user", "password", "cacert")})
    except BaseException:
        shutil.rmtree(target)  # dibuat oleh perintah ini; jangan tinggalkan data setengah jadi
        raise
    os.chmod(target, 0o700)
    counts, bad = check_manifest(target)
    if bad:
        raise ValueError(f"{len(bad)} file tidak cocok dengan catatan backup, contoh: {bad[0]}\n"
                         f"Hasilnya dibiarkan di {target}, dan database tidak dibuat. Pakai titik bersih lain bila ada.")
    files = sum(p.is_file() for p in (target / "files").rglob("*"))
    say(f"File    : {files} file di {target / 'files'}, semuanya cocok dengan catatan backup")
    if db:
        say(f"Memulihkan database {database} ...")
        db.restore(target / "db.dump", counts)
        say(f"Database: {database}, " + ", ".join(f"{t} {n} baris" for t, n in counts.items()))
    else:
        say(f"Database: belum dipulihkan (tambahkan --database NAMA_BARU); dump ada di {target / 'db.dump'}")


class Enrolled:
    """Koneksi dari file pendaftaran, untuk mesin pengganti yang belum disiapkan."""

    def __init__(self, path):
        e = json.loads(Path(path).read_text())
        if e["version"] != 1 or e.get("engine", "postgres") != "postgres":
            raise ValueError("file pendaftaran ini bukan untuk klien PostgreSQL")
        self.remote = {k: e[k] for k in ("repo", "key", "user", "password")}
        self.cert = e["cacert"]

    def __enter__(self):
        self.file = tempfile.NamedTemporaryFile("w", suffix=".crt")
        self.file.write(self.cert)
        self.file.flush()
        return self.remote | {"cacert": self.file.name}

    def __exit__(self, *_):
        self.file.close()
