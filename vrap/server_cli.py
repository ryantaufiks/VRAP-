"""Perintah vrap-server."""
import argparse, base64, fcntl, hashlib, ipaddress, json, os, pwd, re, secrets, shutil, signal, subprocess, sys, threading, time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import accounts, dashboard, manager, notify, offsite, pages, retention, settings, stores
from .i18n import LANGS, lang, message, state as word
from .lab import PG_BIN, decoys, restore_in_sandbox
from .repo import BIN, restic, server_snapshots, server_verify
from .report import render, ts
from .s3 import S3Error
from .util import die, exit_on_signals, lock, write_json, write_private

STATE = Path(os.environ.get("VRAP_STATE", "/var/lib/vrap"))
WEB = Path(os.environ.get("VRAP_WEB_STATE", "/var/lib/vrap-web"))  # ringkasan tanpa rahasia untuk dashboard
USER = "vrap"
CANARY = "000_payroll_summary.csv"


def drop_root(user=USER):
    """Semua pekerjaan berjalan sebagai pengguna layanan, termasuk saat dipanggil lewat sudo."""
    if os.geteuid() == 0:
        try:
            u = pwd.getpwnam(user)
        except KeyError:
            die(f"user {user} does not exist; reinstall the package")
        os.initgroups(user, u.pw_gid)
        os.setgid(u.pw_gid)
        os.setuid(u.pw_uid)
        os.environ["HOME"] = str(STATE)
        os.chdir("/")
    os.umask(0o077)


def config():
    try:
        return json.loads((STATE / "server.json").read_text())
    except FileNotFoundError:
        die("this server is not set up yet; run: sudo vrap-server init --host NAME_OR_IP")
    except PermissionError:
        die("permission denied; run with sudo")


def clients():
    return sorted(p.stem for p in (STATE / "clients").glob("*.json"))


def make_dirs():
    for d in ("repos", "clients", "reports", "baseline", "offsite"):
        (STATE / d).mkdir(mode=0o700, exist_ok=True)


def use_disk_tmp(name="other"):
    """Data klien yang dibuka saat diuji ditaruh di disk VRAP: /tmp di Debian ada di memori dan terlalu kecil."""
    if "TMPDIR" not in os.environ:
        tmp = STATE / "tmp" / name
        tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ["TMPDIR"] = str(tmp)


def cmd_init(a):
    if (STATE / "server.json").exists():
        die("this server is already set up")
    try:
        san = f"IP:{ipaddress.ip_address(a.host)}"
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,250}[A-Za-z0-9])?", a.host):
            die("--host must be a domain name or an IP address")
        san = f"DNS:{a.host}"
    make_dirs()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-days", "3650", "-subj", "/CN=vrap", "-addext", f"subjectAltName={san}",
                    "-keyout", STATE / "tls.key", "-out", STATE / "tls.crt"], check=True, capture_output=True)
    write_private(STATE / "htpasswd", "")
    write_json(STATE / "server.json", {"host": a.host, "port": a.port, "max_size_gb": a.max_size_gb})
    print(f"Server ready for {a.host}:{a.port}.\nStart it: sudo systemctl restart vrap-server")


def reload_server():
    """Minta rest-server membaca ulang htpasswd (SIGHUP), supaya klien baru langsung dikenali."""
    try:
        pid = int((STATE / "repos" / ".server.pid").read_text())
        if b"rest-server" in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[0]:
            os.kill(pid, signal.SIGHUP)
    except (OSError, ValueError):
        pass  # server belum menyala; file dibaca saat start


SAYS = {"client_name": "client names may only use lowercase letters, digits and hyphens", "client_exists": "that client already exists",
        "tables": "--tables needs at least one table; use --engine files for folders without a database", "reason": "--reason must be one line, at most 200 characters", "accept": "only the latest backup can be accepted, and only while it is marked suspect", "engine": "the SQL Server lab is not set up; see: vrap-server mssql-setup --help",
        "every": "--every-hours must be 1 to 24", "canary": "the original decoy file is not in any backup; register this machine as a new client"}


def new_canary():
    return "name,position,salary\n" + "".join(f"Employee {secrets.token_hex(3)},Staff,{3_000 + secrets.randbelow(9_000)}\n" for _ in range(60))


def create_client(name, tables, every=1, engine="files", rto=3600, max_gb=20, max_age=None):
    """Kunci, akun append-only, dan tempat simpan baru. Mengembalikan isi file pendaftaran."""
    cfg = config()
    if not settings.NAME.fullmatch(name):
        raise accounts.Refused("client_name")
    if not tables and engine != "files":
        raise accounts.Refused("tables")
    if not 1 <= every <= 24:
        raise accounts.Refused("every")
    if engine == "files":
        tables = []
    if engine not in engines(cfg):
        raise accounts.Refused("engine")
    password, key, canary, repo = secrets.token_hex(24), secrets.token_hex(32), new_canary(), STATE / "repos" / name
    with lock(STATE / "clients.lock", wait=True):
        if name in clients() or repo.exists():
            raise accounts.Refused("client_exists")
        try:
            restic(repo, key, "init")
            c = {"key": key, "every_hours": every, "policy": {
                    "engine": engine, "tables": tables, "rto_seconds": rto, "timeout": 3600, "checks": [],
                    "canaries": {f"files/{CANARY}": hashlib.sha256(canary.encode()).hexdigest()}},
                 "max_gb": max_gb, "keep": retention.KEEP, "max_age_hours": max_age or every + 2}  # dua jam: satu backup boleh terlewat sebelum alarm
            add_login(name, password)
            write_json(STATE / "clients" / f"{name}.json", c)
        except BaseException:
            shutil.rmtree(repo, ignore_errors=True)  # masih kosong; tanpa ini namanya tidak bisa dipakai lagi
            raise
    return enrollment(cfg, name, c, password, canary)


def renew_client(name):
    cfg, path = config(), STATE / "clients" / f"{name}.json"
    with lock(STATE / "clients.lock", wait=True):
        c, snaps, canary = json.loads(path.read_text()), server_snapshots(STATE / "repos" / name), None
        where, want = next(iter(c["policy"]["canaries"].items()))
        known = decoys(load(f"baseline/{name}.json", {}), where) or [where]  # beberapa folder: satu umpan di tiap folder
        for snap, _ in reversed(snaps):  # isi umpan hanya ada di backup
            for path in known:
                r = restic(STATE / "repos" / name, c["key"], "dump", "--no-lock", snap, "/" + path, check=False)
                if not r.returncode and hashlib.sha256(r.stdout.encode()).hexdigest() == want:
                    canary = r.stdout
                    break
            if canary:
                break
        if canary is None:
            if snaps:
                raise accounts.Refused("canary")
            canary = new_canary()  # belum pernah ada backup, jadi umpan baru tidak merusak pembanding apa pun
            c["policy"]["canaries"] = {where: hashlib.sha256(canary.encode()).hexdigest()}
            write_json(path, c)
        password = secrets.token_hex(24)
        add_login(name, password)
    return enrollment(cfg, name, c, password, canary)


def engines(cfg):
    return ["files", "postgres"] + (["mssql"] if cfg.get("mssql_pid") else [])


def cmd_add_client(a):
    file = account(create_client, a.name, [t for t in (a.tables or "").split(",") if t], a.every_hours, a.engine or ("postgres" if a.tables else "files"), a.rto, a.max_gb, a.max_age_hours)
    json.dump(file, a.out_file, indent=1)
    a.out_file.close()
    audit("client_add", a.name)
    print(f"Client {a.name} registered. Enrollment file: {a.out}\n"
          "It contains secret keys: send it over a secure channel, then delete it once the agent is set up.")


