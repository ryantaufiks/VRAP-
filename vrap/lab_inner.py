"""Berjalan DI DALAM sandbox: nyalakan PostgreSQL kosong, restore, jalankan pemeriksaan."""
import json, os, subprocess, sys, time

PG = sys.argv[1]
policy = json.load(open("/policy.json"))
env = {"PATH": f"{PG}:/usr/bin", "PGHOST": "/tmp", "PGUSER": "lab", "LC_ALL": "C.UTF-8"}
out = {"steps": {}, "checks": []}


def run(name, *cmd):
    t = time.monotonic()
    r = subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    out["steps"][name] = round(time.monotonic() - t, 2)
    if r.returncode:
        out["error"] = f"{name}: {r.stderr[-800:]}"
        if "unsupported version" in r.stderr:  # format dump klien lebih baru dari pg_restore di lab
            major = PG.rstrip("/").split("/")[-2]
            out["error"] = f"PostgreSQL klien lebih baru dari lab (versi {major}); pasang versi yang sama atau lebih baru di server VRAP"
        print(json.dumps(out))
        sys.exit(0)


# Database sekali pakai: tanpa fsync dan dengan WAL minimal, supaya data besar pulih secepat mungkin.
FAST = ("-c fsync=off -c synchronous_commit=off -c full_page_writes=off -c wal_level=minimal -c max_wal_senders=0 "
        "-c max_wal_size=2GB -c autovacuum=off")
run("initdb", "initdb", "--no-sync", "-D", "/pg/data", "-U", "lab", "-A", "trust", "-E", "UTF8")
run("start", "pg_ctl", "-D", "/pg/data", "-w", "-l", "/tmp/pg.log",
    "-o", "-c listen_addresses='' -k /tmp " + FAST, "start")
run("createdb", "createdb", "restored")
run("restore", "pg_restore", "--exit-on-error", "--no-owner", "--no-acl", "-j", str(min(4, os.cpu_count() or 1)), "-d", "restored",
    "/data/db.dump")
for c in policy["checks"]:
    r = subprocess.run(["psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-d", "restored", "-c", c["sql"]],
                       env=env, capture_output=True, text=True)
    got = r.stdout.strip() if r.returncode == 0 else "ERROR: " + r.stderr.strip()[:300]
    out["checks"].append({"name": c["name"], "expect": str(c["expect"]), "got": got,
                          "ok": r.returncode == 0 and got == str(c["expect"])})
subprocess.run(["pg_ctl", "-D", "/pg/data", "-m", "immediate", "stop"], env=env,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(json.dumps(out))
