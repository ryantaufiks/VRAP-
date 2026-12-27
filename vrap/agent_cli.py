"""Perintah vrap-agent."""
import argparse, json, os, re, subprocess, sys, time
from pathlib import Path

from . import folders, recover
from .agent import gb, quote_ident, sources
from .repo import agent_backup, restic
from .report import ts
from .util import die, exit_on_signals, lock, write_json, write_private

CONF = Path(os.environ.get("VRAP_AGENT_CONF", "/etc/vrap-agent"))
STATE = Path(os.environ.get("VRAP_AGENT_STATE", "/var/lib/vrap-agent"))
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
        die(f"cannot read the database: {r.stderr.strip()[-400:]}\n"
            f"If the user has a password, fill in {CONF}/pgpass and use host=127.0.0.1 in --dsn.")


def load():
    try:
        cfg = json.loads((CONF / "agent.json").read_text())
    except FileNotFoundError:
        die("the agent is not set up yet; run: sudo vrap-agent setup --help")
    except PermissionError:
        die("permission denied; run with sudo")
    use_pgpass()
    return cfg, {k: cfg[k] for k in REMOTE} | {"cacert": CONF / "server.crt"}


def schedule(every, units=Path("/etc/systemd/system")):
    """Ganti jadwal bawaan (harian) lewat drop-in, supaya tidak tertimpa saat paket diperbarui."""
    d = units / "vrap-agent.timer.d"
    d.mkdir(exist_ok=True)
    when = "*-*-* 01:00:00" if every == 24 else f"*-*-* 00/{every}:00:00"
    (d / "schedule.conf").write_text(f"[Timer]\nOnCalendar=\nOnCalendar={when}\nRandomizedDelaySec={min(30, every * 5)}m\n")
    os.chmod(d, 0o755)
    os.chmod(d / "schedule.conf", 0o644)


def choose_folders(paths, have=()):
    """Folder baru yang akan ditambahkan, sudah diperiksa terhadap yang ada."""
    out = list(have)
    for raw in paths:
        p = Path(raw).resolve()
        if not p.is_dir():
            die(f"folder does not exist: {p}")
        for own in (STATE.resolve(), CONF.resolve()):
            if p == own or p in own.parents or own in p.parents:
                die(f"{p} contains the agent's own files in {own}; choose the folders inside it instead")
        for f in out:
            other = Path(f["path"])
            if p == other or p in other.parents or other in p.parents:
                die(f"{p} and {other} overlap; one of them is enough")
        out.append({"name": folders.label(p, [f["name"] for f in out]), "path": str(p)})
    return out


def place_decoy(folder, name, content):
    path = Path(folder) / Path(name).name
    try:
        with open(path, "x") as f:
            f.write(content)
    except FileExistsError:
        if path.read_text(errors="replace") != content:
            die(f"{path} already exists and is not the decoy file")
    st = os.stat(folder)  # pemilik sama dengan folder, supaya proses yang terinfeksi ikut menyentuhnya
    if os.geteuid() == 0:
        os.chown(path, st.st_uid, st.st_gid)
        os.chmod(path, 0o644)
    return path


