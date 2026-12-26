"""Agent klien: kumpulkan dump PostgreSQL + file ke folder staging yang konsisten.

Hanya membaca data klien. Tidak ada remote shell dan tidak ada perintah hapus backup.
"""
import hashlib, json, os, shutil, subprocess, time
from pathlib import Path


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def quote_ident(name):
    return ".".join('"' + p.replace('"', '""') + '"' for p in name.split("."))


def dump_postgres(dsn, tables, out):
    """Dump dan hitungan baris memakai snapshot transaksi yang sama."""
    p = subprocess.Popen(["psql", "-XAtq", "-v", "ON_ERROR_STOP=1", dsn], text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def ask(sql):
        try:
            p.stdin.write(sql + "\n")
            p.stdin.flush()
        except BrokenPipeError:
            pass  # psql sudah berhenti; alasannya dibaca dari stderr di bawah
        line = p.stdout.readline().strip()
        if not line:
            p.stdin.close()
            raise RuntimeError("PostgreSQL: " + p.stderr.read().strip()[-400:])
        return line

    try:
        snap = ask("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; SELECT pg_export_snapshot();")
        counts = {t: int(ask(f"SELECT count(*) FROM {quote_ident(t)};")) for t in tables}
        # Tanpa kompresi: Restic yang memadatkan, dan hanya bagian yang berubah yang dikirim serta disimpan.
        subprocess.run(["pg_dump", "-Fc", "-Z0", "--no-owner", "--no-acl", f"--snapshot={snap}",
                        "-f", str(out), dsn], check=True)
        return counts
    finally:
        try:
            p.stdin.close()
        except BrokenPipeError:
            pass
        p.wait()
        p.stdout.close()
        p.stderr.close()


def collect(cfg, staging):
    """cfg: client, dsn, tables, files_dir. staging harus belum ada."""
    staging = Path(staging)
    staging.mkdir(mode=0o700)
    counts = dump_postgres(cfg["dsn"], cfg["tables"], staging / "db.dump")
    shutil.copytree(cfg["files_dir"], staging / "files", symlinks=True)
    if os.geteuid() == 0:  # copytree tidak membawa pemilik; tanpa ini aplikasi bisa gagal membaca hasil pemulihan
        src = Path(cfg["files_dir"])
        for p in (staging / "files", *(staging / "files").rglob("*")):
            try:
                st = os.lstat(src / p.relative_to(staging / "files"))
            except FileNotFoundError:
                continue  # terhapus oleh aplikasi sesudah disalin
            os.lchown(p, st.st_uid, st.st_gid)
            if not p.is_symlink():
                os.chmod(p, st.st_mode & 0o7777)  # chown menghapus setuid/setgid
    hashes = {str(p.relative_to(staging)): sha256(p) for p in sorted(staging.rglob("*"))
              if p.is_file() and not p.is_symlink()}
    manifest = {"client": cfg["client"], "created": time.time(), "row_counts": counts,
                "sha256": hashes}
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=1))
    os.chmod(staging / "manifest.json", 0o600)
    return manifest
