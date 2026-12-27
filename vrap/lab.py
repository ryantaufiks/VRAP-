"""Lab restore di sisi server. Hasil restore diperlakukan sebagai data tidak tepercaya."""
import json, math, shutil, subprocess, tempfile, time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from .agent import quote_ident, sha256

PG_BIN = str(max(Path("/usr/lib/postgresql").glob("[0-9]*/bin"), key=lambda p: int(p.parent.name),
                 default="/usr/lib/postgresql/none/bin"))  # versi terbaru yang terpasang
INNER = Path(__file__).with_name("lab_inner.py")
_ROOT = Path(__file__).resolve().parent.parent
_DEV = not (_ROOT / "bin").is_dir()  # pengembangan; bila terpasang, semuanya ada di folder paket
MSSQL_INNER = _ROOT / (".tools/bin" if _DEV else "bin") / "vrap-mssql"
MSSQL_STUB = _ROOT / (".tools/mssql-stub" if _DEV else "mssql-stub")
MSSQL = _ROOT / ".tools/x-mssql/opt/mssql" if _DEV else Path("/opt/mssql")
# Format yang memang berentropi tinggi, supaya tidak dianggap terenkripsi.
COMPRESSED = {".zip", ".gz", ".jpg", ".jpeg", ".png", ".pdf", ".docx", ".xlsx", ".pptx", ".mp4", ".7z"}
# Awal file yang sah untuk format di atas. Nama yang tertukar (JPG berisi PNG) tetap sah; data acak tidak.
MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\x1f\x8b", b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF", b"BM",
         b"7z\xbc\xaf\x27\x1c", b"Rar!", b"BZh", b"\xfd7zXZ", b"\x28\xb5\x2f\xfd",
         b"\xd0\xcf\x11\xe0",  # Office lama, dan .docx/.xlsx yang diberi sandi
         b"II*\0", b"MM\0*",
         b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"OggS", b"fLaC", b"\x1a\x45\xdf\xa3",  # musik dan video
         b"wOFF", b"wOF2", b"PACK", b"\x78\x01", b"\x78\x9c", b"\x78\xda",  # huruf web, Git, dan data zlib
         b"MZ", b"\x7fELF", b"!<arch>", b"\x04\x22\x4d\x18", b"\x03\xd9\xa2\x9a", b"SQLite format 3")  # program, LZ4, KeePass, SQLite
MP4 = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide"}  # MP4 dan HEIC: penandanya mulai byte ke-5
RANDOM, PLAIN = 7.5, 7.0   # entropi per byte: data acak mendekati 8, teks dan database biasa jauh di bawah 7
SPOTS, SPOT = 8, 4096      # titik yang diintip di sepanjang file, termasuk ujungnya
FEW = 3                    # satu-dua file yang berubah sifat masih wajar
MANY = 10                  # di folder pribadi, file baru yang acak atau perubahan massal baru berarti mulai jumlah ini


def quote_mssql(name):
    return ".".join("[" + p.replace("]", "]]") + "]" for p in name.split("."))


def entropy(data):
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values()) if n else 0.0