def cmd_renew_client(a):
    """File pendaftaran baru untuk klien lama: mesin pengganti, atau sandi agent yang bocor."""
    config()
    if a.name not in clients():
        die(f"client {a.name} does not exist")
    json.dump(account(renew_client, a.name), a.out_file, indent=1)
    a.out_file.close()
    audit("client_renew", a.name)
    print(f"New enrollment file: {a.out}\nThe old agent password no longer works. The backup encryption key is unchanged.\n"
          "Send it over a secure channel, then delete it once the agent is set up. Also create the recovery kit again.")


def enrollment(cfg, name, c, password, canary):
    return {"version": 1, "engine": c["policy"].get("engine", "postgres"), "client": name, "repo": f"rest:{base_url(cfg)}{name}/",
            "user": name, "password": password, "key": c["key"], "cacert": (STATE / "tls.crt").read_text(),
            "every_hours": c.get("every_hours", 24), "tables": c["policy"]["tables"], "canary": {"name": CANARY, "content": canary}}


class Actions:
    """Pekerjaan di balik dashboard. Izin sudah diperiksa accounts.Manager; di sini isian diperiksa dan dijalankan."""

    def engines(self):
        return engines(config())

    def refresh(self):
        """Tampilkan hasilnya sekarang, tidak menunggu penerbitan berikutnya."""
        write_summary(summary())

    def client_add(self, f):
        official = settings.line(f.get("official"), why="official")
        name = str(f.get("name", "")).strip()
        engine, every = str(f.get("engine") or "files"), settings.whole(f.get("every"), 1, 24, "every")
        file = create_client(name, settings.tables(f.get("tables"), engine != "files"), every, engine, settings.whole(f.get("rto"), 60, 7 * 86400, "rto"),
                             settings.gigabytes(f.get("max_gb")), settings.whole(f["max_age"], every, 720, "max_age") if f.get("max_age") else None)
        if official:
            change_brand(lambda b: b["clients"].update({name: official}))
        self.refresh()
        return name, file

    def client_renew(self, name):
        return renew_client(name)

    def client_get(self, name):
        c = json.loads((STATE / "clients" / f"{name}.json").read_text())
        full, daily, monthly = c.get("keep", retention.KEEP)
        return {"name": name, "official": load("branding.json", {}).get("clients", {}).get(name, ""), "max_gb": c.get("max_gb"), "rto": c["policy"]["rto_seconds"],
                "full": full, "daily": daily, "monthly": monthly, "used": used(name), "every": c.get("every_hours", 24), "max_age": c["max_age_hours"]}

    def client_plan(self, name, f):
        """Periksa isian dulu; masa simpan yang lebih pendek tidak ikut diterapkan, tetapi ditunda oleh pemanggil."""
        now = self.client_get(name)
        old = [now["full"], now["daily"], now["monthly"]]
        keep = settings.keep(f.get("daily"), f.get("monthly"), now["full"])
        new = {"official": settings.line(f.get("official"), why="official"), "rto": settings.whole(f.get("rto"), 60, 7 * 86400, "rto"), "max_gb": settings.gigabytes(f.get("max_gb"))}
        if new["max_gb"] and new["max_gb"] != now["max_gb"] and new["max_gb"] * 1e9 <= now["used"]:
            raise accounts.Refused("limit_low")
        age, later = settings.whole(f.get("max_age"), min(now["every"], now["max_age"]), 720, "max_age"), []
        if any(a < b for a, b in zip(keep, old)):
            later.append(("keep", {"keep": keep}))
        elif keep != old:
            new["keep"] = keep
        if age > now["max_age"]:
            later.append(("max_age", {"hours": age}))  # alarm "backup berhenti datang" jadi lebih lambat
        elif age < now["max_age"]:
            new["max_age"] = age
        says = {"official": lambda v: f"name {v or '-'}", "rto": lambda v: f"target {v} s", "max_gb": lambda v: f"{v or 'no limit'} GB" if v else "no limit", "keep": lambda v: "keep " + ",".join(map(str, v)), "max_age": lambda v: f"overdue after {v} h"}
        return {"later": later, "new": new, "info": ", ".join(says[k](v) for k, v in new.items() if k == "keep" or v != now[k])}

    def client_apply(self, name, plan):
        new = plan["new"]

        def fn(c):
            c["max_gb"], c["policy"]["rto_seconds"] = new["max_gb"], new["rto"]
            c["keep"], c["max_age_hours"] = new.get("keep", c.get("keep", retention.KEEP)), new.get("max_age", c["max_age_hours"])
        change_client(name, fn)
        change_brand(lambda b: b["clients"].update({name: new["official"]}) if new["official"] else b["clients"].pop(name, None))
        enforce_limits({name: used(name)})

    def accept(self, name, id, who, reason):
        return accept_backup(name, id, who, reason)

    def brand_save(self, f):
        name, contact, zone = settings.line(f.get("name"), why="official"), settings.line(f.get("contact"), why="official"), settings.timezone(f.get("timezone"))
        change_brand(lambda b: b.update(name=name, contact=contact, timezone=zone))

    def notify_get(self):
        conf, state = load("notify.json"), load("notify-state.json", {})
        return settings.view(conf, state, notify.health(conf, state, time.time()))

    def notify_save(self, channel, f, who):
        old = load("notify.json") or {}
        conf = settings.merge(old, channel, f) | ({"language": f["language"]} if f.get("language") in LANGS else {})
        try:
            notify.check(conf)
        except notify.NotifyError:
            raise accounts.Refused("smtp" if channel == "email" else "token") from None
        if channel == "telegram" and "telegram_chat" not in conf:
            got = self.ask_network({"do": "chats", "conf": conf})
            return got if "failed" in got else {"chats": got["chats"]}
        moved = any(k in old and old[k] != conf.get(k) for k in settings.PARTS[channel])
        got = self.ask_network({"do": "test", "conf": conf, "channel": channel, "old": old if moved else None, "who": who})
        if "failed" in got:
            return got
        with lock(STATE / "notify.lock", wait=True):
            state = load("notify-state.json", {})
            state.setdefault("channels", {}).pop(channel, None)  # masalah yang sedang ada dikirim ulang ke tujuan baru
            write_json(STATE / "notify.json", (load("notify.json") or {}) | {k: v for k, v in conf.items() if k in settings.PARTS[channel] or k == "language"})
            write_json(STATE / "notify-state.json", state | {"run": time.time()})
        self.refresh()
        return {"saved": True}

    network = threading.Lock()

    def ask_network(self, job, wait=75):
        """Proses ini sengaja tanpa jaringan. vrap-notify-try.path melihat file ini, lalu layanan terpisah yang mengirim pesan tesnya."""
        ask, answer = STATE / "notify-try.json", STATE / "notify-try-result.json"
        with self.network:
            job["id"] = secrets.token_hex(8)
            answer.unlink(missing_ok=True)
            write_json(ask, job)
            try:
                end = time.monotonic() + wait
                while time.monotonic() < end:
                    got = load(answer.name)
                    if got and got.pop("id") == job["id"]:
                        return got
                    time.sleep(.2)
            finally:
                ask.unlink(missing_ok=True)
                answer.unlink(missing_ok=True)
        raise accounts.Refused("network")


def cmd_notify_try(a):
    """Dipanggil systemd saat dashboard meminta pesan tes. Hanya mengirim; yang menyimpan adalah vrap-manager."""
    job = load("notify-try.json")
    if not job:
        return
    (STATE / "notify-try.json").unlink(missing_ok=True)
    conf, host = job["conf"], config()["host"]
    try:
        if job["do"] == "chats":
            out = {"chats": {str(k): v for k, v in notify.telegram_chats(conf).items()}}
        else:
            notify.test(conf, job["channel"], host)
            out = {"sent": True}
    except notify.NotifyError as e:
        out = {"failed": str(e)[:300]}
    if out.get("sent") and job.get("old"):
        try:
            notify.changed(job["old"], job["channel"], host, job["who"])
        except (notify.NotifyError, KeyError):
            pass  # tujuan lama mungkin memang sudah mati, karena itu diganti
    write_json(STATE / "notify-try-result.json", out | {"id": job["id"]})


