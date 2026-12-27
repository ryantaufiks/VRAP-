"""Menyalin satu atau beberapa folder klien ke staging. Dipakai agent Linux; agent Windows punya aturan yang sama di folders.go."""
import errno, fnmatch, os, re, shutil, stat
from pathlib import Path

# Bisa dibuat ulang kapan saja, besar, dan terus berubah. Selalu ditampilkan saat setup, dan bisa diubah.
EXCLUDE = (".cache", "__pycache__", "node_modules", ".Trash*", ".local/share/Trash", "lost+found", "$RECYCLE.BIN", "System Volume Information", "Thumbs.db", "~$*")


def label(path, taken):
    """Nama folder di dalam backup: mudah dikenali, unik, dan tidak berubah walau urutannya berubah."""
    base = re.sub(r"[^\w.-]+", "-", Path(path).name).strip("-.") or "root"
    name, n = base, 2
    while name.lower() in {t.lower() for t in taken}:
        name, n = f"{base}-{n}", n + 1
    return name


def excluded(rel, patterns):
    """Pola tanpa garis miring cocok dengan nama di mana saja; pola dengan garis miring cocok dengan akhir alamatnya."""
    rel = rel.lower()
    name = rel.rpartition("/")[2]
    return any(fnmatch.fnmatchcase(name, p) if "/" not in p else rel == p or rel.endswith("/" + p) for p in (p.lower() for p in patterns))


def walk(src, patterns, skip):
    """(DirEntry atau None, alamat relatif, stat) untuk tiap isi folder, induk lebih dulu. skip(rel, OSError) untuk yang tidak terbaca."""
    stack = [""]
    while stack:
        rel = stack.pop()
        try:
            with os.scandir(os.path.join(src, rel) if rel else src) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as x:
            if not rel:
                raise  # folder yang diminta sendiri harus selalu terbaca
            skip(rel, x)
            continue
        for e in entries:
            r = f"{rel}/{e.name}" if rel else e.name
            if excluded(r, patterns):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError as x:
                skip(r, x)
                continue
            if stat.S_ISDIR(st.st_mode):
                stack.append(r)
            yield r, st


def size(src, patterns):
    return sum(st.st_size for _r, st in walk(src, patterns, lambda r, x: None) if stat.S_ISREG(st.st_mode))


def copy(src, dst, patterns=(), strict=True):
    """Salin apa adanya, tanpa mengikuti tautan. Mengembalikan daftar yang tidak bisa dibaca; bila strict, yang pertama langsung menggagalkan backup."""
    left, dirs, root = [], [], os.geteuid() == 0

    def skip(rel, x):
        if isinstance(x, FileNotFoundError):
            return  # dihapus aplikasi saat sedang disalin: memang sudah tidak ada
        if strict or x.errno in (errno.ENOSPC, errno.EDQUOT):
            raise x
        left.append(rel)

    def own(to, st):
        if root:  # tanpa ini aplikasi bisa gagal membaca hasil pemulihan
            os.lchown(to, st.st_uid, st.st_gid)
            if not stat.S_ISLNK(st.st_mode):
                os.chmod(to, stat.S_IMODE(st.st_mode))  # chown menghapus setuid/setgid

    os.mkdir(dst, 0o700)
    top = os.stat(src)
    for rel, st in walk(src, patterns, skip):
        a, b = os.path.join(src, rel), os.path.join(dst, rel)
        try:
            if stat.S_ISDIR(st.st_mode):
                os.mkdir(b, 0o700)
                dirs.append((a, b, st))
                continue
            if stat.S_ISLNK(st.st_mode):
                os.symlink(os.readlink(a), b)
            elif stat.S_ISREG(st.st_mode):
                shutil.copy2(a, b, follow_symlinks=False)
            else:
                continue  # soket, pipa, perangkat: bukan data
            own(b, st)
        except OSError as x:
            try:
                os.unlink(b)
            except OSError:
                pass
            skip(rel, x)
    for a, b, st in reversed([(src, dst, top)] + dirs):  # terakhir, karena menyalin isinya mengubah waktu folder
        try:
            shutil.copystat(a, b)
            own(b, st)
        except FileNotFoundError:
            pass
        os.chmod(b, stat.S_IMODE(os.stat(b).st_mode) | 0o700)
    return left
