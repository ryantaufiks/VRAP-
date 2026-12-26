"""Tempat salinan kedua. Semua jenis punya fungsi yang sama:

put(key, isi, until) -> versi    renew(key, versi, until)    versions(awalan) -> (key, versi, waktu)
get(key, versi)                  present(nama) -> {file: ukuran}, atau None bila tidak perlu diperiksa
prove() membuktikan penyimpanan itu layak sebelum pengaturannya disimpan.
"""
import base64, hashlib, http.client, json, os, secrets, ssl, time
from pathlib import Path
from urllib.parse import urlsplit

from .s3 import S3, S3Error
from .util import write_private

DAY = 86400
RECEIPT = "received_"  # garis bawah tidak boleh ada di nama klien, jadi tidak mungkin bentrok
TYPES = ("data", "index", "keys", "snapshots")


class S3Store:
    """Cloud apa pun yang kompatibel S3 dan punya Object Lock mode COMPLIANCE."""
    locked = True

    def __init__(self, conf):
        self.s3 = S3(conf["endpoint"], conf["region"], conf["bucket"], conf["access_key"], conf["secret_key"])
        self.put, self.renew, self.versions, self.get = self.s3.put_locked, self.s3.extend_lock, self.s3.versions, self.s3.get

    def present(self, name):
        return None  # terkunci, jadi tidak mungkin hilang diam-diam

    def prove(self):
        """Jangan percaya pengaturan: kunci satu objek kecil lalu coba hapus."""
        if not self.s3.lock_enabled():
            raise ValueError("Object Lock is not enabled on this bucket")
        key = f"_lock-test/{secrets.token_hex(8)}"
        version = self.put(key, b"VRAP lock test\n", time.time() + DAY)
        try:
            self.s3.delete(key, version)
        except S3Error as e:
            if e.status not in (400, 403):
                raise
        else:
            raise ValueError("a locked object could still be deleted; this storage is not safe")
        if self.get(key, version) != b"VRAP lock test\n":
            raise ValueError("the test object could not be read back")


class ServerStore:
    """Server VRAP kedua milik sendiri. Server itu append-only: menerima file baru, menolak hapus dan timpa."""
    locked = True

    def __init__(self, conf):
        self.u, self.user = urlsplit(conf["url"]), conf["user"]
        if self.u.scheme != "https":
            raise ValueError("the second server address must be https://")
        self.tls = ssl.create_default_context(cadata=conf["cacert"])
        self.auth = "Basic " + base64.b64encode(f"{conf['user']}:{conf['password']}".encode()).decode()
        self.made = set()

    def request(self, method, path, body=None, ok=(200,)):
        for attempt in range(4):
            conn = http.client.HTTPSConnection(self.u.hostname, self.u.port, timeout=120, context=self.tls)
            try:
                conn.request(method, f"/{self.user}/{path}", body, {
                    "Authorization": self.auth, "Accept": "application/vnd.x.restic.rest.v2", "Content-Type": "application/octet-stream"})
                r = conn.getresponse()
                data = r.read()
                if r.status in ok:
                    return r.status, data, r.headers
                if r.status < 500 or attempt == 3:
                    raise ValueError(f"the second server answered {r.status}: {data[:200].decode(errors='replace').strip()}")
            except ssl.SSLCertVerificationError:
                raise
            except (OSError, http.client.HTTPException):
                if attempt == 3:
                    raise
            finally:
                conn.close()
            time.sleep(2 ** attempt)

    @staticmethod
    def path(key):
        name, _, rel = key.partition("/")  # server menyimpan data/ab/abcd..., tetapi alamatnya data/abcd...
        return f"{name}/{rel.split('/')[0]}/{rel.split('/')[-1]}" if "/" in rel else key

    def put(self, key, body, until=None):
        name = key.split("/")[0]
        if name not in self.made:
            self.request("POST", f"{name}/?create=true", b"")
            self.made.add(name)
        status, _, _ = self.request("POST", self.path(key), body, ok=(200, 403))
        if status == 403 and self.get(key) != body:  # sudah ada: hanya boleh bila isinya sama
            raise ValueError(f"a different file already exists on the second server: {key}")
        return ""

    def get(self, key, version=None):
        return self.request("GET", self.path(key))[1]

    def renew(self, key, version, until):
        pass  # append-only tidak punya masa habis

    def present(self, name):
        out = {}
        for t in TYPES:
            status, data, _ = self.request("GET", f"{name}/{t}/", ok=(200, 404))
            for f in (json.loads(data) or []) if status == 200 else []:
                out[f"data/{f['name'][:2]}/{f['name']}" if t == "data" else f"{t}/{f['name']}"] = f["size"]
        status, _, h = self.request("HEAD", f"{name}/config", ok=(200, 404))
        return out | ({"config": int(h["Content-Length"])} if status == 200 else {})

    def versions(self, prefix):
        # Waktu terima dicatat server kedua sendiri (write_receipts); server utama hanya bisa membacanya.
        status, data, _ = self.request("GET", f"{RECEIPT}{prefix}config", ok=(200, 404))
        times = json.loads(data) if status == 200 else {}
        self.warning = "" if times else "the second server has no record of arrival times; the backup order is unknown"
        for rel in self.present(prefix.rstrip("/")):
            yield prefix + rel, "", times.get(Path(rel).name, time.time())  # belum tercatat berarti baru saja diterima

    def prove(self):
        body = secrets.token_bytes(32)
        key = f"lock_test/data/00/{hashlib.sha256(body).hexdigest()}"
        self.put(key, body)
        if self.request("DELETE", self.path(key), ok=(200, 403))[0] != 403:
            raise ValueError("the second server allows deletion; this storage is not safe")
        if self.get(key) != body:
            raise ValueError("the test file could not be read back")