def look(path):
    """(entropi awal file, entropi tertinggi di sepanjang file, awal file dikenal). Ransomware cepat hanya mengacak sebagian file."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(1 << 16)
        first = peak = entropy(head)
        if size > len(head):
            for i in range(1, SPOTS + 1):
                f.seek((size - SPOT) * i // SPOTS)
                peak = max(peak, entropy(f.read(SPOT)))
    return round(first, 2), round(peak, 2), head.startswith(MAGIC) or head[4:8] in MP4 or b"%PDF" in head[:1024]


def inventory(root):
    """Dihitung ulang oleh server; manifest dari agent tidak dipercaya untuk ini."""
    inv = {}
    for p in sorted((root / "files").rglob("*")):
        if p.is_file() and not p.is_symlink():
            first, peak, known = look(p)
            inv[str(p.relative_to(root))] = {
                "sha256": sha256(p), "size": p.stat().st_size, "entropy": first, "peak": peak, "known": known}
    return inv


def decoys(inv, path):
    """Klien dengan beberapa folder punya umpan yang sama di tiap folder: files/<folder>/<nama>."""
    name = path.rpartition("/")[2]
    return [p for p in inv if p.rpartition("/")[2] == name]


def random_files(inv, baseline, mixed):
    """File yang isinya tampak acak dan bukan format yang memang padat.

    mixed: folder pribadi atau folder kerja. Di sana wajar ada beberapa file terenkripsi, jadi yang dicari adalah perubahannya."""
    odd = lambda i: i["entropy"] > RANDOM and i["size"] >= 1024 and not i["known"]
    if not mixed:
        return [p for p, i in inv.items() if i["entropy"] > RANDOM and i["size"] >= 1024
                and (Path(p).suffix.lower() not in COMPRESSED or not i["known"])]
    high = [p for p, i in inv.items() if odd(i)]
    if not baseline:
        return high if len(high) >= max(FEW, len(inv) * .1) else []
    turned = [p for p in high if p in baseline and not odd(baseline[p])]
    new = [p for p in high if p not in baseline]
    return turned * (len(turned) >= FEW) + new * (len(new) >= max(MANY, len(baseline) * .02))


def ransomware_signals(inv, baseline, canaries, max_changed=0.5, mixed=False):
    signals = []
    for path, digest in canaries.items():
        now, before = decoys(inv, path), decoys(baseline or {}, path)
        signals += [f"file umpan hilang: {p}" for p in sorted(set(before) - set(now)) or ([] if now else [path])]
        signals += [f"file umpan berubah: {p}" for p in sorted(now) if inv[p]["sha256"] != digest]
    high = random_files(inv, baseline, mixed)
    if high:
        signals.append(f"{len(high)} file tampak terenkripsi, contoh: {high[0]}")
    if baseline:
        # Titik bersih dari versi lama belum mencatat "peak"; file itu dilewati sampai ada titik bersih baru.
        partly = [p for p in inv.keys() & baseline.keys() - set(high) if inv[p]["peak"] > RANDOM
                  and baseline[p].get("peak", 8) < PLAIN]
        if len(partly) >= FEW:
            signals.append(f"{len(partly)} file mendadak berisi data acak, contoh: {min(partly)}")
        # laporan.txt hilang dan laporan.txt.xyz atau laporan.zip muncul.
        new = {q for p in inv.keys() - baseline.keys() for q in (str(Path(p).with_suffix("")), p.rpartition(".")[0])}
        renamed = [p for p in baseline.keys() - inv.keys() if p in new or str(Path(p).with_suffix("")) in new]
        if len(renamed) >= FEW and len(renamed) / len(baseline) >= .2:
            signals.append(f"{len(renamed)} file berganti ekstensi, contoh: {min(renamed)}")
        changed = [p for p in baseline if p not in inv or inv[p]["sha256"] != baseline[p]["sha256"]]
        if len(changed) / len(baseline) > max_changed and len(changed) >= (MANY if mixed else 1):
            signals.append(f"{len(changed)}/{len(baseline)} file berubah atau hilang sejak titik bersih terakhir")
    return signals


def changes(inv, baseline):
    """Jumlah file baru, berubah, atau hilang sejak titik bersih terakhir; None bila belum ada pembandingnya."""
    return sum(p not in inv or p not in baseline or inv[p]["sha256"] != baseline[p]["sha256"] for p in inv.keys() | baseline.keys()) if baseline else None


@contextmanager
def scratch():
    """Folder database sekali pakai. Saat dihentikan paksa, proses di sandbox bisa masih menulis sesaat, jadi penghapusannya diulang."""
    d = tempfile.mkdtemp(prefix="rp-db-")
    try:
        yield d
    finally:
        for i in range(50):
            try:
                shutil.rmtree(d)
                break
            except FileNotFoundError:
                break
            except OSError:
                if i == 49:
                    raise
                time.sleep(.1)


def restore_in_sandbox(root, policy, timeout):
    """policy: checks, engine (postgres/mssql), dan mssql_pid (edisi yang lisensinya disetujui operator)."""
    mssql = policy.get("engine") == "mssql"
    if mssql and not (MSSQL / "bin/sqlservr").exists():
        return {"error": f"SQL Server tidak terpasang di {MSSQL}", "steps": {}, "checks": []}
    if mssql and not policy.get("mssql_pid"):
        return {"error": "SQL Server belum disiapkan; jalankan vrap-server mssql-setup", "steps": {}, "checks": []}
    # Database hasil pulih ada di disk (TMPDIR), bukan di memori: ukurannya bisa jauh melebihi RAM server.
    with tempfile.NamedTemporaryFile("w", suffix=".json") as pol, scratch() as db:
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
    problems, signals, inv, manifest, left = [], [], {}, {}, []
    only = policy.get("engine") == "files"
    result = {"steps": {}, "checks": []}
    try:
        manifest = json.loads((root / "manifest.json").read_text())
        # Satu angka (PostgreSQL), atau [terendah, tertinggi] selama backup berjalan (SQL Server).
        counts = {str(t): tuple(map(int, n if isinstance(n, list) else (n, n))) for t, n in manifest["row_counts"].items()}
        if any(len(n) != 2 for n in counts.values()):
            raise ValueError("row_counts")
        hashes = dict(manifest["sha256"])
        left = [str(p)[:200] for p in manifest.get("skipped") or []]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        problems.append(f"manifest tidak valid: {e!r}")
    else:
        actual = {str(p.relative_to(root)): sha256(p) for p in root.rglob("*")
                  if p.is_file() and not p.is_symlink() and p != root / "manifest.json"}
        bad = sorted(k for k in hashes.keys() | actual.keys() if hashes.get(k) != actual.get(k))
        if bad:
            problems.append(f"{len(bad)} file tidak cocok dengan manifest, contoh: {bad[0]}")
        inv = inventory(root)
        signals = ransomware_signals(inv, baseline, policy.get("canaries", {}), mixed=only)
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
        if only:  # tanpa database: tiap file sudah dihitung ulang di atas dan dicocokkan dengan catatan agent
            result["checks"] = [{"name": "file sama dengan catatan", "expect": len(hashes), "got": str(len(hashes) - len([b for b in bad if b in hashes])), "ok": not bad}]
            if not inv:
                problems.append("tidak ada file di backup ini")
        result = result if only else restore_in_sandbox(root, {"checks": checks, "engine": policy.get("engine"), "mssql_pid": policy.get("mssql_pid")},
                                    policy.get("timeout", 300))
        if result.get("error"):
            problems.append(result["error"])
        if not only:
            problems += [f"pemeriksaan gagal: {c['name']} (harap {c['expect']}, dapat {c['got']})"
                         for c in result["checks"] if not c["ok"]]
    rto = round(transfer_seconds + time.monotonic() - start, 2)
    if rto > policy["rto_seconds"]:
        problems.append(f"RTO terlampaui: {rto} > {policy['rto_seconds']} detik")
    return {"client": manifest.get("client"), "backup_time": manifest.get("created"),
            "tested_at": time.time(), "verdict": "GAGAL" if problems else "CURIGA" if signals else "LULUS",
            "rto_seconds": rto, "rto_target": policy["rto_seconds"], "steps": result["steps"],
            "checks": result["checks"], "problems": problems, "signals": signals, "files": len(inv), "skipped": left, "changed": changes(inv, baseline) if inv else None, "inventory": inv}
