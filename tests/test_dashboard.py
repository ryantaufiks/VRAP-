"""Dashboard: login, tidak ada rahasia yang bocor, dan data klien yang jahat tidak menjadi HTML."""
import ast, http.client, json, os, re, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from vrap import dashboard as D, i18n, notify, report, server_cli as S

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
        self.password = self.new_password()
        self.addCleanup(i18n.lang.reset, i18n.lang.set("id"))
        srv = D.create(self.web, 0, language="id")
        p = mock.patch.object(D.Handler, "log_message", lambda *a: None)
        p.start()
        self.addCleanup(p.stop)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        self.srv, self.port = srv, srv.server_port

    def new_password(self):
        with mock.patch("builtins.print") as p:
            S.cmd_dashboard_password(None)
        return p.call_args[0][0].split("\n")[0].split(": ")[1]

    def req(self, method, path, cookie="", body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body, {"Cookie": cookie, **headers})
        r = c.getresponse()
        text = r.read().decode()
        c.close()
        return r.status, r.headers, text

    def login(self, password=None, **headers):
        s, h, _ = self.req("POST", "/login", body=urlencode({"password": password or self.password}), **headers)
        return s, h.get("Set-Cookie") or ""

    def test_login_required_and_revoked(self):
        for path in ("/", "/client/toko", "/client/toko/report", "/live.json", "/tidakada"):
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
        self.req("POST", "/logout", c, "")
        self.assertEqual(self.req("GET", "/", c)[0], 303)
        c = self.login()[1].split(";")[0]
        old, self.password = self.password, self.new_password()
        self.assertEqual(self.req("GET", "/", c)[0], 303)  # ganti sandi mematikan sesi lama
        self.assertEqual(self.login(old)[0], 401)
        c = self.login()[1].split(";")[0]
        with mock.patch.object(D.time, "time", lambda n=time.time(): n + D.SESSION + 1):
            self.assertEqual(self.req("GET", "/", c)[0], 303)

    def test_no_secrets_and_escaped(self):
        c = self.login()[1].split(";")[0]
        published = "".join(p.read_text() for p in self.web.iterdir())
        self.assertNotIn("RAHASIA", published)
        self.assertNotIn(self.password, published)
        self.assertEqual({p.stat().st_mode & 0o777 for p in self.web.iterdir()}, {0o640})
        for path in ("/", "/client/toko", "/client/toko/report"):
            s, h, body = self.req("GET", path, c)
            self.assertEqual(s, 200, path)
            self.assertNotIn("<script", body.replace("<script src=/app.js defer></script>", ""))
            self.assertNotIn(" style=", body)  # diblokir CSP
            self.assertNotIn("unsafe-inline" if "report" not in path else "script-src 'self'", h["Content-Security-Policy"])
            self.assertIn("default-src 'none'", h["Content-Security-Policy"])
            self.assertEqual(h["Cache-Control"], "no-store")
        self.assertIn("disarankan:</b> id0,", body)  # laporan tetap menyebut titik bersih yang lama
        self.assertIn("ID id0", self.req("GET", "/client/toko", c)[2])
        for path in ("/client/..%2f..%2fauth.json", "/client/toko/../../auth.json", "/auth.json", "/data.json", "/client/lain"):
            self.assertEqual(self.req("GET", path, c)[0], 404, path)
        self.assertEqual(self.req("POST", "/login", body="x" * 5000)[0], 413)

    def test_problems_are_visible(self):
        c = self.login()[1].split(";")[0]
        body = self.req("GET", "/", c)[2]
        self.assertIn("0 dari 1 klien", body)
        self.assertIn("Curiga ransomware", body)
        self.assertIn("Recovery kit belum dibuat", body)
        self.assertIn("Salinan kedua tertinggal", body)
        self.assertNotIn("berhenti diperbarui", body)
        d = json.loads((self.web / "data.json").read_text())
        (self.web / "data.json").write_text(json.dumps(d | {"generated": time.time() - 3600}))
        for path in ("/", "/client/toko"):
            self.assertIn("berhenti diperbarui", self.req("GET", path, c)[2])
        (self.web / "data.json").unlink()
        self.assertEqual(self.req("GET", "/", c)[0], 503)

    def test_chart_and_empty_states(self):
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
        d = json.loads((self.web / "data.json").read_text())
        self.assertEqual((len(d["history"]), d["clients"][0]["size"], sum(map(sum, d["days"].values()))), (1, 0, 96))
        now, G = time.time(), 1e9
        d = D.demo_data() | {"generated": now, "disk": {"free": 100 * G, "total": 200 * G}}
        for grow, want in ((10 * G, "sekitar 10 hari"), (0, "stabil"), (-G, "stabil")):
            self.assertIn(want, D.storage(d | {"history": [[now - 86400 * i, 100 * G - grow * i] for i in range(9, -1, -1)]}))
        self.assertIn("setelah data terkumpul", D.storage(d | {"history": []}))
        old = {k: v for k, v in d.items() if k not in ("history", "days")}  # data.json dari versi sebelum 0.9
        old["clients"] = [{k: v for k, v in x.items() if k != "size"} for x in d["clients"]]
        D.overview(old, now)

    def test_every_text_is_translated(self):
        texts = {v for s in D.STATES.values() for v in s[3:] if v} | {v[2] for v in D.COPY.values()} | set(D.PLACES.values()) | {"LULUS", "CURIGA", "GAGAL"}
        for mod in (D, report, notify):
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
        pages = [D.login_page(i18n._("Sandi salah. Buat sandi baru dengan: sudo vrap-server dashboard-password")), D.overview(d | {"clients": []}, now),
                 D.overview(d | {"offsite": False, "kit_ok": False, "notify": "GAGAL", "generated": 1, "disk": {"free": 1, "total": 100}}, now, True)]
        for c in d["clients"]:  # data demo apa adanya
            pages += [D.detail(d, c, now, True), report.render(c["reports"])]
        found = ["file umpan hilang: a", "file umpan berubah: a", "3 file tampak terenkripsi, contoh: a", "2/2 file berubah atau hilang sejak titik bersih terakhir",
                 "RTO terlampaui: 3.5 > 1 detik", "melewati batas 5 detik", "tabel wajib tidak ada di manifest: a", "2 file tidak cocok dengan manifest, contoh: a",
                 "pemeriksaan gagal: jumlah baris a (harap 5 sampai 7, dapat 4)", "restore repo gagal: x", "PostgreSQL klien lebih baru dari lab (versi 16); pasang versi yang sama atau lebih baru di server VRAP", "manifest tidak valid: x"]
        for state in D.STATES:
            for copy in D.COPY:
                rs = [r | {"problems": found} for r in d["clients"][2]["reports"]]
                c = d["clients"][2] | {"state": state, "copy": copy, "reports": rs}
                pages += [D.overview(d | {"clients": [c], "notify": "TIDAK ADA"}, now), D.detail(d, c, now), D.detail(d, c | {"clean": None}, now), report.render(rs)]
        for p in pages:
            text = re.sub(r"<style>.*?</style>|<code>.*?</code>|<a class=btn href='\?lang.*?</a>|<[^>]*>", " ", p.replace("000_rekap_gaji", ""))
            self.assertIsNone(words.search(text), words.search(text) and text[max(0, words.search(text).start() - 60):][:140])
        self.assertIn("check failed: row count a (expected 5 to 7, got 4)", pages[-1])
        self.assertEqual(D.number(1234.5) + D.number(9.5), "1,2349.5")
        # Nama pemeriksaan buatan klien dan isi berbahaya tidak diubah, dan tetap di-escape.
        self.assertEqual(i18n.message("saldo tidak minus"), "saldo tidak minus")
        self.assertEqual(i18n.message("file umpan hilang: {0} {x}"), "decoy file missing: {0} {x}")

    def test_language_switch(self):
        s, h, _ = self.req("GET", "/login?lang=en")
        self.assertEqual((s, h["Location"]), (303, "/login"))
        en = h["Set-Cookie"].split(";")[0]
        self.assertIn("Sign in to VRAP", self.req("GET", "/login", en)[2])
        self.assertIn("Masuk ke VRAP", self.req("GET", "/login")[2])
        self.assertIn("Masuk ke VRAP", self.req("GET", "/login", "lang=<script>")[2])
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