def write_receipts(repos):
    """Di server kedua, tiap menit: catat kapan tiap snapshot diterima, menurut jam dan disk server ini.

    Ditulis sebagai file config repo tersendiri, yang pada mode append-only tidak bisa ditimpa atau dihapus dari luar."""
    for repo in Path(repos).glob("copies_*/*"):
        if not repo.name.startswith(RECEIPT) and (repo / "snapshots").is_dir():
            out = repo.with_name(RECEIPT + repo.name)
            out.mkdir(mode=0o700, exist_ok=True)
            write_private(out / "config", json.dumps({p.name: p.stat().st_mtime for p in (repo / "snapshots").iterdir() if len(p.name) == 64}))


class FolderStore:
    """Disk lain, USB, atau NAS yang sudah di-mount. TIDAK terkunci: root di server ini bisa menghapusnya."""
    locked = False
    MARK = ".vrap-copy"

    def __init__(self, conf):
        self.root, self.id = Path(conf["path"]), conf["id"]

    def check(self):
        # Tanpa penanda ini, disk yang terlepas membuat salinan diam-diam ditulis ke disk utama.
        try:
            found = (self.root / self.MARK).read_text()
        except OSError:
            found = None
        if found != self.id:
            raise ValueError(f"the copy disk is not mounted at {self.root}")

    def put(self, key, body, until=None):
        self.check()
        dest = self.root / key
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.tmp")
        with open(tmp, "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(dest)
        return ""

    def get(self, key, version=None):
        return (self.root / key).read_bytes()

    def discard(self, key):
        self.check()
        (self.root / key).unlink(missing_ok=True)

    def renew(self, key, version, until):
        pass

    def present(self, name):
        self.check()
        base = self.root / name
        return {str(p.relative_to(base)): p.stat().st_size for p in base.rglob("*") if p.is_file() and not p.name.startswith(".")}

    def versions(self, prefix):
        for rel in self.present(prefix.rstrip("/")):
            yield prefix + rel, "", (self.root / prefix / rel).stat().st_mtime

    def prove(self):
        mark = self.root / self.MARK
        if not mark.exists():
            with open(mark, "x") as f:
                f.write(self.id)
        self.check()


STORES = {"s3": S3Store, "server": ServerStore, "folder": FolderStore}


def connect(conf):
    return STORES[conf.get("type", "s3")](conf)  # pengaturan sebelum 0.6 selalu S3


def target(conf):
    """Identitas tujuan: bila berubah, semua file harus disalin lagi dari awal."""
    return [conf.get("type", "s3"), *(conf.get(k) for k in ("endpoint", "bucket", "url", "user", "path", "id"))]
