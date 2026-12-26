"""Perintah rap-agent."""
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

from . import recover
from .agent import quote_ident
from .repo import agent_backup, restic
from .report import ts
from .util import die, exit_on_signals, lock, write_json, write_private

CONF = Path(os.environ.get("RAP_AGENT_CONF", "/etc/rap-agent"))
STATE = Path(os.environ.get("RAP_AGENT_STATE", "/var/lib/rap-agent"))
REMOTE = ("repo", "key", "user", "password")


def use_pgpass():
    if (CONF / "pgpass").exists():
        os.environ["PGPASSFILE"] = str(CONF / "pgpass")


def check_database(dsn, tables):
    """Pastikan semua tabel wajib bisa dibaca sebelum konfigurasi disimpan."""
    use_pgpass()
    sql = "".join(f"SELECT 1 FROM {quote_ident(t)} LIMIT 1;" for t in tables)
    r = subprocess.run(["psql", "-XAtqw", "-v", "ON_ERROR_STOP=1", dsn, "-c", sql], capture_output=True, text=True)
    if r.returncode:
        die(f"database tidak bisa dibaca: {r.stderr.strip()[-400:]}\n"
            f"Bila pengguna memakai sandi, isi {CONF}/pgpass dan pakai host=127.0.0.1 di --dsn.")


def load():
    try:
        cfg = json.loads((CONF / "agent.json").read_text())
    except FileNotFoundError:
        die("agent belum disiapkan; jalankan: sudo rap-agent setup --help")
    except PermissionError:
        die("butuh hak akses; jalankan dengan sudo")
    use_pgpass()
    return cfg, {k: cfg[k] for k in REMOTE} | {"cacert": CONF / "server.crt"}


def schedule(every, units=Path("/etc/systemd/system")):
    """Ganti jadwal bawaan (harian) lewat drop-in, supaya tidak tertimpa saat paket diperbarui."""
    d = units / "rap-agent.timer.d"
    d.mkdir(exist_ok=True)
    when = "*-*-* 01:00:00" if every == 24 else f"*-*-* 00/{every}:00:00"
    (d / "jadwal.conf").write_text(f"[Timer]\nOnCalendar=\nOnCalendar={when}\nRandomizedDelaySec={min(30, every * 5)}m\n")
    os.chmod(d, 0o755)
    os.chmod(d / "jadwal.conf", 0o644)


def cmd_setup(a):
    if (CONF / "agent.json").exists():
        die("agent sudah pernah disiapkan")
    if re.search(r"password\s*=|://[^/@]*:[^/@]*@", a.dsn):
        die(f"jangan taruh sandi di --dsn; simpan di {CONF}/pgpass (mode 0600)")
    files = Path(a.files).resolve()
    if not files.is_dir():
        die(f"folder tidak ada: {files}")
    try:
        e = json.loads(Path(a.enroll).read_text())
        if e["version"] != 1:
            die("versi file pendaftaran tidak didukung")
        if e.get("engine", "postgres") != "postgres":
            die("file pendaftaran ini untuk SQL Server; pakai rap-agent.exe di Windows")
        cfg = {k: e[k] for k in ("client", "tables", *REMOTE)} | {"dsn": a.dsn, "files_dir": str(files)}
        every = a.every_hours or int(e.get("every_hours", 24))
        if not 1 <= every <= 24:
            die("--every-hours harus 1 sampai 24")
        canary, content, cert = files / Path(e["canary"]["name"]).name, e["canary"]["content"], e["cacert"]
    except (OSError, ValueError, KeyError) as x:
        die(f"file pendaftaran tidak bisa dibaca: {x!r}")
    check_database(a.dsn, cfg["tables"])
    CONF.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_private(CONF / "server.crt", cert)
    r = restic(cfg["repo"], cfg["key"], "cat", "config", "--no-lock", check=False, user=cfg["user"],
               password=cfg["password"], cacert=CONF / "server.crt", timeout=90)
    if r.returncode:
        die("tidak bisa terhubung ke server: " + r.stderr[-400:])
    try:
        with open(canary, "x") as f:
            f.write(content)
    except FileExistsError:
        if canary.read_text(errors="replace") != content:
            die(f"{canary} sudah ada dan bukan file umpan")
    st = files.stat()  # pemilik sama dengan folder, supaya proses aplikasi yang terinfeksi ikut menyentuhnya
    if os.geteuid() == 0:
        os.chown(canary, st.st_uid, st.st_gid)
    write_json(CONF / "agent.json", cfg)
    if os.geteuid() == 0 and Path("/run/systemd/system").is_dir():
        schedule(every)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "restart", "rap-agent.timer"], check=True)
    print(f"Agent {cfg['client']} siap. File umpan: {canary} (jangan diubah atau dihapus).\n"
          f"Backup otomatis: {'tiap malam sekitar 01.00' if every == 24 else f'tiap {every} jam'}.\n"
          "Coba sekarang: sudo rap-agent backup")