def cmd_setup(a):
    if (CONF / "agent.json").exists():
        die("the agent is already set up; change folders with: sudo vrap-agent folders")
    if a.dsn and re.search(r"password\s*=|://[^/@]*:[^/@]*@", a.dsn):
        die(f"do not put the password in --dsn; store it in {CONF}/pgpass (mode 0600)")
    try:
        e = json.loads(Path(a.enroll).read_text())
        if e["version"] != 1:
            die("unsupported enrollment file version")
        engine = e.get("engine", "postgres")
        if engine == "mssql":
            die("this enrollment file is for SQL Server; use vrap-agent.exe on Windows")
        if engine == "files" and a.dsn:
            die("this client was registered for folders only; register it with PostgreSQL to back up a database")
        if engine == "postgres" and not a.dsn:
            die("this client was registered with a PostgreSQL database; add --dsn")
        cfg = {k: e[k] for k in ("client", "tables", *REMOTE)} | {"folders": choose_folders(a.files), "decoy": {"name": e["canary"]["name"], "content": e["canary"]["content"]}}
        # Folder aplikasi yang punya database disalin utuh; folder pribadi tanpa cache dan sampah.
        cfg["exclude"] = [*(folders.EXCLUDE if engine == "files" and not a.no_default_excludes else ()), *(a.exclude or [])]
        every = a.every_hours or int(e.get("every_hours", 24))
        if not 1 <= every <= 24:
            die("--every-hours must be 1 to 24")
        cert = e["cacert"]
    except (OSError, ValueError, KeyError) as x:
        die(f"cannot read the enrollment file: {x!r}")
    if a.dsn:
        cfg["dsn"] = a.dsn
        check_database(a.dsn, cfg["tables"])
    CONF.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_private(CONF / "server.crt", cert)
    r = restic(cfg["repo"], cfg["key"], "cat", "config", "--no-lock", check=False, user=cfg["user"],
               password=cfg["password"], cacert=CONF / "server.crt", timeout=90)
    if r.returncode:
        die("cannot connect to the server: " + r.stderr[-400:])
    for f in cfg["folders"]:
        place_decoy(f["path"], cfg["decoy"]["name"], cfg["decoy"]["content"])
    write_json(CONF / "agent.json", cfg)
    if os.geteuid() == 0 and Path("/run/systemd/system").is_dir():
        schedule(every)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "restart", "vrap-agent.timer"], check=True)
    print(f"Agent {cfg['client']} ready.")
    show_folders(cfg)
    print(f"Decoy file in each folder: {Path(cfg['decoy']['name']).name} (do not change or delete it).\n"
          f"Automatic backups: {'every night around 01:00' if every == 24 else 'every hour' if every == 1 else f'every {every} hours'}.\n"
          "Try it now: sudo vrap-agent backup")


def show_folders(cfg):
    for name, path in sources(cfg):
        print(f"Folder: {path}  ({gb(folders.size(path, cfg.get('exclude', ())))})")
    if cfg.get("exclude"):
        print("Left out: " + ", ".join(cfg["exclude"]))


def cmd_folders(a):
    cfg, _ = load()
    if not (a.add or a.remove or a.exclude or a.include):
        return show_folders(cfg)
    if "decoy" not in cfg:
        die(f"this agent was set up by an older version; make a new enrollment file, delete {CONF}/agent.json and run setup again")
    keep = [f for f in cfg["folders"] if f["path"] not in {str(Path(r).resolve()) for r in a.remove or []}]
    if len(keep) + len(a.remove or []) != len(cfg["folders"]):
        die("--remove needs a folder from this list:\n" + "\n".join(f["path"] for f in cfg["folders"]))
    new = choose_folders(a.add or [], keep)
    if not new:
        die("at least one folder must stay")
    for f in new[len(keep):]:
        place_decoy(f["path"], cfg["decoy"]["name"], cfg["decoy"]["content"])
    gone = [x for x in a.include or [] if x not in cfg["exclude"]]
    if gone:
        die(f"not on the list of what is left out: {', '.join(gone)}")
    cfg |= {"folders": new, "exclude": [x for x in cfg["exclude"] if x not in (a.include or [])] + [x for x in a.exclude or [] if x not in cfg["exclude"]]}
    write_json(CONF / "agent.json", cfg)
    show_folders(cfg)
    if a.remove:
        print("Files from a removed folder will look like missing files, so the next backup may be marked suspect. Accept it in the dashboard.\n"
              "You can delete the decoy file in the removed folder.")


def cmd_backup(a):
    cfg, remote = load()
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ.setdefault("TMPDIR", str(STATE))
    with lock(STATE / "backup.lock"):
        result = {"time": time.time(), "ok": False}
        try:
            snap, left = agent_backup(cfg, remote)
            result |= {"snapshot": snap, "ok": True, "skipped": len(left), "missed": left[:20]}
        except Exception as e:
            result["error"] = str(e)[-600:]
        write_json(STATE / "last.json", result)
    if not result["ok"]:
        die("backup failed: " + result["error"])
    print(f"Backup sent: {result['snapshot'][:8]}")
    tell_skipped(result)


