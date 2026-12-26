"""Notifikasi: server email (STARTTLS) dan Telegram tiruan, tanpa mengirim apa pun ke luar."""
import copy, http.server, json, os, socketserver, ssl, subprocess, tempfile, threading, time, unittest
from email import message_from_bytes, policy
from pathlib import Path
from unittest import mock

from vrap import dashboard as D, notify as N, server_cli as S
from vrap.i18n import lang

H = 3600
CONF = {"smtp_host": "localhost", "smtp_user": "u", "smtp_password": "sandi berspasi", "mail_from": "vrap@contoh.test", "mail_to": "a@contoh.test, b@contoh.test",
        "telegram_token": "123:RAHASIA", "telegram_chat": "42", "language": "id"}


def client(name="toko", state="LULUS", verdict="LULUS", copy="OK"):
    r = {"id": "abc", "backup_time": 1.7e9, "verdict": verdict, "signals": ["files/rahasia-pasien.txt"], "problems": []}
    return {"name": name, "state": state, "last_backup": 1.7e9, "clean": r, "copy": copy, "max_age_hours": 26, "reports": [r] if verdict else []}


def data(*clients, free=.5, kit=True):
    return {"clients": list(clients), "disk": {"free": free, "total": 1}, "kit_ok": kit}


class LogicTest(unittest.TestCase):
    def setUp(self):
        self.sent, self.state, self.down = [], {}, set()

        def send(conf, channel, subject, body):
            if channel in self.down:
                raise N.NotifyError("mati")
            self.sent.append((channel, subject, body))
        p = mock.patch.object(N, "send", send)
        p.start()
        self.addCleanup(p.stop)

    def run_(self, d, hours, conf={"telegram_token": "x", "language": "id"}):
        self.sent.clear()
        errs = N.run(conf, d, self.state, "srv", 1.8e9 + hours * H)
        self.state = json.loads(json.dumps(self.state))  # seperti disimpan ke disk
        return errs

    def test_once_then_daily_then_resolved(self):
        bad = data(client(state="CURIGA", verdict="CURIGA"))
        self.run_(data(client()), 0)
        self.assertEqual(self.sent, [])
        self.run_(bad, 1)
        (_, subject, body), = self.sent
        self.assertIn("PENTING: 1 masalah di srv", subject)
        self.assertIn("ransomware", body)
        self.assertIn("Titik pulih bersih: abc", body)
        self.assertNotIn("rahasia-pasien", body)
        self.run_(bad, 2)
        self.assertEqual(self.sent, [])
        self.run_(bad, 25.1)
        self.assertIn("BELUM SELESAI", self.sent[0][2])
        self.run_(bad, 26)
        self.assertEqual(self.sent, [])
        self.run_(data(client()), 27)
        self.assertIn("Semua masalah selesai", self.sent[0][1])
        self.run_(data(client()), 28)
        self.assertEqual(self.sent, [])

    def test_attack_is_not_reported_as_solved(self):
        self.run_(data(client(state="CURIGA", verdict="CURIGA")), 0)
        self.run_(data(client(state="TERLAMBAT", verdict="CURIGA")), 30)  # penyerang mematikan agent
        self.assertNotIn("SELESAI\n- toko: backup terbaru tidak lagi", self.sent[0][2])
        self.assertIn("ransomware", self.sent[0][2])
        self.assertIn("berhenti datang", self.sent[0][2])
        self.run_(data(client(state="BELUM DIUJI", verdict="CURIGA")), 31)
        self.assertNotIn("tidak lagi mencurigakan", self.sent[0][2])
        self.run_(data(client(state="GAGAL", verdict="GAGAL")), 32)
        self.assertIn("GAGAL dipulihkan", self.sent[0][2])
        self.assertNotIn("SUDAH SELESAI", self.sent[0][2])

    def test_english_is_the_default(self):
        """Semua jenis pesan, tanpa sisa bahasa Indonesia."""
        full = client("full", "BELUM DIUJI") | {"full": True, "max_gb": 5}
        near = client("near", "TERLAMBAT", copy="TERTINGGAL") | {"max_gb": 1, "size": 9e8}
        bad = data(client(state="CURIGA", verdict="CURIGA"), client("down", "GAGAL", "GAGAL"), full, near, client("new", "BELUM ADA BACKUP", None), free=.03, kit=False)
        en, said = {"telegram_token": "x"}, []
        for d, hours in ((data(client()), 0), (bad, 1), (bad, 30), (data(client()), 31), (data(client()), 200)):
            self.run_(d, hours, en)
            said += [s + "\n" + b for _, s, b in self.sent]
        text = "\n".join(said)
        for want in ("URGENT: problems on srv", "shows signs of ransomware", "FAILED its recovery test", "stopped arriving", "never sent a backup", "still has not been tested",
                     "5 GB storage limit", "80% of the 1 GB", "3 hours behind", "3% of server storage", "recovery kit is missing", "STILL OPEN", "All problems resolved", "Weekly update"):
            self.assertIn(want, text)
        self.assertNotRegex(text, r"(?i)\b(yang|tidak|belum|sudah|masalah|klien|titik|salinan|masih|dari|lagi)\b")

    def test_grace_periods(self):
        waiting = data(client(state="BELUM DIUJI"), client("baru", "BELUM ADA BACKUP", None), kit=False)
        self.run_(waiting, 0)
        self.run_(waiting, 5.9)
        self.assertEqual(self.sent, [])
        self.run_(waiting, 6.1)
        self.assertIn("belum juga diuji", self.sent[0][2])
        self.run_(waiting, 24.1)
        self.assertIn("Recovery kit", self.sent[0][2])
        self.run_(waiting, 26.1)
        self.assertIn("belum pernah mengirim", self.sent[0][2])
        self.state = {}
        self.run_(data(client(state="BELUM DIUJI")), 0)   # normal tiap malam: diuji sebelum tenggang habis
        self.run_(data(client()), 1)
        self.run_(data(client(state="BELUM DIUJI")), 7)
        self.assertEqual(self.sent, [])

    def test_failed_channel_retries_alone(self):
        bad, conf = data(client(state="GAGAL", verdict="GAGAL"), free=.03), {"telegram_token": "x", "smtp_host": "y", "language": "id"}
        self.down = {"email"}
        self.assertEqual(self.run_(bad, 0, conf), {"email": "mati"})
        self.assertEqual([s[0] for s in self.sent], ["telegram"])
        self.assertEqual(N.health(conf, self.state, 1.8e9), "OK")
        self.run_(bad, 1.5, conf)
        self.assertEqual(self.sent, [])
        self.assertEqual(N.health(conf, self.state, 1.8e9 + 1.5 * H), "GAGAL")
        self.down = set()
        self.assertEqual(self.run_(bad, 2, conf), {})
        self.assertEqual([s[0] for s in self.sent], ["email"])
        self.assertIn("tersisa 3%", self.sent[0][2])
        self.assertEqual(N.health(conf, self.state, 1.8e9 + 2 * H), "OK")
        self.assertEqual(N.health(conf, self.state, 1.8e9 + 4 * H), "GAGAL")  # timer berhenti

    def test_weekly_sign_of_life(self):
        self.run_(data(client()), 0)
        self.run_(data(client()), 167)
        self.assertEqual(self.sent, [])
        self.run_(data(client()), 168)
        self.assertIn("masih bekerja", self.sent[0][2])
        self.run_(data(client()), 169)
        self.assertEqual(self.sent, [])