def change_client(name, fn):
    with lock(STATE / "clients.lock", wait=True):
        p = STATE / "clients" / f"{name}.json"
        c = json.loads(p.read_text())
        fn(c)
        write_json(p, c)
        return c


def change_brand(fn):
    with lock(STATE / "branding.lock", wait=True):
        b = load("branding.json", {"timezone": "UTC", "clients": {}})
        fn(b)
        write_json(STATE / "branding.json", b)
        return b


def apply_pending(now=None):
    """Tiap menit: perubahan yang sudah menunggu 24 jam dan tidak dibatalkan."""
    for p in settings.Pending(STATE).due(now or time.time()):
        if p["what"] == "keep" and p["client"] in clients():
            change_client(p["client"], lambda c: c.update(keep=p["args"]["keep"]))
        elif p["what"] == "max_age" and p["client"] in clients():
            change_client(p["client"], lambda c: c.update(max_age_hours=p["args"]["hours"]))
        elif p["what"] == "notify_off":
            with lock(STATE / "notify.lock", wait=True):
                conf = settings.without(load("notify.json"), p["args"]["channel"])
                if conf:
                    write_json(STATE / "notify.json", conf)
                else:
                    (STATE / "notify.json").unlink(missing_ok=True)
        audit("change_done", p["client"], info=settings.describe(p))


def wait_clock():
    """Waktu terima menentukan urutan titik pulih, sedangkan laptop dan mini PC sering menyala dengan jam yang salah."""
    seen = max((p.stat().st_mtime for g in ("*/snapshots/*", "copies_*/*/snapshots/*") for p in (STATE / "repos").glob(g)), default=0)
    sync, start, told = Path("/run/systemd/timesync"), time.monotonic(), False
    while (waited := time.monotonic() - start) < 900:
        behind = time.time() < seen - 60
        if not behind and not (waited < 300 and sync.is_dir() and not (sync / "synchronized").exists()):
            return
        if not told:
            told = True
            print("Waiting for the correct time before accepting backups...", flush=True)
        time.sleep(2)
    print("WARNING: the server clock is behind the last backup. Check the date with: timedatectl", flush=True)


def cmd_serve(a):
    cfg = config()
    wait_clock()
    cmd = [str(BIN / "rest-server"), "--append-only", "--private-repos", "--path", str(STATE / "repos"),
           "--htpasswd-file", str(STATE / "htpasswd"), "--listen", f":{cfg['port']}", "--tls",
           "--tls-cert", str(STATE / "tls.crt"), "--tls-key", str(STATE / "tls.key")]
    if cfg.get("max_size_gb"):
        cmd += ["--max-size", str(cfg["max_size_gb"] * 10**9)]
    write_private(STATE / "repos" / ".server.pid", str(os.getpid()))  # execv mempertahankan PID
    os.execv(cmd[0], cmd)


def load_reports(name):
    return sorted((json.loads(p.read_text()) for p in (STATE / "reports" / name).glob("*.json")),
                  key=lambda r: r["backup_time"])


def health(name):
    """Status klien dari sudut pandang operator, termasuk backup yang berhenti datang."""
    c = json.loads((STATE / "clients" / f"{name}.json").read_text())
    snaps, reports = server_snapshots(STATE / "repos" / name), load_reports(name)
    if not snaps:
        return "BELUM ADA BACKUP", None, None
    last = snaps[-1][1]
    clean = [r for r in reports if r["verdict"] == "LULUS"]
    if time.time() - last > c["max_age_hours"] * 3600:
        state = "TERLAMBAT"
    elif not reports or reports[-1]["snapshot"] != snaps[-1][0]:
        state = "BELUM DIUJI"
    else:
        state = reports[-1]["verdict"]
    return state, last, clean[-1] if clean else None


def cmd_mssql_setup(a):
    cfg = config()
    if not a.accept_eula:
        die("read the Microsoft terms at https://go.microsoft.com/fwlink/?linkid=857698, then run this again with --accept-eula")
    if not re.fullmatch(r"Developer|Express|Web|Standard|Enterprise|EnterpriseCore|[A-Z0-9]{5}(-[A-Z0-9]{5}){4}", a.edition):
        die("--edition must be Developer, Express, Web, Standard, Enterprise, EnterpriseCore, or a product key")
    print("Testing SQL Server in the lab, about 30 seconds...", flush=True)
    use_disk_tmp()
    err = restore_in_sandbox(STATE / "baseline", {"checks": [], "engine": "mssql", "mssql_pid": a.edition}, 240).get("error", "")
    if not err.startswith("restore:"):  # tanpa data, lab yang sehat harus sampai tahap restore
        die(f"SQL Server cannot start in the lab: {message(err)}")
    write_json(STATE / "server.json", cfg | {"mssql_pid": a.edition})
    print("SQL Server lab ready." + (" The Developer edition must NOT be used for production services." if a.edition == "Developer" else ""))


def accept_backup(name, id, who, reason):
    """Catat bahwa perubahan besar di backup terbaru memang disengaja. Uji berikutnya menjadikannya titik bersih dan pembanding baru."""
    reports, snaps = load_reports(name), server_snapshots(STATE / "repos" / name)
    last = reports[-1] if reports else None
    if not last or last["verdict"] != "CURIGA" or last["snapshot"] != snaps[-1][0] or last["id"] != id:
        raise accounts.Refused("accept")
    d = STATE / "accepted"
    d.mkdir(mode=0o700, exist_ok=True)
    write_json(d / f"{last['snapshot']}.json", {"client": name, "who": who, "reason": reason, "t": time.time()})
    return id


def cmd_accept_backup(a):
    config()
    if a.name not in clients():
        die(f"client {a.name} does not exist")
    who = os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name
    account(accept_backup, a.name, a.id, who, account(settings.line, a.reason, 200, True, "reason"))
    audit("accept_backup", a.name, info=f"backup {a.id}: {a.reason}")
    print("Accepted. Test it again now: sudo vrap-server verify")


