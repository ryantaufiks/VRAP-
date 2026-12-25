"""Lab restore di sisi server. Hasil restore diperlakukan sebagai data tidak tepercaya."""
import json, math, subprocess, tempfile, time
from collections import Counter
from pathlib import Path

from .agent import quote_ident, sha256

PG_BIN = str(max(Path("/usr/lib/postgresql").glob("[0-9]*/bin"), key=lambda p: int(p.parent.name),
                 default="/usr/lib/postgresql/none/bin"))  # versi terbaru yang terpasang
INNER = Path(__file__).with_name("lab_inner.py")
_ROOT = Path(__file__).resolve().parent.parent
_DEV = not (_ROOT / "bin").is_dir()  # pengembangan; bila terpasang, semuanya ada di folder paket
MSSQL_INNER = _ROOT / (".tools/bin" if _DEV else "bin") / "rap-mssql"
MSSQL_STUB = _ROOT / (".tools/mssql-stub" if _DEV else "mssql-stub")
MSSQL = _ROOT / ".tools/x-mssql/opt/mssql" if _DEV else Path("/opt/mssql")
# Format yang memang berentropi tinggi, supaya tidak dianggap terenkripsi.
COMPRESSED = {".zip", ".gz", ".jpg", ".jpeg", ".png", ".pdf", ".docx", ".xlsx", ".mp4", ".7z"}


def quote_mssql(name):
    return ".".join("[" + p.replace("]", "]]") + "]" for p in name.split("."))


def entropy(path):
    with open(path, "rb") as f:
        data = f.read(1 << 16)
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values()) if n else 0.0


def inventory(root):
    """Dihitung ulang oleh server; manifest dari agent tidak dipercaya untuk ini."""
    inv = {}
    for p in sorted((root / "files").rglob("*")):
        if p.is_file() and not p.is_symlink():
            inv[str(p.relative_to(root))] = {
                "sha256": sha256(p), "size": p.stat().st_size, "entropy": round(entropy(p), 2)}
    return inv


def ransomware_signals(inv, baseline, canaries, max_changed=0.5):
    signals = []
    for path, digest in canaries.items():
        if path not in inv:
            signals.append(f"file umpan hilang: {path}")
        elif inv[path]["sha256"] != digest:
            signals.append(f"file umpan berubah: {path}")
    high = [p for p, i in inv.items() if i["entropy"] > 7.5 and i["size"] >= 1024
            and Path(p).suffix.lower() not in COMPRESSED]
    if high:
        signals.append(f"{len(high)} file tampak terenkripsi, contoh: {high[0]}")
    if baseline:
        changed = [p for p in baseline if p not in inv or inv[p]["sha256"] != baseline[p]["sha256"]]
        if len(changed) / len(baseline) > max_changed:
            signals.append(f"{len(changed)}/{len(baseline)} file berubah atau hilang sejak titik bersih terakhir")
    return signals


def restore_in_sandbox(root, policy, timeout):
    """policy: checks, engine (postgres/mssql), dan mssql_pid (edisi yang lisensinya disetujui operator)."""
    mssql = policy.get("engine") == "mssql"
    if mssql and not (MSSQL / "bin/sqlservr").exists():
        return {"error": f"SQL Server tidak terpasang di {MSSQL}", "steps": {}, "checks": []}
    if mssql and not policy.get("mssql_pid"):
        return {"error": "SQL Server belum disiapkan; jalankan rap-server mssql-setup", "steps": {}, "checks": []}
    # Database hasil pulih ada di disk (TMPDIR), bukan di memori: ukurannya bisa jauh melebihi RAM server.
    with tempfile.NamedTemporaryFile("w", suffix=".json") as pol, tempfile.TemporaryDirectory(prefix="rp-db-") as db:
        json.dump(policy, pol)
        pol.flush()
        cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
               "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr",
               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
               "--symlink", "usr/bin", "/bin", "--ro-bind", "/etc/passwd", "/etc/passwd",
               "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
               "--ro-bind", str(root), "/data", "--ro-bind", pol.name, "/policy.json",
]
        if mssql:
            cmd += ["--ro-bind", str(MSSQL), "/opt/mssql", "--ro-bind", str(MSSQL_STUB), "/stub", "--bind", db, "/var/opt/mssql",
                    "--ro-bind", str(MSSQL_INNER), "/inner", "--ro-bind-try", "/etc/ssl", "/etc/ssl",
                    "--setenv", "PATH", "/usr/bin", "--setenv", "HOME", "/tmp", "--setenv", "LD_LIBRARY_PATH", "/stub",
                    "--setenv", "MSSQL_MEMORY_LIMIT_MB", "2048", "/inner"]
        else:
            cmd += ["--bind", db, "/pg", "--ro-bind", str(INNER), "/inner.py", "/usr/bin/python3", "-I", "/inner.py", PG_BIN]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"error": f"melewati batas {timeout} detik", "steps": {}, "checks": []}
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"error": "sandbox gagal: " + r.stderr[-800:], "steps": {}, "checks": []}


