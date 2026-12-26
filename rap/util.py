import fcntl, json, os, signal, sys
from contextlib import contextmanager
from pathlib import Path


def die(msg):
    sys.exit(f"Kesalahan: {msg}")


def write_private(path, text, mode=0o600):
    """Tulis atomik, bawaan mode 0600, supaya rahasia tidak pernah sempat terbaca pengguna lain."""
    tmp = Path(f"{path}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(fd, mode)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_json(path, value):
    write_private(path, json.dumps(value, indent=1))


@contextmanager
def lock(path, wait=False):
    with open(path, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            die("proses yang sama masih berjalan")
        yield


def exit_on_signals():
    """Saat dihentikan, keluar lewat jalur biasa supaya data klien di folder sementara ikut terhapus."""
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda n, _: sys.exit(128 + n))
