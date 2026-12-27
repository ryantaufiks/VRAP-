"""Agent klien: kumpulkan folder, dan dump PostgreSQL bila ada, ke folder staging yang konsisten.

Hanya membaca data klien. Tidak ada remote shell dan tidak ada perintah hapus backup.
"""
import hashlib, json, os, shutil, subprocess, time
from pathlib import Path

from . import folders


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


def sources(cfg):
    """[(nama di dalam backup, folder)]. Pengaturan sebelum 0.16 punya satu folder tanpa nama."""
    return [(f["name"], f["path"]) for f in cfg["folders"]] if "folders" in cfg else [("", cfg["files_dir"])]


def gb(n):
    return f"{n / 1e9:.1f} GB" if n >= 1e8 else f"{n / 1e6:.1f} MB"


def collect(cfg, staging):
    """cfg: client, folders atau files_dir, exclude, dan bila ada database: dsn, tables. staging harus belum ada."""
    staging, skip, only = Path(staging), cfg.get("exclude", ()), not cfg.get("dsn")
    need = sum(folders.size(path, skip) for _n, path in sources(cfg))
    free = shutil.disk_usage(staging.parent).free
    if need * 1.05 > free:
        raise RuntimeError(f"not enough free space for the temporary copy: {gb(need)} needed, {gb(free)} free in {staging.parent}")
    staging.mkdir(mode=0o700)
    counts = {} if only else dump_postgres(cfg["dsn"], cfg["tables"], staging / "db.dump")
    left = []
    if "folders" in cfg:
        (staging / "files").mkdir(mode=0o700)
    for name, path in sources(cfg):
        # Bersama database, satu file yang tidak terbaca bisa merusak aplikasinya, jadi backup digagalkan.
        left += [f"{name}/{r}" for r in folders.copy(path, staging / "files" / name, skip, strict=not only)]
    hashes = {str(p.relative_to(staging)): sha256(p) for p in sorted(staging.rglob("*"))
              if p.is_file() and not p.is_symlink()}
    manifest = {"client": cfg["client"], "created": time.time(), "row_counts": counts, "sha256": hashes, "skipped": sorted(left)[:1000]}
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=1))
    os.chmod(staging / "manifest.json", 0o600)
    return manifest