def cmd_verify(a):
    cfg = config()
    names = [a.client] if a.client else clients()
    if a.client and a.client not in clients():
        die(f"unknown client: {a.client}")
    failed = False
    use_disk_tmp("verify")
    with lock(STATE / "verify.lock"):
        for left in (STATE / "tmp/verify").glob("*"):  # sisa uji yang terputus mendadak, misalnya listrik padam
            shutil.rmtree(left, ignore_errors=True) if left.is_dir() else left.unlink()
        for name in names:
            c = json.loads((STATE / "clients" / f"{name}.json").read_text())
            rdir, bfile, repo = STATE / "reports" / name, STATE / "baseline" / f"{name}.json", STATE / "repos" / name
            rdir.mkdir(mode=0o700, exist_ok=True)
            snaps = server_snapshots(repo)
            todo = [s for s in snaps if not (rdir / f"{s[0]}.json").exists()]
            okay = load(f"accepted/{snaps[-1][0]}.json") if snaps else None
            if okay and snaps[-1] not in todo and load(f"reports/{name}/{snaps[-1][0]}.json")["verdict"] == "CURIGA":
                todo.append(snaps[-1])
            if a.retest and snaps and snaps[-1] not in todo:
                todo.append(snaps[-1])
            for snap, received in todo:
                base = json.loads(bfile.read_text()) if bfile.exists() else None
                rep = server_verify(repo, c["key"], snap, received, c["policy"] | {"mssql_pid": cfg.get("mssql_pid")}, base)
                inv = rep.pop("inventory")
                if okay and snap == snaps[-1][0] and rep["verdict"] == "CURIGA":  # hanya tanda ransomware yang bisa disetujui, bukan backup yang gagal pulih
                    rep |= {"verdict": "LULUS", "accepted": {k: okay[k] for k in ("who", "reason", "t")}}
                if any("No space left on device" in p for p in rep["problems"]):
                    # Salah server, bukan salah backup: jangan dicatat GAGAL, coba lagi pada jadwal berikutnya.
                    print(f"{name} {snap[:8]} COULD NOT BE TESTED: the server disk filled up while restoring. Free some space in {os.environ['TMPDIR']}.")
                    failed = True
                    break
                if rep["verdict"] == "LULUS":
                    write_json(bfile, inv)
                write_json(rdir / f"{snap}.json", rep | {"snapshot": snap})
                print(f"{name} {snap[:8]} {word(rep['verdict'])} (recovered in {rep['rto_seconds']} s)")
                if rep["verdict"] != "LULUS":
                    audit("suspect" if rep["verdict"] == "CURIGA" else "failed", name, False, f"backup {snap[:8]}")
                for p in rep["problems"] + rep["signals"]:
                    print("  -", message(p))
            if snaps:
                write_private(STATE / "reports" / f"{name}.html", render(load_reports(name), load("branding.json", {}), name))
            state = health(name)[0]
            if state not in ("LULUS", "BELUM ADA BACKUP"):
                print(f"WARNING: {name} is {word(state)}")
                failed = True
    sys.exit(1 if failed else 0)


def offsite_confs():
    """{jenis: pengaturan}: paling banyak satu tempat tiap jenis, misalnya disk lokal dan cloud sekaligus."""
    p = STATE / "offsite.json"
    c = json.loads(p.read_text()) if p.exists() else {}
    if "type" in c or "endpoint" in c:  # sebelum 0.10 hanya bisa satu tempat
        kind = c.get("type", "s3")
        for old in (STATE / "offsite").glob("*.json"):
            old.replace(copy_file(kind, old.stem))
        c = {kind: c}
        write_json(p, c)
    return c


def copy_file(kind, name):
    d = STATE / "offsite" / kind
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d / f"{name}.json"


def copy_states(name, off):
    return {k: "TERTINGGAL" if offsite.lagging(STATE / "repos" / name, copy_file(k, name))
            else "OK" if stores.STORES[k].locked else "TANPA KUNCI" for k in off}


def copy_state(name, off):
    """Gabungan semua tempat: satu yang tertinggal perlu dilihat, satu yang terkunci sudah cukup melindungi."""
    states = copy_states(name, off).values()
    return next((s for s in ("TERTINGGAL", "OK", "TANPA KUNCI") if s in states), "TIDAK ADA")


def cmd_status(a):
    config()
    off = offsite_confs()
    print(f"{'CLIENT':<24}{'STATUS':<15}{'SECOND COPY':<13}{'LAST BACKUP':<26}CLEAN RECOVERY POINT")
    for name in clients():
        state, last, clean = health(name)
        print(f"{name:<24}{word(state):<15}{word(copy_state(name, off)):<13}{ts(last):<26}"
              f"{clean['id'] + ' ' + ts(clean['backup_time']) if clean else '-'}")
    if clients() and not kit_ok():
        print("\nWARNING: the recovery kit is missing or out of date. Run: sudo vrap-server recovery-kit --out FILE")
    if notify.health(load("notify.json"), load("notify-state.json", {}), time.time()) == "GAGAL":
        print("\nWARNING: notifications are failing. Check: sudo systemctl status vrap-notify")


def kit_ok():
    p = STATE / "kit.sha256"
    return p.exists() and p.read_text() == kit_digest()


def load(name, default=None):
    p = STATE / name
    return json.loads(p.read_text()) if p.exists() else default


def summary(sizes=None):
    """Ringkasan untuk dashboard dan notifikasi. Field dipilih satu per satu supaya kunci tidak pernah ikut."""
    off, out = offsite_confs(), []
    fields = ("id", "client", "backup_time", "tested_at", "verdict", "rto_seconds", "rto_target", "problems", "signals")
    brief = lambda r: {k: r[k] for k in fields} | {
        "files": r.get("files"), "changed": r.get("changed"), "skipped": len(r.get("skipped") or []), "missed": (r.get("skipped") or [])[:5], "accepted": r.get("accepted"), "checks": [{k: c[k] for k in ("name", "expect", "got", "ok")} for c in r["checks"]]}
    metrics, days, now = load("metrics.json", {}), {}, time.time()
    sizes = sizes or metrics.get("sizes", {})
    for name in clients():
        c = json.loads((STATE / "clients" / f"{name}.json").read_text())
        state, last, clean = health(name)
        reports = load_reports(name)
        own = {}
        for day, counts in dashboard.day_counts(reports, now).items():
            days[day] = [a + b for a, b in zip(days.get(day, (0, 0, 0)), counts)]
            own[day] = counts
        out.append({"name": name, "state": state, "last_backup": last, "clean": clean and brief(clean),
                    "snapshots": len(server_snapshots(STATE / "repos" / name)), "max_age_hours": c["max_age_hours"],
                    "rto_target": c["policy"]["rto_seconds"], "engine": c["policy"].get("engine", "postgres"), "reports": [brief(r) for r in reports[-90:]],
                    "copy": copy_state(name, off), "days": own,
                    "copies": copy_states(name, off), "size": sizes.get(name), "max_gb": c.get("max_gb"), "full": is_full(name, sizes.get(name, 0))})
    disk = shutil.disk_usage(STATE)
    return {"generated": time.time(), "disk": {"free": disk.free, "total": disk.total}, "offsite": bool(off), "kit_ok": kit_ok(),
            "notify": notify.health(load("notify.json"), load("notify-state.json", {}), time.time()), "clients": out,
            "pending": settings.Pending(STATE).all(), "days": days, "history": metrics.get("disk", []), "brand": load("branding.json", {})}


def record_metrics(sizes):
    """Tiap jam: ruang terpakai dan ukuran repo tiap klien, untuk grafik dan perkiraan kapan disk penuh."""
    try:
        m = load("metrics.json", {})
    except ValueError:  # hanya riwayat grafik, jadi file yang rusak dimulai lagi dari kosong
        (STATE / "metrics.json").unlink()
        m = {}
    now, disk = time.time(), m.get("disk", [])
    if disk and 0 <= now - disk[-1][0] < 3600 and set(m["sizes"]) == set(clients()):
        return
    du = shutil.disk_usage(STATE)
    disk = [x for x in disk if now - 31 * 86400 < x[0] <= now] + [[now, du.total - du.free]]
    write_json(STATE / "metrics.json", {"disk": disk, "sizes": sizes})


def write_summary(d):
    with lock(STATE / "data.lock", wait=True):
        write_private(STATE / "data.json", json.dumps(d))


def cmd_publish(a):
    config()
    stores.write_receipts(STATE / "repos")
    sizes = {name: used(name) for name in clients()}
    enforce_limits(sizes)
    record_metrics(sizes)
    apply_pending()
    write_summary(summary(sizes))
    for old in ("data.json", "auth.json"):  # sebelum 0.13 ringkasannya bisa dibaca proses web
        (WEB / old).unlink(missing_ok=True)


