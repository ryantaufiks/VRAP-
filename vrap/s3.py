"""Klien S3 kecil (Signature V4, path-style) khusus untuk bucket ber-Object Lock."""
import base64, hashlib, hmac, http.client, time, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit


class S3Error(Exception):
    def __init__(self, status, text):
        super().__init__(f"S3 menjawab {status}: {text[:300]}")
        self.status = status


def sign(method, host, path, query, headers, payload_hash, region, access, secret, amz_date):
    """Kembalikan nilai header Authorization. path sudah ter-encode."""
    headers = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()} | {
        "host": host, "x-amz-date": amz_date, "x-amz-content-sha256": payload_hash}
    names = ";".join(sorted(headers))
    cq = "&".join(f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}" for k, v in sorted(query.items()))
    creq = "\n".join([method, path, cq, *(f"{k}:{headers[k]}" for k in sorted(headers)), "", names, payload_hash])
    scope = f"{amz_date[:8]}/{region}/s3/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(creq.encode()).hexdigest()])
    key = ("AWS4" + secret).encode()
    for part in (amz_date[:8], region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    sig = hmac.new(key, sts.encode(), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={access}/{scope},SignedHeaders={names},Signature={sig}"


class S3:
    def __init__(self, endpoint, region, bucket, access_key, secret_key):
        u = urlsplit(endpoint)
        if u.scheme != "https" and u.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("the S3 endpoint must be https://")
        self.u, self.region, self.bucket = u, region, bucket
        self.access, self.secret = access_key, secret_key

    def request(self, method, key="", query=None, headers=None, body=b""):
        query, headers = query or {}, dict(headers or {})
        path = quote(f"/{self.bucket}" + (f"/{key}" if key else ""), safe="/-_.~")
        digest = hashlib.sha256(body).hexdigest()
        if body:
            headers["Content-MD5"] = base64.b64encode(hashlib.md5(body).digest()).decode()  # wajib untuk Object Lock
        url = path + ("?" + "&".join(f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}"
                                     for k, v in sorted(query.items())) if query else "")
        for attempt in range(4):
            date = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            auth = sign(method, self.u.netloc, path, query, headers, digest, self.region, self.access, self.secret, date)
            cls = http.client.HTTPSConnection if self.u.scheme == "https" else http.client.HTTPConnection
            conn = cls(self.u.hostname, self.u.port, timeout=120)
            try:
                conn.request(method, url, body=body or None, headers=headers | {
                    "Host": self.u.netloc, "x-amz-date": date, "x-amz-content-sha256": digest, "Authorization": auth})
                r = conn.getresponse()
                data = r.read()
                if r.status < 300:
                    return data, r.headers
                if r.status < 500 or attempt == 3:
                    raise S3Error(r.status, data.decode(errors="replace"))
            except (OSError, http.client.HTTPException):
                if attempt == 3:
                    raise
            finally:
                conn.close()
            time.sleep(2 ** attempt)

    def put_locked(self, key, body, until):
        _, h = self.request("PUT", key, headers={"x-amz-object-lock-mode": "COMPLIANCE",
                                                 "x-amz-object-lock-retain-until-date": iso(until)}, body=body)
        if not h.get("x-amz-version-id"):
            raise S3Error(200, "the bucket does not use versioning")
        return h["x-amz-version-id"]

    def extend_lock(self, key, version, until):
        self.request("PUT", key, {"retention": "", "versionId": version}, body=(
            '<Retention xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Mode>COMPLIANCE</Mode>'
            f"<RetainUntilDate>{iso(until)}</RetainUntilDate></Retention>").encode())

    def get(self, key, version):
        return self.request("GET", key, {"versionId": version})[0]

    def delete(self, key, version=None):
        self.request("DELETE", key, {"versionId": version} if version else {})

    def lock_enabled(self):
        root = ET.fromstring(self.request("GET", query={"object-lock": ""})[0])
        return root.findtext("{*}ObjectLockEnabled") == "Enabled"

    def versions(self, prefix):
        """Semua versi objek (tanpa delete marker): (key, version_id, waktu_unggah)."""
        q = {"versions": "", "prefix": prefix}
        while True:
            root = ET.fromstring(self.request("GET", query=q)[0])
            for v in root.iterfind("{*}Version"):
                t = datetime.fromisoformat(v.findtext("{*}LastModified").replace("Z", "+00:00")).timestamp()
                yield v.findtext("{*}Key"), v.findtext("{*}VersionId"), t
            if root.findtext("{*}IsTruncated") != "true":
                return
            q |= {"key-marker": root.findtext("{*}NextKeyMarker"),
                  "version-id-marker": root.findtext("{*}NextVersionIdMarker")}


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