class SmtpServer(socketserver.ThreadingTCPServer):
    def handle_error(self, *a):
        pass  # klien memang harus memutus sambungan bila sertifikat tidak dipercaya


class Smtp(socketserver.StreamRequestHandler):
    def finish(self):
        super().finish()
        self.connection.close()

    def handle(self):
        say = lambda s: self.wfile.write(s.encode() + b"\r\n")
        tls, srv = False, self.server
        say("220 tiruan")
        while line := self.rfile.readline():
            cmd = line.decode().strip().split(" ")[0].upper()
            srv.log.append((tls, cmd))
            if cmd == "EHLO":
                say("250-tiruan\r\n250 AUTH PLAIN" if tls else "250-tiruan\r\n250 STARTTLS" if srv.starttls else "250 tiruan")
            elif cmd == "STARTTLS":
                say("220 mulai")
                self.connection = srv.ctx.wrap_socket(self.connection, server_side=True)
                self.rfile, self.wfile, tls = self.connection.makefile("rb"), self.connection.makefile("wb", 0), True
            elif cmd == "AUTH":
                say("235 ok" if srv.auth_ok else "535 sandi salah")
            elif cmd == "DATA":
                say("354 kirim")
                raw = b""
                while (x := self.rfile.readline()) != b".\r\n":
                    raw += x
                srv.mail.append(message_from_bytes(raw, policy=policy.default))
                say("250 ok")
            elif cmd == "QUIT":
                return say("221 dadah")
            else:
                say("250 ok")


