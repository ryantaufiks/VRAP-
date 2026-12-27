"""Pengaturan dari dashboard, dijalankan sungguhan: halaman web, soket pengelola, restic, dan server Telegram serta email tiruan."""
import http.client, json, os, re, shutil, subprocess, threading, time, unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from tests import test_notify
from vrap import accounts as A, dashboard as D, manager as M, notify as N, pages, server_cli as S, settings
from vrap.repo import restic, server_snapshots

PASSWORD = "kuda baterai jepit biru"


class SettingsTest(test_notify.DeliveryTest):
    # Hanya memakai server tiruannya, bukan menjalankan ulang tesnya.
    test_setup_and_alert_both_channels = test_bad_settings_are_not_saved = test_dashboard_shows_notifier_state = None

    def setUp(self):
        super().setUp()
        (self.state / "tls.crt").write_text("sertifikat")
        (self.state / "clients/toko.json").write_text(json.dumps({"key": "RAHASIA-KUNCI", "max_age_hours": 26, "max_gb": 20, "every_hours": 24, "policy": {"rto_seconds": 3600}}))
        (self.state / "clients/lain.json").write_text((self.state / "clients/toko.json").read_text())
        for d in ("repos/lain/snapshots", "reports/lain"):
            (self.state / d).mkdir(parents=True)
        self.now = time.time()
        for p in (mock.patch.object(A.time, "time", lambda: self.now), mock.patch.object(D.Handler, "log_message", lambda *a: None), mock.patch.object(S.stores, "write_receipts", lambda p: None)):
            p.start()
            self.addCleanup(p.stop)
        self.m = A.Manager(self.state, S.clients, lambda: json.loads((self.state / "data.json").read_text()), S.Actions())
        self.secrets, self.tokens = {}, {}
        for role, email, cl in (("owner", "bos@x.id", ()), ("engineer", "tek@x.id", ("toko",)), ("auditor", "aud@x.id", ("toko",)), ("client", "kli@x.id", ("toko",))):
            code = self.m.users.add(email, role, role, cl, None, S.clients())
            self.secrets[role] = self.m.call("setup_start", {"setup": code})["secret"]
            self.tokens[role] = self.m.call("setup_finish", {"setup": code, "password": PASSWORD, "code": self.code(role)})["token"]
        path = str(self.tmp / "s")
        man, web = M.Server(self.m, path), D.create(0, language="en", ask=lambda op, **a: M.ask(op, path, **a))
        for s in (man, web):
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.addCleanup(lambda s=s: (s.shutdown(), s.server_close()))
        self.port = web.server_port
        stop = threading.Event()  # pengganti vrap-notify-try.path

        def watch():
            while not stop.wait(.05):
                if (self.state / "notify-try.json").exists():
                    S.cmd_notify_try(None)
        t = threading.Thread(target=watch, daemon=True)
        t.start()
        self.addCleanup(lambda: (stop.set(), t.join()))
        S.cmd_publish(None)

    def code(self, role):
        self.now += 30
        return A.totp(self.secrets[role], int(self.now // 30))

    def req(self, path, role="owner", form=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        token = self.tokens[role]
        if form is not None:
            form = {"csrf": pages.csrf(token), "confirm": PASSWORD} | form
        c.request("GET" if form is None else "POST", path, None if form is None else urlencode(form, doseq=True), {"Cookie": f"vrap={token}"})
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, body, r.headers

    def client(self, name):
        return json.loads((self.state / f"clients/{name}.json").read_text())

    def whats(self):
        return [r["what"] for r in self.m.audit.rows()]

    TG = {"bot": "123:RAHASIA", "chat": "42", "language": "en"}

    def mail(self, **change):
        return {"host": "localhost", "port": str(self.smtp.server_address[1]), "user": "u", "password": "RAHASIA sandi", "from": "vrap@x.id", "to": "bos@x.id", "language": "en"} | change

    # ---------- izin

    def test_only_the_right_people(self):
        (self.state / "notify.json").write_text(json.dumps({"telegram_token": "1:a", "telegram_chat": "1"}))
        before = {p: p.read_text() for p in self.state.rglob("*.json") if p.name not in ("signins.json",)}
        ok_edit = {"official": "X", "rto": 3600, "max_gb": 5, "daily": 30, "monthly": 365, "max_age": 26}
        for role in ("engineer", "auditor", "client"):
            for path in ("/clients/new", "/notifications", "/client/lain/settings") + (() if role == "engineer" else ("/client/toko/settings",)):
                self.assertEqual(self.req(path, role)[0], 404, (role, path))
            for path, form in (("/clients/new", {"name": "baru", "tables": "t", "every": 1, "rto": 3600}), ("/client/toko/renew", {}), ("/client/lain/settings", ok_edit), ("/client/lain/renew", {}),
                               ("/notifications/telegram", self.TG), ("/notifications/off", {"channel": "telegram", "reason": "x", "code": "1"}), ("/reports", {"name": "X", "timezone": "UTC"}),
                               ("/clients/file", {"ticket": "x"})) + (() if role == "engineer" else (("/client/toko/settings", ok_edit),)):
                self.assertEqual(self.req(path, role, form)[0], 404 if path != "/clients/file" else 404, (role, path))
            body = self.req("/client/toko", role)[1]
            self.assertEqual("/client/toko/settings" in body, role == "engineer")
            self.assertNotIn("/clients/new", self.req("/", role)[1])
            body = self.req("/reports", role)[1]
            self.assertNotRegex(body, "lain<|company name")
        self.assertEqual({p: p.read_text() for p in before}, before)
        self.assertEqual(self.tg.calls, [])
        self.assertEqual(self.req("/client/toko/settings", "engineer", ok_edit)[0], 303)
        self.assertEqual(self.client("toko")["max_gb"], 5)
        for path in ("/client/toko/settings", "/clients/new", "/notifications/telegram", "/reports"):  # sandi salah
            self.assertEqual(self.req(path, "owner", ok_edit | self.TG | {"name": "x", "tables": "t", "every": 1, "timezone": "UTC", "confirm": "salah"})[0], 400)
        self.assertEqual(self.tg.calls, [])

    # ---------- klien

    def test_add_client_and_really_back_up(self):
        for change, text in (({"name": "Toko Baru"}, "lowercase"), ({"name": "../x"}, "lowercase"), ({"name": "toko"}, "already exists"), ({"tables": " , "}, "at least one table"),
                             ({"max_gb": "abc"}, "above 0"), ({"max_gb": "-1"}, "above 0"), ({"every": 30}, "1 to 24"), ({"rto": "x"}, "recovery time"), ({"engine": "mssql"}, "not set up"),
                             ({"official": "x" * 101}, "100 characters"), ({"people": ["bos@x.id"]}, "no longer registered"), ({"people": ["hantu@x.id"]}, "no longer registered")):
            s, body, _ = self.req("/clients/new", "owner", {"name": "baru", "official": "PT <b>Baru</b>", "tables": "orders", "every": 6, "rto": 3600, "engine": "postgres", "max_gb": "2,5"} | change)
            self.assertEqual(s, 400, change)
            self.assertIn(text, body)
            self.assertNotIn("PT <b>", body)
        self.assertEqual(S.clients(), ["lain", "toko"])
        s, body, _ = self.req("/clients/new", "owner", {"name": "baru", "official": "PT <b>Baru</b>", "tables": "orders, customers", "every": 6, "rto": 3600, "engine": "postgres", "max_gb": "2,5", "people": ["tek@x.id"]})
        self.assertEqual(s, 200)
        c = self.client("baru")
        self.assertEqual((c["max_gb"], c["every_hours"], c["max_age_hours"], c["policy"]["tables"]), (2.5, 6, 8, ["orders", "customers"]))
        self.assertNotIn(c["key"], body)
        ticket = re.search("name=ticket value='([^']+)'", body)[1]
        self.assertEqual(self.req("/clients/file", "engineer", {"ticket": ticket})[0], 404)
        s, raw, h = self.req("/clients/file", "owner", {"ticket": ticket})
        self.assertIn('filename="baru.enroll"', h["Content-Disposition"])
        self.assertEqual(self.req("/clients/file", "owner", {"ticket": ticket})[0], 410)  # hanya sekali
        f = json.loads(raw)
        self.assertEqual((f["key"], f["every_hours"], f["tables"], f["cacert"]), (c["key"], 6, ["orders", "customers"], "sertifikat"))
        self.assertIn(f"baru:{{SHA}}", (self.state / "htpasswd").read_text())
        self.assertIn("baru", self.req("/", "engineer")[1])  # langsung terlihat teknisi yang ditugaskan
        self.assertNotIn("baru", self.req("/", "auditor")[1])
        # Kunci di file itu benar-benar membuka tempat simpannya.
        src = self.tmp / "isi/files"
        src.mkdir(parents=True)
        (src / f["canary"]["name"]).write_text(f["canary"]["content"])
        # Belum ada backup: pendaftaran baru tetap bisa dibuat, dengan umpan baru.
        s, body, _ = self.req("/client/baru/renew", "owner", {})
        g = json.loads(self.req("/clients/file", "owner", {"ticket": re.search("name=ticket value='([^']+)'", body)[1]})[1])
        self.assertEqual(g["key"], f["key"])
        self.assertNotEqual((g["password"], g["canary"]), (f["password"], f["canary"]))
        (src / g["canary"]["name"]).write_text(g["canary"]["content"])
        repo = self.state / "repos/baru"
        restic(repo, g["key"], "backup", "files", cwd=self.tmp / "isi")
        # Sudah ada backup: umpan yang asli dipertahankan.
        s, body, _ = self.req("/client/baru/renew", "owner", {})
        k = json.loads(self.req("/clients/file", "owner", {"ticket": re.search("name=ticket value='([^']+)'", body)[1]})[1])
        self.assertEqual(k["canary"], g["canary"])
        self.assertEqual([w for w in self.whats() if w.startswith("client")], ["client_add", "client_file", "client_renew", "client_file", "client_renew", "client_file"])
        self.assertNotIn(f["key"], (self.state / "audit.jsonl").read_text() + (self.state / "data.json").read_text())

    def test_failed_registration_leaves_nothing(self):
        with mock.patch.object(S, "add_login", side_effect=OSError("disk penuh")), mock.patch("sys.stderr"):
            self.assertEqual(self.req("/clients/new", "owner", {"name": "baru", "tables": "t", "every": 1, "rto": 3600})[0], 503)
        self.assertFalse((self.state / "repos/baru").exists() or (self.state / "clients/baru.json").exists())
        self.assertEqual(self.req("/clients/new", "owner", {"name": "baru", "tables": "t", "every": 1, "rto": 3600})[0], 200)

    # ---------- masa simpan: lebih panjang langsung, lebih pendek menunggu

    def test_shorter_retention_waits_a_day(self):
        form = {"official": "PT Toko", "rto": 900, "max_gb": 50, "daily": 60, "monthly": 400, "max_age": 26}
        self.assertEqual(self.req("/client/toko/settings", "engineer", form)[0], 303)
        c = self.client("toko")
        self.assertEqual((c["keep"], c["max_gb"], c["policy"]["rto_seconds"], c["key"]), ([2, 60, 400], 50, 900, "RAHASIA-KUNCI"))
        self.assertEqual(json.loads((self.state / "branding.json").read_text())["clients"], {"toko": "PT Toko"})
        less = form | {"daily": 7, "monthly": 30, "max_gb": 60}
        for extra in ({}, {"asked": "1", "reason": "hemat"}, {"asked": "1", "reason": "", "code": "000000"}, {"asked": "1", "reason": "hemat", "code": "000000"}):
            s, body, _ = self.req("/client/toko/settings", "engineer", less | extra)
            self.assertEqual(s, 400)
            self.assertIn("name=code", body)
            self.assertIn("value='7'", body)
        self.assertEqual((self.client("toko")["max_gb"], settings.Pending(self.state).all()), (50, []))
        self.assertEqual(self.req("/client/toko/settings", "engineer", less | {"asked": "1", "reason": "hemat <b>", "code": self.code("engineer")})[0], 303)
        c = self.client("toko")
        self.assertEqual((c["keep"], c["max_gb"]), ([2, 60, 400], 60))  # batas berlaku sekarang, masa simpan belum
        row, = settings.Pending(self.state).all()
        for role in ("owner", "engineer"):
            body = self.req("/", role)[1]
            self.assertIn("Toko keeps daily backups for 7 days".replace("Toko", "Toko"), body.replace("toko", "Toko"))
            self.assertIn("hemat &lt;b&gt;", body)
        self.assertNotIn("7 days and", self.req("/", "auditor")[1])
        self.assertIn(f"change-{row['id']}", N.conditions(json.loads((self.state / "data.json").read_text())))
        S.apply_pending(row["due"] - 1)
        self.assertEqual(self.client("toko")["keep"], [2, 60, 400])
        # Teknisi klien lain tidak bisa membatalkan; yang ditugaskan bisa.
        self.m.users.edit("tek@x.id", "T", "engineer", ["lain"], None, S.clients())
        self.assertEqual(self.req("/changes/cancel", "engineer", {"id": row["id"]})[0], 404)
        self.assertEqual(self.req("/changes/cancel", "auditor", {"id": row["id"]})[0], 404)
        self.m.users.edit("tek@x.id", "T", "engineer", ["toko"], None, S.clients())
        self.assertEqual(self.req("/changes/cancel", "engineer", {"id": row["id"]})[0], 303)
        S.apply_pending(row["due"] + 1)
        self.assertEqual(self.client("toko")["keep"], [2, 60, 400])
        # Alarm yang lebih lambat juga ditunda; yang lebih cepat langsung.
        self.assertEqual(self.req("/client/toko/settings", "engineer", form | {"max_age": 72})[0], 400)
        self.assertEqual(self.req("/client/toko/settings", "engineer", form | {"max_age": 72, "asked": "1", "reason": "laptop", "code": self.code("engineer")})[0], 303)
        self.assertEqual(self.client("toko")["max_age_hours"], 26)
        self.assertIn("toko only counts as overdue after 72 hours", self.req("/", "owner")[1])
        self.req("/client/toko/settings", "engineer", form | {"max_age": 24})
        self.assertEqual(self.client("toko")["max_age_hours"], 24)
        S.apply_pending(self.now + settings.DELAY + 1)
        self.assertEqual(self.client("toko")["max_age_hours"], 72)
        for bad in ("5", "x", "721"):
            self.assertIn("overdue limit must be", self.req("/client/toko/settings", "owner", form | {"max_age": bad})[1])
        form["max_age"] = less["max_age"] = 72
        for bad in ({"daily": 1}, {"daily": "x"}, {"monthly": 6}):
            self.assertIn("Retention must be", self.req("/client/toko/settings", "owner", form | bad)[1])
        with mock.patch.object(S, "used", lambda n: 10 * 10**9):
            self.assertIn("smaller than what is already used", self.req("/client/toko/settings", "owner", form | {"max_gb": 9})[1])
        self.assertEqual(self.req("/client/toko/settings", "auditor", form | {"token": self.tokens["owner"], "op": "users"})[0], 404)  # nama kolom milik sistem diabaikan
        # Tanpa pembatalan, berlaku sesudah 24 jam.
        self.req("/client/toko/settings", "engineer", less | {"asked": "1", "reason": "hemat", "code": self.code("engineer")})
        self.now += settings.DELAY + 1
        S.cmd_publish(None)
        self.assertEqual((self.client("toko")["keep"], settings.Pending(self.state).all()), ([2, 7, 30], []))
        self.assertEqual([w for w in self.whats() if w.startswith("change")], ["change_ask", "change_cancel", "change_ask", "change_done", "change_ask", "change_done"])

    def test_accept_large_change(self):
        self.snapshot(1, "LULUS", 7200)
        self.snapshot(2, "CURIGA")
        S.cmd_publish(None)
        for role, seen in (("owner", True), ("engineer", True), ("auditor", False), ("client", False)):
            self.assertEqual("/client/toko/accept" in self.req("/client/toko", role)[1], seen)
        form = {"id": "id2", "reason": "pindah folder"}
        for role in ("auditor", "client"):
            self.assertEqual(self.req("/client/toko/accept", role, form | {"code": self.code(role)})[0], 404)
        self.assertEqual(self.req("/client/lain/accept", "engineer", form | {"code": self.code("engineer")})[0], 404)
        for bad in ({}, {"code": "000000"}, {"reason": "", "code": "1"}):
            self.assertEqual(self.req("/client/toko/accept", "engineer", form | bad)[0], 400)
        self.assertIn("Only the latest backup", self.req("/client/toko/accept", "engineer", form | {"id": "id1", "code": self.code("engineer")})[1])
        self.assertFalse((self.state / "accepted").exists())
        s, _b, h = self.req("/client/toko/accept", "engineer", form | {"code": self.code("engineer")})
        self.assertEqual((s, h["Location"]), (303, "/client/toko?accepted"))
        got = json.loads((self.state / f"accepted/{2:064x}.json").read_text())
        self.assertEqual((got["who"], got["reason"]), ("tek@x.id", "pindah folder"))
        self.assertIn("accept_backup", self.whats())

    def test_folder_client_from_the_page(self):
        s, body, _ = self.req("/clients/new", "owner", {"name": "laptop", "engine": "files", "tables": "", "every": 6, "rto": 3600, "max_gb": 40, "max_age": 72})
        self.assertEqual((s, self.client("laptop")["max_age_hours"], self.client("laptop")["policy"]["engine"]), (200, 72, "files"))
        self.assertIn("sudo vrap-agent setup --enroll laptop.enroll --files", body)
        self.assertIn(".\\vrap-agent.exe setup --enroll laptop.enroll --files &quot;C:\\Users", body)
        self.assertNotIn("--dsn", body)
        body = self.req("/clients/new", "owner", {"name": "basis", "engine": "postgres", "tables": "t", "every": 6, "rto": 3600})[1]
        self.assertIn("--dsn", body)
        self.assertEqual(self.req("/clients/new", "owner", {"name": "x", "engine": "files", "every": 6, "rto": 3600, "max_age": 3})[0], 400)

    # ---------- notifikasi

    def test_telegram_from_the_page(self):
        s, body, _ = self.req("/notifications/telegram", "owner", self.TG | {"chat": ""})
        self.assertIn("Operator", body)
        self.assertNotIn("RAHASIA", body)
        self.assertFalse((self.state / "notify.json").exists())
        self.assertEqual(self.req("/notifications/telegram", "owner", {"draft": "1", "chat": "42", "language": "id"})[0], 303)
        conf = json.loads((self.state / "notify.json").read_text())
        self.assertEqual(conf, {"telegram_token": "123:RAHASIA", "telegram_chat": "42", "language": "id"})
        self.assertIn("Tes notifikasi", self.tg.calls[-1][1]["text"])
        self.assertNotIn("RAHASIA", self.req("/notifications")[1])
        # Tujuan diganti: yang lama diberi tahu, dan token kosong berarti tetap.
        self.assertEqual(self.req("/notifications/telegram", "owner", {"bot": "", "chat": "77", "language": "id"})[0], 303)
        self.assertEqual([c[1]["chat_id"] for c in self.tg.calls[-2:]], ["77", "42"])
        self.assertIn("bos@x.id mengganti", self.tg.calls[-1][1]["text"])
        # Ditolak Telegram: yang tersimpan tidak berubah.
        self.tg.reject = True
        s, body, _ = self.req("/notifications/telegram", "owner", {"bot": "9:palsu", "chat": "1"})
        self.assertEqual(s, 400)
        self.assertIn("Unauthorized", body)
        self.assertNotIn("palsu", body)
        self.assertEqual(json.loads((self.state / "notify.json").read_text())["telegram_chat"], "77")
        for bad in ({"bot": "bukan token"}, {"bot": "1:a", "chat": "x y"}):
            self.assertEqual(self.req("/notifications/telegram", "owner", bad)[0], 400)
        self.assertEqual(list(self.state.glob("notify-try*")), [])  # token tidak tertinggal di file permintaan

    def test_email_from_the_page(self):
        self.assertEqual(self.req("/notifications/email", "owner", self.mail())[0], 303)
        self.assertIn("Test notification", self.smtp.mail[0]["Subject"])
        body = self.req("/notifications")[1]
        self.assertNotIn("RAHASIA", body)
        self.assertIn("vrap@x.id", body)
        self.assertEqual(self.req("/notifications/email", "owner", self.mail(password=""))[0], 303)
        n = len(self.smtp.mail)
        for change in ({"host": "jahat.test"}, {"port": "26"}, {"user": "lain"}):  # sandi tersimpan tidak pernah dikirim ke server lain
            s, body, _ = self.req("/notifications/email", "owner", self.mail(password="") | change)
            self.assertIn("only used for the same server", body)
        for change in ({"to": "bukan alamat"}, {"from": "a@b\nBcc: x@y"}, {"host": ""}, {"port": "0"}):
            self.assertEqual(self.req("/notifications/email", "owner", self.mail() | change)[0], 400)
        self.assertEqual(len(self.smtp.mail), n)

    def test_people_only_hear_about_their_clients(self):
        self.req("/notifications/email", "owner", self.mail())
        for email, role in (("tek@x.id", "engineer"), ("kli@x.id", "client"), ("aud@x.id", "auditor")):
            self.m.users.edit(email, role, role, ["toko"], None, S.clients(), alerts=role != "auditor")
        self.snapshot(1, "GAGAL")
        f = self.state / "repos/lain/snapshots" / ("2" * 64)
        f.write_text("")
        (self.state / f"reports/lain/{'2' * 64}.json").write_text((self.state / f"reports/toko/{1:064x}.json").read_text().replace("GAGAL", "CURIGA").replace(f"{1:064x}", "2" * 64))
        self.smtp.mail.clear()
        with self.assertRaises(SystemExit):
            S.cmd_notify(None)
        got = {m["To"]: m.get_content() for m in self.smtp.mail}
        self.assertEqual(set(got), {"bos@x.id", "tek@x.id"})  # klien tidak dikabari uji yang gagal, auditor tidak menyalakannya
        self.assertIn("lain", got["bos@x.id"])
        self.assertNotIn("lain", got["tek@x.id"])
        self.assertIn("toko", got["tek@x.id"])
        r = json.loads((self.state / f"reports/toko/{1:064x}.json").read_text())
        (self.state / f"reports/toko/{1:064x}.json").write_text(json.dumps(r | {"verdict": "CURIGA"}))
        self.smtp.mail.clear()
        with self.assertRaises(SystemExit):
            S.cmd_notify(None)
        self.assertIn("kli@x.id", {m["To"] for m in self.smtp.mail})
        self.m.users.edit("tek@x.id", "T", "engineer", [], None, S.clients(), alerts=True)
        self.smtp.mail.clear()
        with self.assertRaises(SystemExit):
            S.cmd_notify(None)
        self.assertNotIn("CURIGA", "".join(m.get_content() for m in self.smtp.mail if m["To"] == "tek@x.id"))

    def test_turning_off_waits_and_warns(self):
        self.req("/notifications/telegram", "owner", self.TG)
        off = {"channel": "telegram", "reason": "ganti ponsel"}
        self.assertEqual(self.req("/notifications/off", "owner", off)[0], 400)
        self.assertEqual(self.req("/notifications/off", "owner", off | {"code": self.code("owner")})[0], 303)
        self.assertIn("telegram_token", (self.state / "notify.json").read_text())
        with self.assertRaises(SystemExit):
            S.cmd_notify(None)
        self.assertIn("reduces protection: Telegram notifications turned off", self.tg.calls[-1][1]["text"])
        self.assertIn("ganti ponsel", self.req("/notifications")[1])
        row, = settings.Pending(self.state).all()
        self.assertEqual(self.req("/changes/cancel", "engineer", {"id": row["id"]})[0], 404)
        self.now += settings.DELAY + 1
        S.cmd_publish(None)
        self.assertFalse((self.state / "notify.json").exists())
        p = self.m.call("login", {"email": "bos@x.id", "password": PASSWORD})["pending"]  # sesi lama habis sesudah 24 jam
        self.tokens["owner"] = self.m.call("code", {"pending": p, "code": self.code("owner")})["token"]
        self.assertIn("Notifications are not set up", self.req("/", "owner")[1])
        self.assertEqual(self.req("/notifications/off", "owner", off | {"code": self.code("owner")})[0], 404)

    def test_sender_not_running(self):
        with mock.patch.object(S.Actions, "ask_network", lambda self, job, orig=S.Actions.ask_network: orig(self, job, 0)):
            s, body, _ = self.req("/notifications/telegram", "owner", self.TG)
        self.assertEqual(s, 400)
        self.assertIn("vrap-notify-try", body)

    # ---------- laporan

    def test_report_identity(self):
        self.snapshot(1, "LULUS")
        self.assertEqual(self.req("/reports", "owner", {"name": "MSP <i>", "contact": "a@b.co", "timezone": "Asia/Singapore"})[0], 303)
        body = self.req("/client/toko/report", "client")[1]
        self.assertIn("MSP &lt;i&gt;", body)
        self.assertIn("SGT", body)
        for bad in ({"timezone": "Mars/Base"}, {"timezone": "../etc/passwd"}, {"timezone": "UTC", "contact": "x" * 101}):
            self.assertEqual(self.req("/reports", "owner", bad)[0], 400)
        self.assertEqual(json.loads((self.state / "branding.json").read_text())["name"], "MSP <i>")


if __name__ == "__main__":
    unittest.main()
