"""Akun, peran, dan isolasi antar klien. Halaman web dijalankan sungguhan dan bertanya ke pengelola lewat soket Unix, seperti di server."""
import hashlib, http.client, json, re, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from vrap import accounts as A, dashboard as D, i18n, manager as M, pages, qr

PASSWORD = "kuda baterai jepit biru"
KNOWN = ["alfa", "beta"]


def summary(now):
    d = D.demo_data()
    cl = [c | {"name": n, "days": {"2026-01-01": [i + 1, 0, 0]}} for i, (n, c) in enumerate(zip(KNOWN, d["clients"]))]
    return d | {"generated": now, "clients": cl, "days": {"2026-01-01": [3, 0, 0]}, "baru": "field yang belum dikenal",
                "brand": {"name": "MSP", "clients": {"alfa": "PT Alfa Jaya", "beta": "PT Beta Rahasia"}}}


class AccountsTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.state, self.now = Path(t.name), time.time()
        # Penghitungan sandi yang asli diuji sendiri; di sini dipercepat.
        p = mock.patch.object(A, "hash_password", lambda pw, salt="s": f"{salt or 's'}:{hashlib.sha256(pw.encode()).hexdigest()}")
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(D.Handler, "log_message", lambda *a: None)
        p.start()
        self.addCleanup(p.stop)
        self.m = A.Manager(self.state, lambda: list(KNOWN), lambda: summary(self.now))
        self.secrets, self.used = {}, {}
        self.tokens = {"owner": self.ready("bos@x.id", "owner"), "engineer": self.ready("tek@x.id", "engineer", ["alfa"]),
                       "auditor": self.ready("aud@x.id", "auditor", ["alfa"]), "client": self.ready("kli@x.id", "client", ["alfa"])}

    def ready(self, email, role, clients=(), until=None):
        code = self.m.users.add(email, role.title(), role, clients, until, KNOWN, self.now)
        return self.finish(email, code)["token"]

    def finish(self, email, code):
        self.secrets[email] = self.call("setup_start", setup=code)["secret"]
        return self.call("setup_finish", setup=code, password=PASSWORD, code=self.code(email))

    def code(self, email):
        """Kode berikutnya yang belum terpakai; jam ikut maju."""
        self.now += 30
        return A.totp(self.secrets[email], int(self.now // 30))

    def call(self, op, **a):
        return self.m.call(op, a, self.now)

    def refused(self, why, op, **a):
        with self.assertRaises(A.Refused) as x:
            self.call(op, **a)
        self.assertEqual(str(x.exception), why)

    def login(self, email, password=PASSWORD):
        return self.call("code", pending=self.call("login", email=email, password=password)["pending"], code=self.code(email))["token"]

    # ---------- isolasi

    def test_scope_hides_everything_of_other_clients(self):
        for n in KNOWN:
            self.m.pendings.add("keep", {"keep": [2, 7, 30]}, "bos@x.id", "x", self.now, n)
        self.m.pendings.add("notify_off", {"channel": "email"}, "bos@x.id", "x", self.now)
        for role in ("engineer", "auditor", "client"):
            t = self.tokens[role]
            for d in (self.call("data", token=t), self.call("client", token=t, name="alfa")):
                self.assertEqual([c["name"] for c in d["clients"]], ["alfa"])
                self.assertEqual(d["days"], {"2026-01-01": [1, 0, 0]})  # jumlah total pun tidak membocorkan klien lain
                self.assertEqual(set(d), {"generated", "clients", "days", "brand"} | ({"pending"} if role == "engineer" else set()))
                self.assertEqual([p["client"] for p in d.get("pending", [])], ["alfa"] if role == "engineer" else [])
                self.assertNotRegex(json.dumps(d), "(?i)beta")
            with mock.patch.object(self.m, "known", lambda: KNOWN):
                self.refused("missing", "client", token=t, name="beta")
                self.refused("missing", "client", token=t, name="tidak-ada")
        d = self.call("data", token=self.tokens["owner"])
        self.assertEqual(([c["name"] for c in d["clients"]], d["days"]["2026-01-01"]), (KNOWN, [3, 0, 0]))
        self.assertIn("disk", d)
        self.assertNotIn("baru", d)
        self.assertEqual([r["client"] for r in self.m.audit.rows() if r["what"] == "refused"], ["beta"] * 3)
        # Penugasan yang dicabut langsung berlaku untuk sesi yang sedang terbuka.
        self.m.users.edit("tek@x.id", "T", "engineer", [], None, KNOWN)
        self.assertEqual(self.call("data", token=self.tokens["engineer"])["clients"], [])

    def test_only_owner_manages_people(self):
        body = {"email": "baru@x.id", "name": "B", "role": "engineer", "clients": [], "until": None, "confirm": PASSWORD}
        for role in ("engineer", "auditor", "client"):
            for op in ("users", "user_add", "user_edit", "user_reset", "user_remove"):
                self.refused("denied", op, token=self.tokens[role], **body)
        self.refused("denied", "audit", token=self.tokens["client"])
        for op in ("scope", "who", "__init__", "", "do_data", None):
            self.refused("unknown", op, token=self.tokens["owner"])
        for op in self.m.NEEDS:
            for bad in ("", None, "tebakan"):
                self.refused("signin", op, token=bad, **body)
        self.assertNotIn("baru@x.id", self.m.users.all())
        # Catatan audit orang lain dan klien lain tidak terlihat.
        self.m.audit.add("bos@x.id", "limit", "beta")
        self.m.audit.add("bos@x.id", "limit", "alfa")
        d = self.call("audit", token=self.tokens["engineer"])
        self.assertEqual({(r["who"], r["client"]) for r in d["rows"]}, {("tek@x.id", ""), ("bos@x.id", "alfa")})
        self.assertNotRegex(json.dumps(d), "beta|aud@x.id")
        self.assertIn("beta", self.call("audit", token=self.tokens["owner"])["clients"])

    def test_one_owner(self):
        o = {"token": self.tokens["owner"], "confirm": PASSWORD}
        self.refused("one_owner", "user_add", email="z@x.id", name="Z", role="owner", **o)
        self.refused("one_owner", "user_edit", email="tek@x.id", name="T", role="owner", clients=[], until=None, **o)
        self.refused("one_owner", "user_edit", email="bos@x.id", name="B", role="auditor", clients=[], until=None, **o)
        self.refused("one_owner", "user_remove", email="bos@x.id", **o)
        self.refused("self", "user_reset", email="bos@x.id", **o)
        with self.assertRaises(A.Refused):
            self.m.users.add("z@x.id", "Z", "owner")
        for why, change in (("email", {"email": "bukan-email"}), ("name", {"name": " "}), ("role", {"role": "admin"}), ("client", {"clients": ["gamma"]}),
                            ("one_client", {"role": "client"}), ("one_client", {"role": "client", "clients": KNOWN}), ("until", {"until": self.now - 1}), ("exists", {"email": "TEK@x.id"})):
            self.refused(why, "user_add", **{"email": "z@x.id", "name": "Z", "role": "auditor", "clients": [], "until": None} | o | change)
        self.refused("confirm", "user_add", email="z@x.id", name="Z", role="auditor", token=o["token"], confirm="salah")

    # ---------- masuk

    def test_lockout_and_unknown_people(self):
        self.refused("login", "login", email="siapa@x.id", password="x")
        self.refused("login", "login", email="lain@x.id", password="x")
        self.assertEqual(len([r for r in self.m.audit.rows() if r["who"] == "unknown"]), 1)  # tebakan massal tidak memenuhi catatan
        for _ in range(A.TRIES):
            self.refused("login", "login", email="tek@x.id", password="salah")
        self.refused("locked", "login", email="Tek@x.id ", password=PASSWORD)
        self.login("aud@x.id")  # orang lain tidak ikut terkunci
        self.assertEqual(self.m.audit.rows()[-2]["what"], "lock")
        self.now += A.LOCKED + 1
        self.login("tek@x.id")
        # Lima kode salah juga mengunci, walau tiap kali memasukkan sandi yang benar.
        for _ in range(A.TRIES):
            p = self.call("login", email="aud@x.id", password=PASSWORD)["pending"]
            self.refused("code", "code", pending=p, code="000000")
        self.refused("locked", "code", pending=p, code=self.code("aud@x.id"))
        self.refused("locked", "login", email="aud@x.id", password=PASSWORD)

    def test_codes_work_once(self):
        p = self.call("login", email="tek@x.id", password=PASSWORD)["pending"]
        code = self.code("tek@x.id")
        self.call("code", pending=p, code=code)
        self.refused("again", "code", pending=p, code=code)
        p = self.call("login", email="tek@x.id", password=PASSWORD)["pending"]
        self.refused("code", "code", pending=p, code=code)  # kode yang terlihat orang lain tidak bisa diulang
        codes = self.call("codes", token=self.tokens["engineer"], confirm=PASSWORD)["codes"]
        self.assertEqual(len(set(codes)), 8)
        self.assertNotIn(codes[0], (self.state / "users.json").read_text())
        self.assertEqual(self.call("code", pending=p, code=codes[0].upper().replace("-", " "))["left"], 7)
        p = self.call("login", email="tek@x.id", password=PASSWORD)["pending"]
        self.refused("code", "code", pending=p, code=codes[0])
        self.now += A.PENDING + 1
        self.refused("again", "code", pending=p, code=self.code("tek@x.id"))

    def test_setup_codes(self):
        code = self.m.users.add("baru@x.id", "B", "auditor", [], None, KNOWN, self.now)
        self.refused("login", "login", email="baru@x.id", password="")
        secret = self.call("setup_start", setup=code.upper())["secret"]
        self.assertEqual(self.call("setup_start", setup=code)["secret"], secret)  # salah ketik tidak mengganti kode QR
        self.secrets["baru@x.id"] = secret
        for bad in ("pendek", "aaaaaaaaaaaaaaaa", "passwordpassword", "x" * 201):
            self.refused("weak", "setup_finish", setup=code, password=bad, code=self.code("baru@x.id"))
        self.refused("code", "setup_finish", setup=code, password=PASSWORD, code="000000")
        self.call("setup_finish", setup=code, password=PASSWORD, code=self.code("baru@x.id"))
        self.refused("setup", "setup_start", setup=code)
        code = self.m.users.reset("baru@x.id", self.now)
        self.now += A.INVITE + 1
        self.refused("setup", "setup_start", setup=code)

    def test_sessions_end(self):
        t = self.tokens["engineer"]
        new = self.call("password", token=t, confirm=PASSWORD, password="gajah kursi lampu merah")["token"]
        self.refused("signin", "me", token=t)
        self.call("me", token=new)
        self.m.users.reset("tek@x.id")
        self.refused("signin", "me", token=new)
        self.refused("login", "login", email="tek@x.id", password="gajah kursi lampu merah")
        self.m.users.remove("aud@x.id")
        self.refused("signin", "me", token=self.tokens["auditor"])
        t = self.ready("sementara@x.id", "auditor", ["alfa"], self.now + 3600)
        self.call("me", token=t)
        self.now += 3601
        self.refused("signin", "me", token=t)
        self.refused("login", "login", email="sementara@x.id", password=PASSWORD)
        t = self.tokens["owner"]
        self.now += A.SESSION - 4000
        self.call("extend", token=t)
        self.now += A.SESSION - 1
        self.call("logout", token=t)
        self.refused("signin", "me", token=t)

    # ---------- catatan audit dan perhitungan

    def test_audit_shows_tampering(self):
        a, raw = self.m.audit, self.m.audit.path.read_text()
        self.assertGreater(len(a.rows()), 3)
        self.assertEqual(a.broken(), 0)
        lines = raw.splitlines()
        for bad, at in ((lines[:1] + lines[2:], 2), (lines[1:], 1), ([lines[0].replace("bos@", "xxx@")] + lines[1:], 1), (lines[:2] + ["rusak"], 1)):
            a.path.write_text("\n".join(bad) + "\n")
            self.assertEqual(a.broken(), at)
        a.path.write_text(raw)
        ts = [threading.Thread(target=a.add, args=("x", "limit")) for _ in range(20)]
        [t.start() for t in ts], [t.join() for t in ts]
        self.assertEqual((a.broken(), len(a.rows())), (0, len(lines) + 20))

    def test_known_answers(self):
        """Contoh resmi RFC 6238, dan kode QR yang sudah dibaca dengan dua pembaca berbeda."""
        key = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        for t, want in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):
            self.assertEqual(A.totp(key, t // 30), want)
            self.assertEqual(A.match_totp(key, want, t + 30), t // 30)
            self.assertIsNone(A.match_totp(key, want, t + 90))
        for text, want in (("otpauth://totp/VRAP:owner%40example.com?secret=ABCDEFGHIJKLMNOPQRSTUVWXYZ234567&issuer=VRAP", "291be544d7a5ad45"), ("x" * 200, "6257da2951207d43")):
            self.assertEqual(hashlib.sha256(repr(qr.matrix(text)).encode()).hexdigest()[:16], want)

    # ---------- lewat halaman web dan soket sungguhan

    def serve(self):
        path = str(self.state / "s")
        man = M.Server(self.m, path)
        web = D.create(0, language="en", ask=lambda op, **a: M.ask(op, path, **a))
        for s in (man, web):
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.addCleanup(lambda s=s: (s.shutdown(), s.server_close()))
        self.port, self.path = web.server_port, path
        p = mock.patch.object(A.time, "time", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def req(self, path, role=None, form=None, csrf=True, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        token = self.tokens.get(role, "")
        if form is not None and role and csrf:
            form = {"csrf": pages.csrf(token)} | form
        c.request("GET" if form is None else "POST", path, None if form is None else urlencode(form, doseq=True), {"Cookie": f"vrap={token}", **headers})
        r = c.getresponse()
        text = r.read().decode("utf-8", "replace")
        c.close()
        return r.status, text, r.headers

    def test_pages_by_role(self):
        self.serve()
        for role in ("engineer", "auditor", "client"):
            for path in ("/", "/client/alfa", "/client/alfa/report"):
                s, body, _ = self.req(path, role)
                self.assertEqual(s, 200)
                self.assertNotRegex(body, r"(?i)beta|disk space|recovery kit|/users|id=server")
            want = self.req("/client/tidak-ada", role)
            for path in ("/client/beta", "/client/beta/report", "/client/BETA", "/client/alfa/../beta", "/client/alfa%2f..%2fbeta", "/users", "/users/new", "/users/edit?email=bos@x.id") + (("/audit",) if role == "client" else ()):
                s, body, _ = self.req(path, role)
                self.assertEqual((s, body), (404, want[1]), path)  # sama persis dengan klien yang tidak ada
            self.assertEqual(self.req("/live.json", role)[:2], (404, "[]"))
            for path in ("/users/new", "/users/edit", "/users/reset", "/users/remove"):
                self.assertEqual(self.req(path, role, {"email": "aud@x.id", "confirm": PASSWORD})[0], 404)
            self.assertEqual("/audit" in self.req("/", role)[1], role != "client")
        body = self.req("/", "owner")[1]
        for x in ("alfa", "beta", "/users", "id=server"):
            self.assertIn(x, body)
        self.assertEqual(len(self.m.users.all()), 4)

    def test_forms(self):
        self.serve()
        for path in ("/users/new", "/users/reset", "/account/password", "/account/codes", "/logout", "/extend"):
            self.assertEqual(self.req(path, "owner", {"confirm": PASSWORD}, csrf=False)[0], 403)
            self.assertEqual(self.req(path, None, {})[0], 303)
        new = {"email": "Ani@x.id", "name": "<b>Ani</b>", "role": "engineer", "clients": KNOWN, "until": "", "confirm": PASSWORD}
        s, body, _ = self.req("/users/new", "owner", new | {"confirm": "salah"})
        self.assertEqual(s, 400)
        self.assertIn("nothing was changed", body)
        self.assertIn("value='&lt;b&gt;Ani&lt;/b&gt;'", body)  # isian tidak hilang dan tidak menjadi HTML
        self.assertEqual(body.count(" checked"), 3)
        self.assertNotIn("salah", body)
        self.assertEqual(self.req("/users/new", "owner", new | {"until": "besok"})[0], 400)
        s, body, _ = self.req("/users/new", "owner", new)
        self.assertNotIn("<b>Ani", body)
        code = re.search(r"<code>([0-9a-f-]{19})</code>", body)[1]
        # Orang itu menyiapkan akunnya sendiri di browser, lalu masuk.
        s, body, _ = self.req("/setup", None, {"setup": code})
        self.assertIn("<svg", body)
        self.secrets["ani@x.id"] = re.search(r"class=key>([A-Z2-7 ]+)<", body)[1].replace(" ", "")
        fin = {"setup": code, "password": PASSWORD, "again": PASSWORD, "code": self.code("ani@x.id")}
        s, body, h = self.req("/setup/finish", None, fin | {"again": "beda"})
        self.assertEqual(s, 400)
        self.assertNotIn("ABCD", body)
        self.assertIn("not the same", body)
        s, body, h = self.req("/setup/finish", None, fin)
        self.assertEqual((s, body.count("<li>")), (200, 8))
        self.tokens["ani"] = h["Set-Cookie"].split(";")[0][5:]
        self.assertIn("beta", self.req("/", "ani")[1])
        s, body, h = self.req("/login", None, {"email": "ani@x.id", "password": PASSWORD})
        s, body, h = self.req("/login/code", None, {"pending": re.search("name=pending value='([^']+)'", body)[1], "code": self.code("ani@x.id")})
        self.assertEqual((s, h["Location"]), (303, "/"))
        # Ganti sandi: sesi baru, dan formulir di halaman hasilnya langsung bisa dipakai.
        s, body, h = self.req("/account/password", "ani", {"confirm": PASSWORD, "password": "gajah kursi lampu", "again": "gajah kursi lampu"})
        self.assertEqual(s, 200)
        self.assertEqual(self.req("/", "ani")[0], 303)
        self.tokens["ani"] = h["Set-Cookie"].split(";")[0][5:]
        self.assertIn(pages.csrf(self.tokens["ani"]), body)
        self.assertEqual(self.req("/users/edit", "owner", {"email": "ani@x.id", "name": "Ani", "role": "client", "clients": "alfa", "until": "2099-01-31", "confirm": PASSWORD})[0], 303)
        self.assertNotIn("beta", self.req("/", "ani")[1])
        self.assertIn("2099-01-31", self.req("/users", "owner")[1])
        self.assertEqual(json.loads(self.req("/extend", "ani", {})[1]), {"left": A.SESSION})
        self.assertEqual(self.req("/users/remove", "owner", {"email": "ani@x.id", "confirm": PASSWORD})[0], 303)
        self.assertEqual(self.req("/", "ani")[0], 303)
        s, body, _ = self.req("/audit?failed=&person=bos@x.id&client=", "owner")
        for x in ("Added a person", "Changed a person", "Removed a person"):
            self.assertIn(x, body)
        self.assertEqual(self.m.audit.broken(), 0)

    def test_socket_survives_bad_requests(self):
        import socket
        self.serve()
        for raw in (b"\n", b"[]\n", b"rusak\n", b"{" + b"x" * 70000 + b"\n", b'{"op": {"a": 1}}\n', b'{"op": "login", "email": ["x"], "password": {}}\n', b'{"op": "code", "pending": []}\n'):
            with socket.socket(socket.AF_UNIX) as s, mock.patch("builtins.print"):
                s.connect(self.path)
                try:
                    s.sendall(raw)
                    out = s.makefile().readline()
                except (BrokenPipeError, ConnectionResetError):
                    continue
                self.assertIn("error", json.loads(out or '{"error": 1}'))
        self.assertEqual(M.ask("me", self.path, token=self.tokens["owner"])["role"], "owner")


class HashTest(unittest.TestCase):
    def test_password_hash(self):
        a, b = A.hash_password("x"), A.hash_password("x")
        self.assertNotEqual(a, b)
        self.assertTrue(A.same_password("x", a) and not A.same_password("y", a))


if __name__ == "__main__":
    unittest.main()