def verify(root, policy, baseline=None, transfer_seconds=0.0):
    """root: folder hasil restore. Mengembalikan laporan dengan verdict LULUS/CURIGA/GAGAL."""
    root = Path(root).resolve()
    start = time.monotonic()
    problems, signals, inv, manifest = [], [], {}, {}
    result = {"steps": {}, "checks": []}
    try:
        manifest = json.loads((root / "manifest.json").read_text())
        # Satu angka (PostgreSQL), atau [terendah, tertinggi] selama backup berjalan (SQL Server).
        counts = {str(t): tuple(map(int, n if isinstance(n, list) else (n, n))) for t, n in manifest["row_counts"].items()}
        if any(len(n) != 2 for n in counts.values()):
            raise ValueError("row_counts")
        hashes = dict(manifest["sha256"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        problems.append(f"manifest tidak valid: {e!r}")
    else:
        actual = {str(p.relative_to(root)): sha256(p) for p in root.rglob("*")
                  if p.is_file() and not p.is_symlink() and p != root / "manifest.json"}
        bad = sorted(k for k in hashes.keys() | actual.keys() if hashes.get(k) != actual.get(k))
        if bad:
            problems.append(f"{len(bad)} file tidak cocok dengan manifest, contoh: {bad[0]}")
        inv = inventory(root)
        signals = ransomware_signals(inv, baseline, policy.get("canaries", {}))
        # Daftar tabel ditentukan server, jadi agent tidak bisa diam-diam menghilangkannya.
        checks = list(policy.get("checks", []))
        for t in policy["tables"]:
            if t in counts:
                lo, hi = counts[t]
                if policy.get("engine") == "mssql":
                    checks.append({"name": f"jumlah baris {t}", "expect": lo if lo == hi else f"{lo} sampai {hi}",
                                   "lo": lo, "hi": hi, "sql": f"SELECT COUNT_BIG(*) FROM {quote_mssql(t)}"})
                else:
                    checks.append({"name": f"jumlah baris {t}", "expect": lo,
                                   "sql": f"SELECT count(*) FROM {quote_ident(t)}"})
            else:
                problems.append(f"tabel wajib tidak ada di manifest: {t}")
        result = restore_in_sandbox(root, {"checks": checks, "engine": policy.get("engine"), "mssql_pid": policy.get("mssql_pid")},
                                    policy.get("timeout", 300))
        if result.get("error"):
            problems.append(result["error"])
        problems += [f"pemeriksaan gagal: {c['name']} (harap {c['expect']}, dapat {c['got']})"
                     for c in result["checks"] if not c["ok"]]
    rto = round(transfer_seconds + time.monotonic() - start, 2)
    if rto > policy["rto_seconds"]:
        problems.append(f"RTO terlampaui: {rto} > {policy['rto_seconds']} detik")
    return {"client": manifest.get("client"), "backup_time": manifest.get("created"),
            "tested_at": time.time(), "verdict": "GAGAL" if problems else "CURIGA" if signals else "LULUS",
            "rto_seconds": rto, "rto_target": policy["rto_seconds"], "steps": result["steps"],
            "checks": result["checks"], "problems": problems, "signals": signals, "inventory": inv}