def cmd_backup(a):
    cfg, remote = load()
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ.setdefault("TMPDIR", str(STATE))
    with lock(STATE / "backup.lock"):
        result = {"time": time.time(), "ok": False}
        try:
            result |= {"snapshot": agent_backup(cfg, remote), "ok": True}
        except Exception as e:
            result["error"] = str(e)[-600:]
        write_json(STATE / "last.json", result)
    if not result["ok"]:
        die("backup gagal: " + result["error"])
    print(f"Backup terkirim: {result['snapshot'][:8]}")


def cmd_status(a):
    cfg, _ = load()
    print(f"Klien : {cfg['client']}\nServer: {cfg['repo']}\nFolder: {cfg['files_dir']}")
    try:
        r = json.loads((STATE / "last.json").read_text())
    except FileNotFoundError:
        print("Backup terakhir: belum pernah")
        return
    print(f"Backup terakhir: {ts(r['time'])} {'BERHASIL ' + r['snapshot'][:8] if r['ok'] else 'GAGAL: ' + r['error']}")
    sys.exit(0 if r["ok"] else 1)


def cmd_restore(a):
    from contextlib import nullcontext
    if a.snapshot and not a.to:
        die("--to wajib diisi: folder baru untuk hasil pemulihan")
    if (a.owner or a.admin_dsn) and not a.database:
        die("--owner dan --admin-dsn hanya berlaku bersama --database")
    try:
        with recover.Enrolled(a.enroll) if a.enroll else nullcontext(load()[1]) as remote:
            if not a.snapshot:
                print("ID        DIBUAT\n" + "\n".join(recover.listing(remote) or ["(belum ada backup)"]))
                print("\nPakai ID titik pulih bersih dari dashboard atau `rap-server status`, belum tentu yang terbaru:\n"
                      "sudo rap-agent restore ID --to /srv/pulih --database NAMA_BARU")
                return
            recover.recover(remote, a.snapshot, a.to, a.database, a.owner, a.admin_dsn, lambda s: print(s, flush=True))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as e:
        die(f"pemulihan gagal: {e if str(e) else repr(e)}")
    print("Selesai. Data lama tidak disentuh. Periksa hasilnya, lalu arahkan aplikasi ke sana.")


def main():
    p = argparse.ArgumentParser(prog="rap-agent", description="Agent backup klien")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("setup", help="hubungkan mesin ini ke server")
    c.add_argument("--enroll", required=True, help="file dari rap-server add-client")
    c.add_argument("--dsn", required=True, help='contoh: "host=127.0.0.1 user=backup dbname=toko"')
    c.add_argument("--files", required=True, help="folder yang dicadangkan")
    c.add_argument("--every-hours", type=int, help="jarak antar backup, 1 sampai 24 (bawaan: ditentukan server)")
    s.add_parser("backup", help="jalankan backup sekarang")
    c = s.add_parser("restore", help="kembalikan backup ke folder dan database baru; tanpa ID: daftar backup")
    c.add_argument("snapshot", nargs="?", metavar="ID", help="ID titik pulih bersih")
    c.add_argument("--to", help="folder baru; tidak boleh sudah ada")
    c.add_argument("--database", help="nama database baru; tidak boleh sudah ada")
    c.add_argument("--owner", help="pengguna database pemilik hasilnya, biasanya pengguna aplikasi")
    c.add_argument("--admin-dsn", help="koneksi yang boleh membuat database (bawaan: pengguna postgres di mesin ini)")
    c.add_argument("--enroll", help="file pendaftaran, untuk mesin pengganti yang belum disiapkan")
    s.add_parser("status", help="hasil backup terakhir")
    a = p.parse_args()
    exit_on_signals()
    os.umask(0o077)
    globals()["cmd_" + a.cmd](a)
