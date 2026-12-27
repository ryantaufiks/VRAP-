"""Dashboard: login, tidak ada rahasia yang bocor, dan data klien yang jahat tidak menjadi HTML."""
import ast, http.client, json, os, re, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from vrap import accounts as A, dashboard as D, i18n, notify, pages, panels, report, server_cli as S

EVIL = "<script>alert(1)</script>'\""


class DashboardTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.state, self.web = Path(t.name, "state"), Path(t.name, "web")
        for d in ("clients", "repos/toko/snapshots", "reports/toko", "baseline", "offsite"):
            (self.state / d).mkdir(parents=True)
        self.web.mkdir()
        (self.state / "server.json").write_text('{"host": "x", "port": 1}')
        (self.state / "htpasswd").write_text("toko:{SHA}RAHASIA-HT\n")
        (self.state / "offsite.json").write_text(json.dumps(
            {"s3": {"type": "s3", "endpoint": "https://s3.contoh", "bucket": "b", "access_key": "RAHASIA-ID", "secret_key": "RAHASIA-S3"}}))
        (self.state / "clients/toko.json").write_text(json.dumps(
            {"key": "RAHASIA-KUNCI", "max_age_hours": 26, "policy": {"rto_seconds": 60, "canaries": {"RAHASIA-UMPAN": "x"}}}))
        now = time.time()
        for i, v in enumerate(["LULUS"] + ["CURIGA"] * 95):  # titik bersih lebih tua dari 90 uji yang ditampilkan
            sid, t = f"{i:064x}", now - 3600 * (96 - i)
            f = self.state / "repos/toko/snapshots" / sid
            f.write_text("")
            os.utime(f, (t, t))
            (self.state / f"reports/toko/{sid}.json").write_text(json.dumps({
                "id": f"id{i}", "snapshot": sid, "client": "toko", "backup_time": t, "tested_at": t, "verdict": v, "rto_seconds": 3.5,
                "rto_target": 60, "steps": {}, "problems": [], "signals": [EVIL], "checks": [
                    {"name": EVIL, "expect": 1, "got": EVIL, "ok": True, "sql": "RAHASIA-SQL"}]}))
        for k, v in (("STATE", self.state), ("WEB", self.web)):
            p = mock.patch.object(S, k, v)
            p.start()
            self.addCleanup(p.stop)
        S.cmd_publish(None)
        self.password = "kuda baterai jepit biru"
        self.manager = self.owner()
        self.addCleanup(i18n.lang.reset, i18n.lang.set("id"))
        srv = D.create(0, language="id", ask=lambda op, **a: self.manager.call(op, json.loads(json.dumps(a))))
        p = mock.patch.object(D.Handler, "log_message", lambda *a: None)
        p.start()
        self.addCleanup(p.stop)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        self.srv, self.port = srv, srv.server_port

    def owner(self):
        m = A.Manager(self.state, S.clients, lambda: json.loads((self.state / "data.json").read_text()))
        got = m.call("setup_start", {"setup": (code := m.users.add("bos@contoh.id", "Bos", "owner"))})
        self.secret, self.step = got["secret"], int(time.time() // 30) - 1
        self.codes = m.call("setup_finish", {"setup": code, "password": self.password, "code": A.totp(self.secret, self.step)})["codes"]
        return m

    def req(self, method, path, cookie="", body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body, {"Cookie": cookie, **headers})
        r = c.getresponse()
        text = r.read().decode()
        c.close()
        return r.status, r.headers, text

    def login(self, password=None, **headers):
        s, h, body = self.req("POST", "/login", body=urlencode({"email": "bos@contoh.id", "password": password or self.password}), **headers)
        if s != 200:
            return s, ""
        pending = re.search(r"name=pending value='([^']+)'", body)[1]
        s, h, _ = self.req("POST", "/login/code", body=urlencode({"pending": pending, "code": self.codes.pop()}), **headers)
        return s, h.get("Set-Cookie") or ""

    def test_login_required_and_revoked(self):
        for path in ("/", "/client/toko", "/client/toko/report", "/live.json", "/tidakada", "/users", "/audit", "/account"):
            s, h, body = self.req("GET", path)
            self.assertEqual((s, h["Location"], body), (303, "/login", ""))
        for bad in ("salah", "é", " "):
            self.assertEqual(self.login(bad), (401, ""))
        self.assertEqual(self.req("GET", "/", "vrap=tebakan")[0], 303)
        s, cookie = self.login()
        self.assertEqual(s, 303)
        for flag in ("HttpOnly", "SameSite=Strict"):
            self.assertIn(flag, cookie)
        self.assertIn("Secure", self.login(**{"X-Forwarded-Proto": "https"})[1])
        c = cookie.split(";")[0]
        self.assertEqual(self.req("GET", "/", c)[0], 200)
        self.assertEqual(self.req("POST", "/logout", c, "")[0], 403)  # tanpa penanda formulir: permintaan dari situs lain
        self.assertEqual(self.req("GET", "/", c)[0], 200)
        self.assertEqual(self.req("POST", "/logout", c, urlencode({"csrf": pages.csrf(c.split("=")[1])}))[0], 303)
        self.assertEqual(self.req("GET", "/", c)[0], 303)
        c = self.login()[1].split(";")[0]
        with mock.patch.object(A.time, "time", lambda n=time.time(): n + A.SESSION + 1):
            self.assertEqual(self.req("GET", "/", c)[0], 303)

    def test_no_secrets_and_escaped(self):
        c = self.login()[1].split(";")[0]
        self.assertNotIn("RAHASIA", (self.state / "data.json").read_text())
        self.assertEqual(list(self.web.iterdir()), [])  # proses web tidak diberi file apa pun
        for f in ("data.json", "users.json", "audit.jsonl", "signins.json"):
            self.assertEqual((self.state / f).stat().st_mode & 0o777, 0o600, f)
            self.assertNotIn(self.password, (self.state / f).read_text())
        for old in ("data.json", "auth.json"):
            (self.web / old).write_text("sisa versi lama")
        S.cmd_publish(None)
        self.assertEqual(list(self.web.iterdir()), [])
        for path in ("/", "/client/toko", "/client/toko/report"):
            s, h, body = self.req("GET", path, c)
            self.assertEqual(s, 200, path)
            self.assertNotIn("<script", body.replace("<script src=/app.js defer></script>", ""))
            self.assertNotIn(" style=", body)  # diblokir CSP
            self.assertNotIn("unsafe-inline" if "report" not in path else "script-src 'self'", h["Content-Security-Policy"])
            self.assertIn("default-src 'none'", h["Content-Security-Policy"])
            self.assertEqual(h["Cache-Control"], "no-store")
        self.assertIn("disarankan:</b> id0,", body)  # laporan tetap menyebut titik bersih yang lama
        self.assertIn("Titik bersih id0", self.req("GET", "/client/toko", c)[2])
        for path in ("/client/..%2f..%2fauth.json", "/client/toko/../../auth.json", "/auth.json", "/data.json", "/client/lain"):
            self.assertEqual(self.req("GET", path, c)[0], 404, path)
        self.assertEqual(self.req("POST", "/login", body="x" * 20000)[0], 413)

    def test_problems_are_visible(self):
        c = self.login()[1].split(";")[0]
        body = self.req("GET", "/", c)[2]
        self.assertIn("0 dari 1 </span>klien", body)
        self.assertIn("Curiga ransomware", body)
        self.assertIn("Recovery kit belum dibuat", body)
        self.assertIn("Salinan kedua tertinggal", body)
        self.assertNotIn("berhenti diperbarui", body)
        d = json.loads((self.state / "data.json").read_text())
        (self.state / "data.json").write_text(json.dumps(d | {"generated": time.time() - 3600}))
        for path in ("/", "/client/toko"):
            self.assertIn("berhenti diperbarui", self.req("GET", path, c)[2])
        (self.state / "data.json").unlink()
        self.assertEqual(self.req("GET", "/", c)[0], 503)

    def test_chart_and_empty_states(self):
        who = D.WHO.set(D.DEMO)
        self.addCleanup(D.WHO.reset, who)
        for vals, target in (([0], 60), ([3.5, 0.02], 3600), ([99.99, 100], 100), ([5000] * 90, 60), ([9.99], 10)):
            D.chart([{"rto_seconds": v, "backup_time": 1, "verdict": "LULUS"} for v in vals], target)
        now, d = time.time(), D.demo_data()
        for state in D.STATES:
            for copy in D.COPY:
                c = d["clients"][0] | {"state": state, "copy": copy, "reports": [], "clean": None, "last_backup": None}
                D.detail(d, c, now)
                D.overview(d | {"clients": [c], "offsite": False}, now)
        self.assertIn("Belum ada klien", D.overview(d | {"clients": []}, now))
        self.assertIn("DATA CONTOH", D.overview(d, now, True))

    def test_overview_charts_say_what_they_show(self):
        """Tiap grafik harus terbaca tanpa melihat gambarnya, dan yang gawat harus tampil di kartu hitam."""
        who = D.WHO.set(D.DEMO)
        self.addCleanup(D.WHO.reset, who)
        now, d = time.time(), D.demo_data()
        day = lambda n: time.strftime("%Y-%m-%d", time.gmtime(now - 86400 * n))
        c = d["clients"][0] | {"name": "a", "days": {day(0): [1, 1, 0], day(3): [0, 0, 2], day(5): [4, 0, 0], day(40): [9, 9, 9]}}
        m = D.matrix([c], now)
        self.assertIn(f"aria-label='a: 1 hari lulus, 27 hari tanpa uji; {day(3)} gagal pulih; {day(0)} curiga ransomware'", m)
        self.assertEqual((m.count("class=x "), m.count("class=fill"), m.count("class=o ")), (2, 1, 27))
        self.assertIn("5 dari 8 uji", m)
        now_, later = D.actions(d | {"notify": "TIDAK ADA"}, d["clients"], now)
        self.assertEqual([re.search("</i>(.*?):", x)[1] for x in now_], ["demo-clinic", "demo-hotel"])
        self.assertEqual(len(later), 1)
        self.assertNotIn("inv", D.overview(d | {"clients": [d["clients"][1]]}, now).split("<main")[1])
        rs = d["clients"][0]["reports"]
        h = D.changed(rs)
        self.assertIn("big bad", h)
        self.assertRegex(h, r"<b class=dot>1284</b>.*Biasanya \d+ sampai \d+\.")
        self.assertEqual(h.count("class='b bad'"), 1)
        self.assertEqual(D.changed([{k: v for k, v in r.items() if k != "changed"} for r in rs]), "")  # laporan dari versi lama
        for v in (0, 3):  # belum pernah berubah sama sekali
            D.changed([r | {"changed": v} for r in rs])

    def test_live_and_history(self):
        c = self.login()[1].split(";")[0]
        live = self.srv.live
        self.assertEqual(json.loads(self.req("GET", "/live.json", c)[2]), [])
        live.sample()
        time.sleep(.05)
        live.last = (*live.last[:2], live.last[2] - 10, *live.last[3:])  # tik CPU bisa belum berubah secepat ini
        live.sample()
        (t, rx, cpu, mem), = json.loads(self.req("GET", "/live.json", c)[2])
        self.assertTrue(rx >= 0 and 0 <= cpu <= 100 and 0 < mem < 100)
        who = D.WHO.set(D.DEMO)
        self.addCleanup(D.WHO.reset, who)
        demo = D.Live(True).data(1e9)
        self.assertEqual((len(demo), demo[-1][0]), (151, 1e9))
        self.assertTrue(all(0 <= v <= 100 for p in demo for v in p[1:]))
        # Riwayat disk dicatat tiap jam, dan file yang rusak tidak menghentikan dashboard.
        m = self.state / "metrics.json"
        first = m.read_text()
        S.cmd_publish(None)
        self.assertEqual(m.read_text(), first)
        m.write_text("rusak")
        S.cmd_publish(None)
        d = json.loads((self.state / "data.json").read_text())
        self.assertEqual((len(d["history"]), d["clients"][0]["size"], sum(map(sum, d["days"].values()))), (1, 0, 96))
        now, G = time.time(), 1e9
        d = D.demo_data() | {"generated": now, "disk": {"free": 100 * G, "total": 200 * G}}
        for grow, want in ((10 * G, ">10</b>"), (0, "stabil"), (-G, "stabil")):
            self.assertIn(want, D.storage(d | {"history": [[now - 86400 * i, 100 * G - grow * i] for i in range(9, -1, -1)]}))
        self.assertIn("setelah data terkumpul", D.storage(d | {"history": []}))
        old = {k: v for k, v in d.items() if k not in ("history", "days")}  # data.json dari versi sebelum 0.9
        old["clients"] = [{k: v for k, v in x.items() if k != "size"} for x in d["clients"]]
        D.overview(old, now)

    def test_every_text_is_translated(self):
        texts = {v for s in D.STATES.values() for v in s[2:] if v} | {v[1] for v in D.COPY.values()} | set(D.PLACES.values()) | {"LULUS", "CURIGA", "GAGAL"} | pages.TEXTS
        for mod in (D, pages, panels, report, notify):
            for n in ast.walk(ast.parse(Path(mod.__file__).read_text())):
                if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_" and isinstance(n.args[0], ast.Constant):
                    texts.add(n.args[0].value)
        self.assertEqual(texts, set(i18n.EN))  # tidak ada yang terlewat, dan tidak ada terjemahan mati
        for k, v in i18n.EN.items():
            self.assertEqual(set(re.findall(r"{(\w+)}", k)), set(re.findall(r"{(\w+)}", v)), k)

    def test_english_pages_have_no_indonesian(self):
        token = i18n.lang.set("en")
        self.addCleanup(i18n.lang.reset, token)
        words = re.compile(r"\b(klien|pulih|uji|detik|backup terakhir|terakhir|salinan|tidak|belum|yang|dari|jumlah|baris|harap|dapat|umpan|lulus|gagal|curiga|sandi|masuk|"
                           r"keluar|menit|jam|hari|bersih|temuan|contoh|laporan|semua|dan|berubah|hilang|melewati|terlampaui)\b", re.I)
        now, d = time.time(), D.demo_data()
        who = D.WHO.set(D.DEMO)
        self.addCleanup(D.WHO.reset, who)
        user = {"email": "a@b.co", "name": "A", "role": "engineer", "clients": ["x"], "until": now + 9e5, "ready": False, "expired": False, "last": None}
        rows = [{"t": now, "who": "unknown", "what": k, "client": "", "ok": i % 2 == 0, "info": ""} for i, k in enumerate(pages.WHAT)]
        out = [f() for f in (pages.signin, pages.setup)] + [pages.signin(k) for k in pages.ERRORS]
        out += [pages.second("x"), pages.setup_form("x", {"email": "a@b.co", "name": "A", "secret": "A" * 32}), pages.codes(["ab"], True), pages.invite("A", "ab"),
                pages.account(D.DEMO | {"codes": 8}), pages.users({"users": [user, user | {"ready": True, "until": None}, user | {"expired": True}]}), pages.person(["x"]), pages.person([], user, new=False),
                pages.audit({"rows": rows, "total": 30, "people": ["a"], "clients": ["x"]}, {}), pages.audit({"rows": [], "total": 0, "people": [], "clients": []}, {})]
        wait = [{"id": "1", "what": "notify_off", "client": "", "args": {"channel": "email"}, "who": "a", "reason": "x", "asked": now, "due": now},
                {"id": "2", "what": "keep", "client": "x", "args": {"keep": [2, 7, 30]}, "who": "a", "reason": "x", "asked": now, "due": now}]
        form = {"engines": ["postgres", "mssql"], "people": [{"email": "a@b.co", "name": "A", "role": "auditor"}]}
        one = {"name": "x", "official": "X", "max_gb": None, "rto": 90, "full": 2, "daily": 30, "monthly": 365, "used": 1e9, "every": 6, "max_age": 8}
        note = notify_view = {"health": "OK", "language": "en", "telegram": {"on": True, "chat": "1", "failing": True}, "personal": ["a@b.co"], "pending": wait[:1],
                              "email": {"on": True, "failing": False, "saved": True, "host": "h", "port": "25", "user": "u", "from": "f", "to": "t"}}
        off = notify_view | {"pending": [], "telegram": note["telegram"] | {"on": False}}
        out += [panels.client_new(form), panels.client_new(form | {"engines": ["postgres"], "people": []}), panels.client_file("x", "t", "mssql"), panels.client_file("x", "t", None, False),
                panels.client_edit(one, wait[1:], done=True), panels.client_edit(one, [], error="need_code"), panels.notifications(note, done=True), panels.notifications(off, chats={"1": "a"}),
                panels.notifications(off, chats={}), panels.notifications(off, failed="x", form="email"), panels.reports(d, done=True), panels.reports(d | {"clients": []})]
        out += [D.overview(d | {"clients": []}, now),
                 D.overview(d | {"offsite": False, "kit_ok": False, "notify": "GAGAL", "generated": 1, "disk": {"free": 1, "total": 100}}, now, True)]
        for c in d["clients"]:  # data demo apa adanya
            out += [D.detail(d, c, now, True), report.render(c["reports"])]
        found = ["file umpan hilang: a", "file umpan berubah: a", "3 file tampak terenkripsi, contoh: a", "2/2 file berubah atau hilang sejak titik bersih terakhir",
                 "RTO terlampaui: 3.5 > 1 detik", "melewati batas 5 detik", "tabel wajib tidak ada di manifest: a", "2 file tidak cocok dengan manifest, contoh: a",
                 "pemeriksaan gagal: jumlah baris a (harap 5 sampai 7, dapat 4)", "restore repo gagal: x", "PostgreSQL klien lebih baru dari lab (versi 16); pasang versi yang sama atau lebih baru di server VRAP", "manifest tidak valid: x"]
        for state in D.STATES:
            for copy in D.COPY:
                rs = [r | {"problems": found} for r in d["clients"][2]["reports"]]
                c = d["clients"][2] | {"state": state, "copy": copy, "reports": rs}
                out += [D.overview(d | {"clients": [c], "notify": "TIDAK ADA"}, now), D.detail(d, c, now), D.detail(d, c | {"clean": None}, now), report.render(rs)]
        for p in out:
            text = re.sub(r"<style>.*?</style>|<code>.*?</code>|<a class=btn href='\?lang.*?</a>|<[^>]*>", " ", p.replace("000_rekap_gaji", ""))
            self.assertIsNone(words.search(text), words.search(text) and text[max(0, words.search(text).start() - 60):][:140])
        self.assertIn("check failed: row count a (expected 5 to 7, got 4)", out[-1])
        self.assertEqual(D.number(1234.5) + D.number(9.5), "1,2349.5")
        # Nama pemeriksaan buatan klien dan isi berbahaya tidak diubah, dan tetap di-escape.
        self.assertEqual(i18n.message("saldo tidak minus"), "saldo tidak minus")
        self.assertEqual(i18n.message("file umpan hilang: {0} {x}"), "decoy file missing: {0} {x}")

    def test_language_switch(self):
        s, h, _ = self.req("GET", "/login?lang=en")
        self.assertEqual((s, h["Location"]), (303, "/login"))
        en = h["Set-Cookie"].split(";")[0]
        self.assertIn("<h1>Sign in</h1>", self.req("GET", "/login", en)[2])
        self.assertIn("<h1>Masuk</h1>", self.req("GET", "/login")[2])
        self.assertIn("<h1>Masuk</h1>", self.req("GET", "/login", "lang=<script>")[2])
        c = self.login()[1].split(";")[0] + "; " + en
        self.assertIn("<html lang=en>", self.req("GET", "/", c)[2])
        s, h, body = self.req("GET", "/client/toko/report", c)
        self.assertIn('filename="report-toko.html"', h["Content-Disposition"])
        self.assertIn("Recommended recovery point", body)
        for path, want in (("//jahat.test/x", "/jahat.test/x"), ("/%5cjahat.test", "/%5Cjahat.test"), ("/a%0d%0aX: y", "/a%0D%0AX%3A%20y")):
            self.assertEqual(self.req("GET", path.replace(" ", "%20") + "?lang=en")[1]["Location"], want)
        self.assertIsNone(self.req("GET", "/login?lang=xx")[1].get("Set-Cookie"))


if __name__ == "__main__":
    unittest.main()