def cmd_notify_setup(a):
    cfg = config()
    try:
        conf = notify.parse(a.config_text)
        if "telegram_token" in conf and "telegram_chat" not in conf:
            found = "".join(f"\n  telegram_chat={i}   ({name})" for i, name in notify.telegram_chats(conf).items())
            die("telegram_chat is not set. " + (f"Chats that messaged the bot:{found}" if found else
                "Send any message to your bot on Telegram, then run this command again to see its ID."))
        for name in notify.channels(conf):
            notify.test(conf, name, cfg["host"])
            print(f"Test message sent by {name}.")
    except notify.NotifyError as e:
        die(f"{e}. The settings were not saved.")
    with lock(STATE / "notify.lock"):
        write_json(STATE / "notify.json", conf)
        write_json(STATE / "notify-state.json", {"run": time.time()})  # masalah yang sedang ada dikirim ulang ke tujuan baru
    print("Make sure the message really arrived (check the spam folder). Problems are checked every 5 minutes.\n"
          f"Delete {a.config}; its contents are now stored on the server. Then create the recovery kit again.")


def cmd_notify(a):
    cfg = config()
    conf = load("notify.json") or die("notifications are not set up; see the README")
    with lock(STATE / "notify.lock"):
        try:
            state = load("notify-state.json", {})
        except ValueError:
            state = {}
        errors = notify.run(conf, summary(), state, cfg["host"], people=alert_people())
        write_json(STATE / "notify-state.json", state)
    for name, err in errors.items():
        print(f"WARNING: {name}: {err}")
    sys.exit(1 if any(":" not in n for n in errors) else 0)  # alamat satu orang yang salah bukan berarti notifikasi mati


def alert_people():
    now = time.time()
    return [{"email": k, "role": u["role"], "clients": u["clients"]} for k, u in accounts.Users(STATE).all().items()
            if u.get("alerts") and u["role"] != "owner" and "password" in u and not accounts.expired(u, now)]


def audit(what, client="", ok=True, info=""):
    """Perubahan lewat terminal ikut dicatat, dengan nama akun yang memakai sudo."""
    person = os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name
    accounts.Audit(STATE).add("VRAP" if what in ("suspect", "failed", "prune", "change_done") else f"terminal:{person}", what, client, ok, info)


def cmd_manager(a):
    use_disk_tmp("manager")
    manager.Server(accounts.Manager(STATE, clients, lambda: json.loads((STATE / "data.json").read_text()), Actions()), a.socket).serve_forever()


def account(fn, *args, **kw):
    says = {"exists": "that email is already registered", "one_owner": "there is always exactly one owner; use user-reset, or user-remove --force first",
            "email": "invalid email address", "name": "the name is required, at most 80 characters", "client": "unknown client", "one_client": "a client user needs exactly one client",
            "unknown": "no such person; see: sudo vrap-server users", "until": "--until must be in the future"} | SAYS
    try:
        return fn(*args, **kw)
    except accounts.Refused as x:
        die(says.get(str(x), str(x)))


def show_code(code):
    print(f"Setup code: {code}\nValid for 24 hours, works once. Open VRAP Manager, choose 'Set up your account', and enter it there.")


def cmd_user_add(a):
    config()
    until = None
    if a.until:
        try:
            until = pages.until_value(a.until)
        except ValueError:
            die("--until needs a date like 2027-01-31")
    names = [c.strip() for c in (a.clients or "").split(",") if c.strip()]
    code = account(accounts.Users(STATE).add, a.email, a.name, a.role, names, until, clients())
    audit("user_add", info=f"{a.email.lower()}, {a.role}: {', '.join(names) or '-'}")
    show_code(code)


def cmd_user_reset(a):
    config()
    code = account(accounts.Users(STATE).reset, a.email.lower())
    audit("user_reset", info=a.email.lower())
    show_code(code)


def cmd_user_remove(a):
    config()
    account(accounts.Users(STATE).remove, a.email.lower(), a.force)
    audit("user_remove", info=a.email.lower())
    print("Removed. All sessions of this person have ended.")


def cmd_users(a):
    config()
    print(f"{'EMAIL':<34}{'ROLE':<10}{'READY':<7}CLIENTS")
    for k, u in sorted(accounts.Users(STATE).all().items()):
        print(f"{k:<34}{u['role']:<10}{'yes' if 'password' in u else 'no':<7}{'all' if u['role'] == 'owner' else ', '.join(u['clients']) or '-'}")


def cmd_audit(a):
    config()
    log = accounts.Audit(STATE)
    if a.verify:
        bad = log.broken()
        if bad:
            die(f"the audit log was changed at line {bad}")
        return print(f"OK: {len(log.rows())} entries, none changed or missing in between.")
    for r in log.rows()[-a.last:]:
        print(f"{ts(r['t'])}  {'ok ' if r['ok'] else 'NO '} {r['who']:<28} {r['what']:<12} {r['client'] or '-':<20} {r['info']}")


def cmd_dashboard(a):
    try:
        dashboard.serve(a.port, a.demo, a.lang)
    except OSError as e:
        die(f"port {a.port} cannot be used: {e.strerror}")


def edit_logins(change):
    """change: {nama: baris} -> diubah di tempat. Baris berawalan # adalah klien yang sedang ditolak."""
    with lock(STATE / "htpasswd.lock", wait=True):
        old = (STATE / "htpasswd").read_text()
        lines = {x.lstrip("#").split(":")[0]: x for x in old.splitlines()}
        change(lines)
        new = "".join(x + "\n" for x in lines.values())
        if new != old:
            write_private(STATE / "htpasswd", new)
            reload_server()


def add_login(name, password):
    # SHA-1 cukup di sini: sandi acak 192 bit tidak bisa ditebak, dan bcrypt hilang dari Python 3.13.
    line = f"{name}:{{SHA}}{base64.b64encode(hashlib.sha1(password.encode()).digest()).decode()}"
    edit_logins(lambda lines: lines.update({name: line}))


def allow(name, yes):
    """Terima atau tolak semua permintaan satu klien, tanpa mengganti sandinya."""
    edit_logins(lambda lines: name in lines and lines.update({name: ("" if yes else "#") + lines[name].lstrip("#")}))


def used(name):
    """Ukuran repo di disk. File bisa hilang saat dihitung karena backup lama sedang dibuang."""
    total = 0
    for p in (STATE / "repos" / name).rglob("*"):
        try:
            total += p.stat().st_size if p.is_file() else 0
        except FileNotFoundError:
            pass
    return total


def is_full(name, size):
    limit = json.loads((STATE / "clients" / f"{name}.json").read_text()).get("max_gb")
    return bool(limit) and size >= limit * 10**9


