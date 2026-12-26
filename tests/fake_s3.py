"""S3 tiruan di memori: versioning, Object Lock COMPLIANCE, tanda tangan V4, dan daftar berhalaman."""
import base64, hashlib, re, threading, time, xml.etree.ElementTree as ET
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.sax.saxutils import escape

from vrap.s3 import iso, sign

NS = 'xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'


def when(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


class FakeS3(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, access, secret, lock=True, enforce=True):
        super().__init__(("127.0.0.1", 0), Handler)
        self.access, self.secret, self.lock, self.enforce = access, secret, lock, enforce
        self.objects = []  # terlama dulu: [key, version, body|None, until, t]
        self.mutex, self.puts, self.n = threading.Lock(), 0, 0
        self.url = f"http://127.0.0.1:{self.server_port}"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, status, body=b"", headers=None):
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if status != 204:
            self.wfile.write(body)

    def error(self, status, code):
        self.reply(status, f"<Error><Code>{code}</Code></Error>".encode())

    def handle_any(self):
        s, u = self.server, urlsplit(self.path)
        q = dict(parse_qsl(u.query, keep_blank_values=True))
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        m = re.match(r"AWS4-HMAC-SHA256 Credential=([^/]+)/\d+/([^/]+)/s3/aws4_request, ?SignedHeaders=([^,]+), ?Signature=", self.headers.get("Authorization", ""))
        if not m or m[1] != s.access:
            return self.error(403, "InvalidAccessKeyId")
        ph = self.headers["x-amz-content-sha256"]
        signed = {h: self.headers[h] for h in m[3].split(";") if h not in ("host", "x-amz-date", "x-amz-content-sha256")}
        want = sign(self.command, self.headers["Host"], u.path, q, signed, ph, m[2], s.access, s.secret, self.headers["x-amz-date"])
        if want.split("Signature=")[1] != self.headers["Authorization"].split("Signature=")[1]:
            return self.error(403, "SignatureDoesNotMatch")
        if ph != hashlib.sha256(body).hexdigest():
            return self.error(400, "XAmzContentSHA256Mismatch")
        key = unquote(u.path).split("/", 2)[2] if u.path.count("/") > 1 else ""
        with s.mutex:
            getattr(self, "s3_" + self.command)(s, key, q, body)

    do_GET = do_PUT = do_DELETE = handle_any

    def find(self, s, key, q):
        c = [o for o in s.objects if o[0] == key and (o[1] == q["versionId"] if "versionId" in q else True)]
        return c[-1] if c else None

    def s3_PUT(self, s, key, q, body):
        md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
        if self.headers.get("Content-MD5") not in (None, md5):
            return self.error(400, "BadDigest")
        if "retention" in q:
            o, until = self.find(s, key, q), when(ET.fromstring(body).findtext("{*}RetainUntilDate"))
            if until < o[3]:
                return self.error(403, "AccessDenied")
            o[3] = until
            return self.reply(200)
        until = self.headers.get("x-amz-object-lock-retain-until-date")
        if until and (not s.lock or "Content-MD5" not in self.headers):
            return self.error(400, "InvalidRequest")
        s.n += 1
        s.puts += 1
        s.objects.append([key, f"v{s.n:06d}", body, when(until) if until else 0, time.time()])
        self.reply(200, headers={"x-amz-version-id": f"v{s.n:06d}"} if s.lock else {})

    def s3_DELETE(self, s, key, q, body):
        if "versionId" not in q:
            s.n += 1
            s.objects.append([key, f"v{s.n:06d}", None, 0, time.time()])
            return self.reply(204)
        o = self.find(s, key, q)
        if o and s.enforce and o[3] > time.time():
            return self.error(403, "AccessDenied")
        if o:
            s.objects.remove(o)
        self.reply(204)

    def s3_GET(self, s, key, q, body):
        if "object-lock" in q:
            if not s.lock:
                return self.error(404, "ObjectLockConfigurationNotFoundError")
            return self.reply(200, f"<ObjectLockConfiguration {NS}><ObjectLockEnabled>Enabled</ObjectLockEnabled></ObjectLockConfiguration>".encode())
        if "versions" in q:
            # Urutan S3: key menaik, versi terbaru dulu. Halaman kecil supaya penomoran halaman ikut teruji.
            rows = sorted(sorted((o for o in s.objects if o[0].startswith(q.get("prefix", ""))),
                                 key=lambda o: o[1], reverse=True), key=lambda o: o[0])
            if q.get("key-marker"):
                i = next(i for i, o in enumerate(rows) if (o[0], o[1]) == (q["key-marker"], q["version-id-marker"]))
                rows = rows[i + 1:]
            page, more = rows[:3], len(rows) > 3
            x = "".join(f"<{t}><Key>{escape(o[0])}</Key><VersionId>{o[1]}</VersionId><LastModified>{iso(o[4])[:-1]}.000Z</LastModified></{t}>"
                        for o in page for t in ["Version" if o[2] is not None else "DeleteMarker"])
            nxt = f"<NextKeyMarker>{escape(page[-1][0])}</NextKeyMarker><NextVersionIdMarker>{page[-1][1]}</NextVersionIdMarker>" if more else ""
            return self.reply(200, f"<ListVersionsResult {NS}><IsTruncated>{str(more).lower()}</IsTruncated>{nxt}{x}</ListVersionsResult>".encode())
        o = self.find(s, key, q)
        if not o or o[2] is None:
            return self.error(404, "NoSuchKey")
        self.reply(200, o[2])