class Telegram(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, body))
        code, r = 200, {"ok": True, "result": [{"message": {"chat": {"id": 42, "first_name": "Operator"}}}] if "getUpdates" in self.path else {}}
        if self.server.reject:
            code, r = 401, {"ok": False, "description": "Unauthorized"}
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(r).encode())


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t = Path(t.name)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                        "-addext", "subjectAltName=DNS:localhost", "-keyout", t / "k", "-out", t / "c"], check=True, capture_output=True)
        self.smtp = self.serve(SmtpServer(("127.0.0.1", 0), Smtp))
        self.smtp.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.smtp.ctx.load_cert_chain(t / "c", t / "k")
        self.smtp.log, self.smtp.mail, self.smtp.starttls, self.smtp.auth_ok = [], [], True, True
        self.tg = self.serve(http.server.ThreadingHTTPServer(("127.0.0.1", 0), Telegram))
        self.tg.calls, self.tg.reject = [], False
        self.state = t / "state"
        for d in ("clients", "repos/toko/snapshots", "reports/toko", "baseline", "offsite"):
            (self.state / d).mkdir(parents=True)
        (self.state / "server.json").write_text('{"host": "srv", "port": 1}')
        (self.state / "htpasswd").write_text("")
        (self.state / "clients/toko.json").write_text(json.dumps({"key": "RAHASIA-KUNCI", "max_age_hours": 26, "policy": {"rto_seconds": 60}}))
        (t / "web").mkdir()
        for p in (mock.patch.object(S, "STATE", self.state), mock.patch.object(S, "WEB", t / "web"), mock.patch("builtins.print"),
                  mock.patch.object(N, "TELEGRAM", f"http://127.0.0.1:{self.tg.server_address[1]}"), mock.patch.dict(os.environ, SSL_CERT_FILE=str(t / "c"))):
            p.start()
            self.addCleanup(p.stop)

    def serve(self, srv):
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        return srv

    def setup_(self, **change):
        conf = CONF | {"smtp_port": str(self.smtp.server_address[1])} | change
        S.cmd_notify_setup(mock.Mock(config="f", config_text="# contoh\n" + "\n".join(f"{k} = {v}" for k, v in conf.items())))

    def rejected(self, **change):
        with self.assertRaises(SystemExit) as c:
            self.setup_(**change)
        self.assertFalse((self.state / "notify.json").exists())
        self.assertNotIn("RAHASIA", str(c.exception))
        return str(c.exception)

    def snapshot(self, i, verdict, age=60):
        sid, t = f"{i:064x}", time.time() - age
        f = self.state / "repos/toko/snapshots" / sid
        f.write_text("")
        os.utime(f, (t, t))
        (self.state / f"reports/toko/{sid}.json").write_text(json.dumps({
            "id": f"id{i}", "snapshot": sid, "client": "toko", "backup_time": t, "tested_at": t, "verdict": verdict, "rto_seconds": 1, "rto_target": 60,
            "steps": {}, "problems": [], "signals": ["files/rahasia-pasien.txt"], "checks": []}))

    def test_setup_and_alert_both_channels(self):
        self.setup_()
        self.assertEqual((self.state / "notify.json").stat().st_mode & 0o777, 0o600)
        self.assertIn("Tes notifikasi", self.smtp.mail[0]["Subject"])
        self.assertNotIn((False, "AUTH"), self.smtp.log)  # sandi hanya lewat TLS
        self.assertNotIn((False, "MAIL"), self.smtp.log)
        self.snapshot(1, "LULUS", 7200)
        self.snapshot(2, "CURIGA")
        with self.assertRaises(SystemExit) as c:
            S.cmd_notify(None)
        self.assertEqual(c.exception.code, 0)
        text = self.smtp.mail[-1].get_content()
        path, body = self.tg.calls[-1]
        self.assertEqual((path, body["chat_id"]), ("/bot123:RAHASIA/sendMessage", "42"))
        for t in (text, body["text"]):
            self.assertIn("ransomware", t)
            self.assertIn("Titik pulih bersih: id1", t)
            self.assertNotIn("RAHASIA", t)
            self.assertNotIn("rahasia-pasien", t)
        n = len(self.smtp.mail)
        with self.assertRaises(SystemExit):
            S.cmd_notify(None)
        self.assertEqual(len(self.smtp.mail), n)
        S.cmd_publish(None)
        web = (self.tmp / "web/data.json").read_text()
        self.assertNotIn("RAHASIA", web)
        self.assertEqual(json.loads(web)["notify"], "OK")

    def test_bad_settings_are_not_saved(self):
        self.assertIn("telegram_chat=42   (Operator)", self.rejected(telegram_chat=""))
        self.assertIn("incomplete email settings: mail_to", self.rejected(mail_to=""))
        self.assertIn("not valid", self.rejected(telegram_token="RAHASIA"))
        self.assertIn("language must be", self.rejected(language="fr"))
        self.smtp.starttls = False
        self.assertIn("STARTTLS", self.rejected())
        self.smtp.starttls, self.smtp.auth_ok = True, False
        self.assertIn("sandi salah", self.rejected())
        self.smtp.auth_ok, self.tg.reject = True, True
        self.assertIn("Unauthorized", self.rejected())
        self.tg.reject = False
        with mock.patch.dict(os.environ):
            del os.environ["SSL_CERT_FILE"]
            self.assertIn("certificate verify failed", self.rejected())

    def test_dashboard_shows_notifier_state(self):
        self.addCleanup(lang.reset, lang.set("id"))
        d = D.demo_data()
        show = lambda v: D.overview(copy.deepcopy(d) | {"notify": v}, time.time())
        self.assertIn("Notifikasi gagal terkirim", show("GAGAL"))
        self.assertIn("Notifikasi belum disiapkan", show("TIDAK ADA"))
        self.assertNotIn("Notifikasi", show("OK"))


if __name__ == "__main__":
    unittest.main()