def tell_skipped(r):
    if r.get("skipped"):
        print(f"WARNING: {r['skipped']} files could not be read and are NOT in this backup, for example:\n" + "\n".join("  " + x for x in r["missed"][:5]))


def cmd_status(a):
    cfg, _ = load()
    print(f"Client: {cfg['client']}\nServer: {cfg['repo']}")
    show_folders(cfg)
    try:
        r = json.loads((STATE / "last.json").read_text())
    except FileNotFoundError:
        print("Last backup: never")
        return
    print(f"Last backup: {ts(r['time'])} {'OK ' + r['snapshot'][:8] if r['ok'] else 'FAILED: ' + r['error']}")
    tell_skipped(r)
    sys.exit(0 if r["ok"] else 1)


def cmd_restore(a):
    from contextlib import nullcontext
    if a.snapshot and not a.to:
        die("--to is required: a new folder for the restored data")
    if (a.owner or a.admin_dsn) and not a.database:
        die("--owner and --admin-dsn only work together with --database")
    cfg, known = ({}, None) if a.enroll else load()
    try:
        with recover.Enrolled(a.enroll) if a.enroll else nullcontext(known) as remote:
            if not a.snapshot:
                print("ID        CREATED\n" + "\n".join(recover.listing(remote) or ["(no backups yet)"]))
                print("\nUse the clean recovery point ID from the dashboard or `vrap-server status`; it is not always the latest:\n"
                      "sudo vrap-agent restore ID --to /srv/restored" + (" --database NEW_NAME" if a.enroll or cfg.get("dsn") else ""))
                return
            recover.recover(remote, a.snapshot, a.to, a.database, a.owner, a.admin_dsn, lambda s: print(s, flush=True))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as e:
        die(f"restore failed: {e if str(e) else repr(e)}")
    print("Done. Existing data was not touched. Check the result, then point the application to it.")


def main():
    p = argparse.ArgumentParser(prog="vrap-agent", description="Client backup agent")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("setup", help="connect this machine to the server")
    c.add_argument("--enroll", required=True, help="file from vrap-server add-client")
    c.add_argument("--files", required=True, action="append", metavar="FOLDER", help="folder to back up; repeat for more folders")
    c.add_argument("--dsn", help='PostgreSQL database, for example "host=127.0.0.1 user=backup dbname=shop"')
    c.add_argument("--exclude", action="append", metavar="NAME", help="leave out files or folders with this name, for example *.iso; repeat for more")
    c.add_argument("--no-default-excludes", action="store_true", help="also back up caches and trash")
    c.add_argument("--every-hours", type=int, help="hours between backups, 1 to 24 (default: set by the server)")
    s.add_parser("backup", help="run a backup now")
    c = s.add_parser("folders", help="show or change which folders are backed up")
    c.add_argument("--add", action="append", metavar="FOLDER")
    c.add_argument("--remove", action="append", metavar="FOLDER")
    c.add_argument("--exclude", action="append", metavar="NAME", help="also leave out this name")
    c.add_argument("--include", action="append", metavar="NAME", help="stop leaving out this name")
    c = s.add_parser("restore", help="restore a backup to a new folder and database; without an ID: list backups")
    c.add_argument("snapshot", nargs="?", metavar="ID", help="clean recovery point ID")
    c.add_argument("--to", help="new folder; must not exist yet")
    c.add_argument("--database", help="new database name; must not exist yet")
    c.add_argument("--owner", help="database user that will own the result, usually the application's user")
    c.add_argument("--admin-dsn", help="connection allowed to create databases (default: the postgres user on this machine)")
    c.add_argument("--enroll", help="enrollment file, for a replacement machine that is not set up yet")
    s.add_parser("status", help="result of the last backup")
    a = p.parse_args()
    exit_on_signals()
    os.umask(0o077)
    globals()["cmd_" + a.cmd](a)