def enforce_limits(sizes):
    """Tiap menit. Satu klien yang dibajak tidak boleh memenuhi disk dan menghentikan backup klien lain."""
    with open(STATE / "retention.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # sedang membuang backup lama; penolakan sementara diatur di sana
        for name, size in sizes.items():
            allow(name, not is_full(name, size))


def base_url(cfg):
    return f"https://{'[' + cfg['host'] + ']' if ':' in cfg['host'] else cfg['host']}:{cfg['port']}/"


def cmd_accept_copies(a):
    """Dijalankan di server KEDUA: buat akun append-only untuk menerima salinan dari server utama."""
    cfg = config()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", a.name):
        die("names may only use lowercase letters, digits and hyphens")
    user = f"copies_{a.name}"  # garis bawah tidak boleh ada di nama klien, jadi tidak mungkin bentrok
    if any(line.startswith(user + ":") for line in (STATE / "htpasswd").read_text().splitlines()):
        die(f"{a.name} is already registered")
    password = secrets.token_hex(24)
    add_login(user, password)
    json.dump({"type": "server", "url": base_url(cfg), "user": user, "password": password,
               "cacert": (STATE / "tls.crt").read_text()}, a.out_file, indent=1)
    a.out_file.close()
    audit("accept", info=a.name)
    print(f"Ready to receive copies from {a.name}. Move {a.out} to the main server, then run there:\n"
          f"sudo vrap-server offsite-setup --server {Path(a.out).name}")


def folder_conf(path):
    root = Path(path)
    if not root.is_absolute() or not root.is_dir():
        die("--folder must be the full path of an existing folder")
    if root.stat().st_dev == STATE.stat().st_dev:
        die(f"{root} is on the same disk as the main backups; mount the other disk or NAS first")
    if not os.access(root, os.W_OK):
        die(f"{root} is not writable. Allow it with: sudo chown vrap: {root}")
    mark = root / stores.FolderStore.MARK
    return {"type": "folder", "path": str(root), "id": mark.read_text() if mark.exists() else secrets.token_hex(16)}


def s3_conf(a):
    if not (a.endpoint and a.region and a.bucket and a.credentials):
        die("choose one: --server FILE, --folder FOLDER, or for S3: --endpoint, --region, --bucket and --credentials")
    creds = dict(line.split("=", 1) for line in a.credentials_text.split() if "=" in line)
    if not creds.get("access_key") or not creds.get("secret_key"):
        die("the credentials file needs the lines access_key=... and secret_key=...")
    if a.retain_days < 2:
        die("--retain-days must be at least 2")
    return {"type": "s3", "endpoint": a.endpoint.rstrip("/"), "region": a.region, "bucket": a.bucket, "retain_days": a.retain_days,
            "access_key": creds["access_key"], "secret_key": creds["secret_key"]}


def cmd_offsite_setup(a):
    config()
    if sum(map(bool, (a.server, a.folder, a.endpoint))) > 1:
        die("choose only one kind of storage")
    try:
        if a.server:
            conf = json.loads(a.server_text)
            if conf.get("type") != "server":
                die("the --server file must come from: vrap-server accept-copies")
        else:
            conf = folder_conf(a.folder) if a.folder else s3_conf(a)
        store = stores.connect(conf)
        store.prove()
    except (S3Error, ValueError, KeyError, OSError) as e:
        die(f"second storage rejected: {e}")
    make_dirs()  # server lama yang di-upgrade belum punya folder offsite
    with lock(STATE / "offsite.lock"):
        confs = offsite_confs()
        old = confs.get(conf["type"])
        if old and stores.target(old) != stores.target(conf):  # catatan lama tidak berlaku di tempat baru
            for p in (STATE / "offsite" / conf["type"]).glob("*.json"):
                p.unlink()
        write_json(STATE / "offsite.json", confs | {conf["type"]: conf})
    audit("copy_on", info=conf["type"])
    print({"s3": f"Lock proven: the test object could not be deleted. Copies are locked for {conf.get('retain_days')} days.",
           "server": "Protection proven: the second server refuses deletion. Keep the admin access of the two servers different.",
           "folder": "WARNING: this disk is NOT locked. The copy protects against disk failure, not against an attacker who takes over this server."}[conf["type"]]
          + "\nCopy now: sudo systemctl start vrap-offsite\nThen create the recovery kit: sudo vrap-server recovery-kit --out FILE")


def cmd_offsite_remove(a):
    config()
    with lock(STATE / "offsite.lock"):
        confs = offsite_confs()
        if a.kind not in confs:
            die(f"no copy of kind {a.kind}; active: {', '.join(confs) or '-'}")
        del confs[a.kind]
        shutil.rmtree(STATE / "offsite" / a.kind, ignore_errors=True)
        write_json(STATE / "offsite.json", confs) if confs else (STATE / "offsite.json").unlink()
    audit("copy_off", info=a.kind)
    print(f"Stopped copying to {a.kind}. The copies already there were not deleted. Create the recovery kit again.")


def gigabytes(text):
    v = float(text)
    if not 0 <= v < 1e6:
        raise ValueError
    return int(v) if v == int(v) else v


def cmd_limit(a):
    config()
    if a.name not in clients():
        die(f"client {a.name} does not exist")
    c = json.loads((STATE / "clients" / f"{a.name}.json").read_text())
    if a.max_gb is not None:
        c["max_gb"] = a.max_gb or None
    if a.keep:
        try:
            c["keep"] = [int(x) for x in a.keep.split(",")]
            full, daily, monthly = c["keep"]
        except ValueError:
            die("--keep needs three numbers of days, for example 2,30,365")
        if not 1 <= full <= daily <= monthly:
            die("--keep must go from small to large, starting at 1 or more")
    if a.max_gb is not None or a.keep:
        change_client(a.name, lambda x: x.update({k: c[k] for k in ("max_gb", "keep") if k in c}))
        audit("limit", a.name, info=f"{c.get('max_gb') or 'no limit'} GB, keep {','.join(map(str, c.get('keep', retention.KEEP)))}")
    size = used(a.name)
    enforce_limits({a.name: size})
    full, daily, monthly = c.get("keep", retention.KEEP)
    print(f"{a.name}: {size / 1e9:.1f} GB used, {f"limit {c['max_gb']} GB" if c.get('max_gb') else 'no limit'}.\n"
          f"Keeps every backup for {full} days, then one per day up to {daily} days, then one per month up to {monthly} days.")


def receiving(repo):
    """Agent memasang kunci selama mengirim, dan memperbaruinya tiap lima menit."""
    return any(time.time() - p.stat().st_mtime < 1800 for p in (repo / "locks").glob("*"))


def cmd_prune(a):
    """Buang backup lama. Hanya server yang bisa; agent tetap tidak punya jalan untuk menghapus."""
    config()
    use_disk_tmp()
    failed = False
    with lock(STATE / "retention.lock"), lock(STATE / "verify.lock", wait=True), lock(STATE / "offsite.lock", wait=True):
        for name in clients():
            repo, c = STATE / "repos" / name, json.loads((STATE / "clients" / f"{name}.json").read_text())
            snaps = server_snapshots(repo)
            drop = retention.choose(snaps, {r["snapshot"]: r["verdict"] for r in load_reports(name)}, c.get("keep", retention.KEEP))
            print(f"{name}: {len(drop)} of {len(snaps)} backups can be removed" + (" (dry run)" if a.dry_run else ""))
            if a.dry_run or not drop:
                continue
            size = used(name)
            try:
                # Backup yang masuk bersamaan bisa merujuk data yang sedang dibuang, jadi klien ini ditolak dulu sebentar.
                allow(name, False)
                time.sleep(1)
                if receiving(repo):
                    print("  skipped: a backup is arriving, will try again tomorrow")
                    continue
                before = {r for s in offsite.STAGES for r in offsite.repo_files(repo, s)}
                restic(repo, c["key"], "unlock", "--remove-all")
                restic(repo, c["key"], "forget", "--prune", "--max-repack-size", "2G", *drop)
                if "folder" in offsite_confs():  # salinan di disk ikut dirapikan; yang terkunci memang tidak bisa
                    gone = before - {r for s in offsite.STAGES for r in offsite.repo_files(repo, s)}
                    write_json(STATE / f"pruned-{name}.json", sorted(gone | set(load(f"pruned-{name}.json", []))))
                size, now = used(name), size
                print(f"  removed, {(now - size) / 1e6:.0f} MB freed")
            except (RuntimeError, OSError) as e:
                print(f"WARNING: {name} could not be pruned: {e}")
                failed = True
            finally:
                allow(name, not is_full(name, size))
    sys.exit(1 if failed else 0)


def cmd_offsite_sync(a):
    config()
    confs = offsite_confs() or die("no second copy is set up; see: vrap-server offsite-setup --help")
    failed = False
    with lock(STATE / "offsite.lock"):
        for kind, conf in confs.items():  # satu tempat yang bermasalah tidak menghentikan yang lain
            for name in clients():
                try:
                    sent, renewed = offsite.sync(conf, name, STATE / "repos" / name, copy_file(kind, name), load(f"pruned-{name}.json", []))
                    print(f"{name} -> {kind}: {sent} new files copied, {renewed} locks extended")
                    if kind == "folder":
                        (STATE / f"pruned-{name}.json").unlink(missing_ok=True)
                except (S3Error, ValueError, OSError) as e:
                    print(f"WARNING: {name} could not be copied to {kind}: {e}")
                    failed = True
    sys.exit(1 if failed else 0)


KIT_FILES = ("server.json", "offsite.json", "notify.json", "htpasswd", "tls.crt", "tls.key")


def kit_content():
    files = [STATE / n for n in KIT_FILES if (STATE / n).exists()] + sorted((STATE / "clients").glob("*.json"))
    kit = {str(p.relative_to(STATE)): p.read_text() for p in files}
    # Klien yang sedang ditolak tidak membuat kit usang, dan harus diterima lagi di server baru.
    return kit | {"htpasswd": re.sub(r"(?m)^#", "", kit["htpasswd"])}


def kit_digest():
    return hashlib.sha256(json.dumps(kit_content(), sort_keys=True).encode()).hexdigest()


def cmd_recovery_kit(a):
    config()
    json.dump({"version": 1, "created": time.time(), "files": kit_content()}, a.out_file, indent=1)
    a.out_file.close()
    write_private(STATE / "kit.sha256", kit_digest())
    audit("kit")
    print(f"Recovery kit saved: {a.out}\nIt unlocks EVERY client backup. Keep it off this server "
          "(for example on an encrypted USB drive in a safe), then delete it here.\nCreate it again whenever a client is added.")


def cmd_offsite_restore(a):
    if (STATE / "server.json").exists():
        die("this server is already set up; rebuilding only works on a new, empty server")
    try:
        kit = json.loads(a.kit_text)
        files = kit["files"]
        confs = json.loads(files["offsite.json"])
        if "type" in confs or "endpoint" in confs:  # kit sebelum 0.10
            confs = {confs.get("type", "s3"): confs}
        # Yang terkunci didahulukan: peretas yang menghancurkan server lama tidak bisa mengubahnya.
        kind = a.source or next(k for k in ("server", "s3", "folder") if k in confs)
        conf = confs[kind]
    except (ValueError, KeyError, StopIteration) as e:
        die(f"invalid recovery kit, or it does not contain the requested copy: {e!r}")
    print(f"Restoring from: {kind}")
    names = [re.fullmatch(r"clients/([a-z0-9][a-z0-9-]*)\.json", n) for n in files]
    if any(not m and n not in KIT_FILES for m, n in zip(names, files)):
        die("the recovery kit contains an unknown file")
    make_dirs()
    for name in (m[1] for m in names if m):
        repo = STATE / "repos" / name
        if repo.exists():  # sisa percobaan pemulihan yang terputus; server.json belum ada, jadi aman diulang
            shutil.rmtree(repo)
        try:
            n, bad = offsite.restore(conf, name, repo, copy_file(kind, name))
        except (S3Error, ValueError, OSError) as e:
            die(f"restoring {name} failed: {e}. Run the same command again to retry"
                + (f", or use --from {' / '.join(k for k in confs if k != kind)}." if len(confs) > 1 else "."))
        print(f"{name}: {n} files restored" + (f", {bad} fake or damaged versions ignored" if bad else ""))
    if "notify.json" in files:  # pengirim baru dianggap mati bila satu jam ke depan belum juga berjalan
        write_json(STATE / "notify-state.json", {"run": time.time()})
    for n in sorted(files, key=lambda n: n == "server.json"):  # server.json terakhir: penanda selesai
        write_private(STATE / n, files[n])
    write_private(STATE / "kit.sha256", kit_digest())  # kit yang baru dipakai masih berlaku
    print("Done. Start it: sudo systemctl restart vrap-server\nTest the result: sudo systemctl start vrap-verify")


def cmd_report(a):
    config()
    src = STATE / "reports" / f"{a.client}.html"
    if a.client not in clients() or not src.exists():
        die("no report yet; run verify first")
    lang.set(a.lang)
    a.out_file.write(render(load_reports(a.client), load("branding.json", {}), a.client))
    a.out_file.close()
    print(f"Report saved: {a.out}")


def cmd_branding(a):
    """Nama MSP, kontak, zona waktu, dan nama resmi klien untuk laporan. Bukan rahasia, jadi tidak masuk recovery kit."""
    config()
    for v in (a.name, a.contact, a.client_name):
        if v is not None and (len(v) > 100 or not v.isprintable()):
            die("use at most 100 characters on one line")
    if (a.client is None) != (a.client_name is None):
        die("--client and --client-name must be used together")
    if a.client is not None and a.client not in clients():
        die(f"unknown client: {a.client}")
    if a.timezone:
        try:
            ZoneInfo(a.timezone)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            die(f"unknown timezone: {a.timezone}; example: Asia/Singapore")

    def fn(b):
        b |= {k: v for k, v in (("name", a.name), ("contact", a.contact), ("timezone", a.timezone)) if v is not None}
        if a.client:
            b["clients"][a.client] = a.client_name
    b = change_brand(fn)
    if any(v is not None for v in (a.name, a.contact, a.timezone, a.client)):
        audit("branding", a.client or "")
    print(f"Name:     {b.get('name') or '-'}\nContact:  {b.get('contact') or '-'}\nTimezone: {b['timezone']}")
    for k, v in sorted(b["clients"].items()):
        print(f"Client:   {k} = {v}")


def cmd_doctor(a):
    ok = True
    use_disk_tmp()
    for name, good in (("PostgreSQL", Path(PG_BIN, "postgres").exists()), ("bubblewrap", bool(shutil.which("bwrap"))),
                       ("openssl", bool(shutil.which("openssl"))), ("restic", (BIN / "restic").exists()),
                       ("rest-server", (BIN / "rest-server").exists())):
        print(f"{'OK  ' if good else 'FAIL'} {name}")
        ok &= good
    if ok:
        # Tanpa data, lab harus sampai tahap restore; berhenti lebih awal berarti sandbox bermasalah.
        err = restore_in_sandbox(STATE, {"checks": []}, 60).get("error", "")
        good = err.startswith("restore:")
        print(f"{'OK  ' if good else 'FAIL'} lab sandbox{'' if good else ': ' + message(err)}")
        ok &= good
    pid = json.loads((STATE / "server.json").read_text()).get("mssql_pid") if (STATE / "server.json").exists() else None
    if ok and pid:
        err = restore_in_sandbox(STATE / "baseline", {"checks": [], "engine": "mssql", "mssql_pid": pid}, 240).get("error", "")
        ok = err.startswith("restore:")
        print(f"{'OK  ' if ok else 'FAIL'} SQL Server lab{'' if ok else ': ' + message(err)}")
    sys.exit(0 if ok else 1)


def enter_lab_profile():
    """Ubuntu 24.04+ memblokir sandbox lab tanpa profil AppArmor. Layanan systemd sudah memakainya; perintah manual belum."""
    try:
        if (os.geteuid() == 0 and shutil.which("aa-exec")
                and Path("/proc/self/attr/current").read_text().strip("\0\n") == "unconfined"
                and "\nvrap-lab " in "\n" + Path("/sys/kernel/security/apparmor/profiles").read_text()):
            os.execvp("aa-exec", ["aa-exec", "-p", "vrap-lab", "--", *sys.argv])
    except OSError:
        pass  # tanpa AppArmor tidak ada yang perlu dimasuki


def main():
    p = argparse.ArgumentParser(prog="vrap-server", description="Backup server with automated recovery tests")
    s = p.add_subparsers(dest="cmd", required=True)
    c = s.add_parser("init", help="set up this server")
    c.add_argument("--host", required=True, help="domain name or IP that agents connect to")
    c.add_argument("--port", type=int, default=8443)
    c.add_argument("--max-size-gb", type=int, help="total storage limit")
    c = s.add_parser("renew-client", help="new enrollment file for an existing client (replacement machine or leaked password)")
    c.add_argument("name")
    c.add_argument("--out", required=True)
    c = s.add_parser("add-client", help="register a new client")
    c.add_argument("name")
    c.add_argument("--tables", help="required tables, separated by commas; leave out for folders only")
    c.add_argument("--engine", choices=("files", "postgres", "mssql"), help="files: folders only, Linux or Windows (default without --tables); mssql is for the Windows agent")
    c.add_argument("--rto", type=int, default=3600, help="recovery time target (seconds)")
    c.add_argument("--every-hours", type=int, default=1, help="hours between backups, 1 to 24 (default: 1)")
    c.add_argument("--max-age-hours", type=int, help="backup age that counts as overdue (default: backup interval + 2)")
    c.add_argument("--max-gb", type=gigabytes, default=20, help="storage limit for this client (default: 20)")
    c.add_argument("--out", required=True, help="enrollment file for the agent")
    c = s.add_parser("mssql-setup", help="set up the SQL Server lab for Windows clients")
    c.add_argument("--edition", required=True, help="Developer (testing only), Express, Standard, ..., or a product key")
    c.add_argument("--accept-eula", action="store_true", help="accept the Microsoft SQL Server license terms")
    s.add_parser("serve", help="run the backup server (used by systemd)")
    c = s.add_parser("verify", help="recovery-test every new backup")
    c.add_argument("client", nargs="?")
    c.add_argument("--retest", action="store_true", help="test the latest backup again")
    s.add_parser("status", help="summary of all clients")
    c = s.add_parser("branding", help="your company name, contact and timezone for reports")
    c.add_argument("--name", help="your company name, shown at the top of reports")
    c.add_argument("--contact", help="for example an email address or phone number")
    c.add_argument("--timezone", help="for example Asia/Singapore (default: UTC)")
    c.add_argument("--client", help="client to give an official name")
    c.add_argument("--client-name", help="the client's official name in reports")
    c.set_defaults(f=cmd_branding)
    c = s.add_parser("report", help="export an HTML report")
    c.add_argument("client")
    c.add_argument("--out", required=True)
    c.add_argument("--lang", choices=LANGS, default="en", help="report language")
    c = s.add_parser("offsite-setup", help="choose a second copy location: another server, a disk/NAS, or S3 cloud")
    c.add_argument("--server", help="file from 'vrap-server accept-copies' on the second server")
    c.add_argument("--folder", help="a mounted disk, USB drive or NAS; NOT locked")
    c.add_argument("--endpoint", help="S3: for example https://s3.ap-southeast-1.amazonaws.com")
    c.add_argument("--region", help="S3")
    c.add_argument("--bucket", help="S3: bucket with Object Lock enabled")
    c.add_argument("--credentials", help="S3: file with access_key=... and secret_key=...")
    c.add_argument("--retain-days", type=int, default=30, help="S3: lock period; it CANNOT be undone")
    c = s.add_parser("accept-copies", help="make this server a second copy location for another VRAP server")
    c.add_argument("name", help="name of the main server")
    c.add_argument("--out", required=True)
    s.add_parser("offsite-sync", help="copy new backups to the second storage")
    c = s.add_parser("recovery-kit", help="export every key needed to rebuild the server")
    c.add_argument("--out", required=True)
    c = s.add_parser("offsite-restore", help="rebuild an empty server from a second copy")
    c.add_argument("--kit", required=True)
    c.add_argument("--from", dest="source", choices=tuple(stores.STORES), help="copy to use (default: a locked one first)")
    c = s.add_parser("offsite-remove", help="stop copying to one location")
    c.add_argument("kind", choices=tuple(stores.STORES))
    c = s.add_parser("accept-backup", help="a large change in the latest backup was intended: treat it as clean")
    c.add_argument("name")
    c.add_argument("id", help="backup ID, for example 757a9c88")
    c.add_argument("--reason", required=True, help="kept in the audit log and shown in the report")
    c = s.add_parser("limit", help="show or change one client's storage limit and retention")
    c.add_argument("name")
    c.add_argument("--max-gb", type=gigabytes, help="0 means no limit")
    c.add_argument("--keep", metavar="ALL,DAILY,MONTHLY", help="retention in days (default: 2,30,365)")
    c = s.add_parser("prune", help="remove old backups according to retention (runs daily)")
    c.add_argument("--dry-run", action="store_true", help="only show what would happen")
    c = s.add_parser("notify-setup", help="set up email and Telegram alerts")
    c.add_argument("--config", required=True, help="settings file; see the README for an example")
    s.add_parser("notify", help="send any alerts that are due (used by systemd)")
    s.add_parser("publish", help="refresh the dashboard data (used by systemd)")
    c = s.add_parser("manager", help="check sign-ins and permissions for the dashboard (used by systemd)")
    c.add_argument("--socket", help=argparse.SUPPRESS)
    c = s.add_parser("user-add", help="add a person who can sign in to VRAP Manager")
    c.add_argument("email")
    c.add_argument("--name", required=True)
    c.add_argument("--role", choices=accounts.ROLES, required=True, help="owner: exactly one person, sees everything")
    c.add_argument("--clients", help="clients this person can see, separated by commas")
    c.add_argument("--until", help="last day this person can sign in, for example 2027-01-31")
    c = s.add_parser("user-reset", help="new setup code for a lost password or phone")
    c.add_argument("email")
    c = s.add_parser("user-remove", help="remove a person")
    c.add_argument("email")
    c.add_argument("--force", action="store_true", help="allow removing the owner")
    s.add_parser("users", help="list the people who can sign in")
    s.add_parser("notify-try", help="send the test message the dashboard asked for (used by systemd)")
    c = s.add_parser("audit", help="show the audit log")
    c.add_argument("--last", type=int, default=50, help="number of entries (default: 50)")
    c.add_argument("--verify", action="store_true", help="check that no entry was changed or removed")
    c = s.add_parser("dashboard", help="run the web dashboard on 127.0.0.1")
    c.add_argument("--port", type=int, default=8470)
    c.add_argument("--lang", choices=LANGS, default="en", help="initial language; visitors can switch it")
    c.add_argument("--demo", action="store_true", help="sample data without sign-in, for demos")
    s.add_parser("doctor", help="check that this machine is ready")
    a = p.parse_args()
    if a.cmd in ("doctor", "verify", "mssql-setup"):
        enter_lab_profile()
    if a.cmd not in ("serve", "dashboard", "manager"):  # layanan yang menyala terus tidak menyimpan data sementara
        exit_on_signals()
    for arg in ("kit", "credentials", "config", "server"):  # dibaca sebagai pemanggil, sebelum hak root dilepas
        if getattr(a, arg, None):
            try:
                setattr(a, arg + "_text", Path(getattr(a, arg)).read_text())
            except (OSError, UnicodeDecodeError) as e:
                die(f"cannot read {getattr(a, arg)}: {e}")
    if getattr(a, "out", None):  # dibuka sebagai pemanggil, sebelum hak root dilepas
        try:
            a.out_file = os.fdopen(os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w")
        except OSError as e:
            die(f"cannot create {a.out}: {e.strerror}")
    if getattr(a, "out", None):
        # Proses induk tetap pemanggil (mungkin root), supaya file yang gagal ditulis bisa dibersihkan.
        pid = os.fork()
        if pid:
            code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
            if code:
                os.unlink(a.out)
            sys.exit(code and 1)
    drop_root("vrap-web" if a.cmd == "dashboard" else USER)  # dashboard tidak boleh bisa membaca kunci
    globals()["cmd_" + a.cmd.replace("-", "_")](a)
