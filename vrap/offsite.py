"""Salinan kedua: repo Restic dicerminkan ke penyimpanan lain (lihat stores.py).

Nama file Restic adalah SHA-256 isinya. Penyerang yang memegang kredensial masih bisa menambah versi
sampah atau delete marker, jadi pemulihan memilih versi TERTUA yang isinya cocok dengan namanya.
"""
import hashlib, json, os, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .stores import DAY, connect
from .util import write_json

STAGES = ("config", "keys", "data", "index", "snapshots")  # snapshot terakhir: yang terlihat pasti lengkap


def repo_files(repo, stage):
    root = Path(repo) / stage
    paths = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    return [str(p.relative_to(repo)) for p in paths if stage == "config" or len(p.name) == 64]


def size(repo, rel):
    try:
        return (Path(repo) / rel).stat().st_size
    except FileNotFoundError:
        return None


def valid(rel, body):
    return rel == "config" or hashlib.sha256(body).hexdigest() == Path(rel).name


def sync(conf, name, repo, state_file, pruned=()):
    """Unggah file baru dan perpanjang kunci yang tersisa kurang dari setengah masa simpan.

    pruned: file yang dibuang oleh penghapusan backup lama. Hanya itu yang boleh ikut dihapus dari disk;
    file yang hilang karena sebab lain justru alasan salinan ini ada."""
    store, keep = connect(conf), conf.get("retain_days", 30) * DAY
    state = json.loads(state_file.read_text()) if state_file.exists() else {"files": {}, "last_ok": 0}
    files, started, sent, renewed = state["files"], time.time(), 0, 0
    # Daftar snapshot diambil lebih dulu; data yang dirujuknya pasti sudah ada saat tahap lain didaftar.
    listing = {"snapshots": repo_files(repo, "snapshots")}
    listing |= {s: repo_files(repo, s) for s in STAGES if s != "snapshots"}

    there = store.present(name)
    if there is not None:  # file yang hilang atau terpotong di penyimpanan kedua disalin lagi
        files = state["files"] = {r: v for r, v in files.items() if there.get(r) == size(repo, r)}

    def one(rel):
        until = time.time() + keep
        if rel in files:
            if files[rel][1] - time.time() < keep / 2:
                store.renew(f"{name}/{rel}", files[rel][0], until)
                files[rel] = [files[rel][0], until]
                return "renew" if store.locked else None
            return None
        body = (Path(repo) / rel).read_bytes()
        if not valid(rel, body):
            raise ValueError(f"damaged repository file, not copied: {name}/{rel}")
        files[rel] = [store.put(f"{name}/{rel}", body, until), until]
        return "new"

    try:
        for stage in STAGES:
            with ThreadPoolExecutor(4) as pool:
                for r in pool.map(one, listing[stage]):
                    sent += r == "new"
                    renewed += r == "renew"
        if hasattr(store, "discard"):
            for rel in set(pruned) & set(there or ()) - {r for x in listing.values() for r in x}:
                store.discard(f"{name}/{rel}")
        state["last_ok"] = started
    finally:
        write_json(state_file, state)
    return sent, renewed


def restore(conf, name, repo, state_file):
    """Bangun ulang repo di folder kosong. Waktu terima snapshot diambil dari penyimpanan kedua, bukan dari server lama."""
    store, found = connect(conf), {}
    for key, version, t in store.versions(f"{name}/"):
        found.setdefault(key[len(name) + 1:], []).append((t, version))
    repo, files, rejected = Path(repo), {}, 0

    def one(rel):
        parts = Path(rel).parts
        if rel != "config" and (parts[0] not in STAGES or ".." in parts or len(parts[-1]) != 64):
            return None
        # sorted() stabil dan S3 mendaftar versi terbaru dulu, jadi dibalik agar yang tertua di depan.
        bad = 0
        for t, version in sorted(reversed(found[rel]), key=lambda v: v[0]):
            body = store.get(f"{name}/{rel}", version)
            if valid(rel, body):
                dest = repo / rel
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                dest.write_bytes(body)
                os.utime(dest, (t, t))
                return rel, version, bad
            bad += 1
        return rel, None, bad

    repo.mkdir(mode=0o700)
    with ThreadPoolExecutor(4) as pool:
        for r in pool.map(one, sorted(found)):
            if r:
                rejected += r[2]
                if r[1] is not None:  # server kedua dan disk memakai versi "" yang sah
                    files[r[0]] = [r[1], 0]  # sisa kunci tidak diketahui: diperpanjang pada sync berikutnya
    write_json(state_file, {"files": files, "last_ok": 0})
    if getattr(store, "warning", ""):
        print("WARNING:", store.warning)
    return len(files), rejected


def lagging(repo, state_file, grace=3 * 3600):
    """True bila ada snapshot yang sudah lama diterima tetapi belum tersalin."""
    files = json.loads(state_file.read_text())["files"] if state_file.exists() else {}
    return any(rel not in files and time.time() - (Path(repo) / rel).stat().st_mtime > grace
               for rel in repo_files(repo, "snapshots"))
