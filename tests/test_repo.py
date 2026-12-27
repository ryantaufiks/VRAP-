"""Alur penuh lewat TLS dan serangan dengan kredensial agent yang dicuri."""
import base64, hashlib, json, os, socket, ssl, subprocess, time, unittest, urllib.error, urllib.request, warnings
from pathlib import Path

from vrap.lab import PG_BIN
from vrap.repo import BIN, agent_backup, restic, server_snapshots, verify_all
from vrap.report import render
from tests.test_lab import LabTest as Base


def bcrypt(pw):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import crypt
    return crypt.crypt(pw, crypt.mksalt(crypt.METHOD_BLOWFISH, rounds=1024))


class RepoTest(unittest.TestCase):
    setUpClass = classmethod(Base.setUpClass.__func__)
    tearDownClass = classmethod(Base.tearDownClass.__func__)
    encrypt = Base.encrypt

    def setUp(self):
        Base.setUp(self)
        srv = self.work / "server"
        srv.mkdir()
        self.cert, tlskey = self.work / "cert.pem", self.work / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                        "-keyout", tlskey, "-out", self.cert], check=True, capture_output=True)
        self.pw = {u: os.urandom(18).hex() for u in ("demo", "lain")}
        ht = self.work / "htpasswd"
        ht.write_text("".join(f"{u}:{bcrypt(p)}\n" for u, p in self.pw.items()))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.proc = subprocess.Popen([BIN / "rest-server", "--append-only", "--private-repos", "--path", srv,
                                      "--htpasswd-file", ht, "--listen", f"127.0.0.1:{self.port}", "--tls",
                                      "--tls-cert", self.cert, "--tls-key", tlskey],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (self.proc.terminate(), self.proc.wait()))
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 1).close()
                break
            except OSError:
                time.sleep(0.05)
        self.key = os.urandom(24).hex()
        self.remote = {"repo": f"rest:https://localhost:{self.port}/demo/", "key": self.key,
                       "user": "demo", "password": self.pw["demo"], "cacert": self.cert}
        self.attacker("init", check=True)
        self.repo_dir = srv / "demo"

    def attacker(self, *args, check=False, timeout=None):
        """Restic dengan seluruh kredensial agent."""
        r = dict(self.remote)
        return restic(r.pop("repo"), r.pop("key"), *args, check=check, timeout=timeout, **r)

    def http(self, method, path, data=None, user="demo"):
        req = urllib.request.Request(f"https://localhost:{self.port}{path}", data=data, method=method)
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{self.pw[user]}".encode()).decode())
        try:
            with urllib.request.urlopen(req, context=ssl.create_default_context(cafile=self.cert)) as r:
                return r.status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def state(self):
        return {str(p.relative_to(self.repo_dir)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.repo_dir.rglob("*") if p.is_file() and p.parent.name != "locks"}

    def test_full_flow_recommends_clean_point(self):
        good = agent_backup(self.cfg, self.remote)[0]
        self.encrypt()
        bad = agent_backup(self.cfg, self.remote)[0]
        reports = verify_all(self.repo_dir, self.key, self.policy)
        self.assertEqual([(r["id"], r["verdict"]) for r in reports], [(good[:8], "LULUS"), (bad[:8], "CURIGA")],
                         [r["problems"] for r in reports])
        html = render(reports)
        self.assertIn(f"Recommended recovery point:</b> {good[:8]}", html)
        (Path(__file__).parent.parent / "sample-report.html").write_text(html)
        # Isi klien tidak boleh terbaca di penyimpanan tanpa kunci.
        blob = b"".join(p.read_bytes() for p in self.repo_dir.rglob("*") if p.is_file())
        self.assertNotIn(b"Faktur nomor", blob)
        self.assertNotEqual(restic(self.repo_dir, "salah", "snapshots", "--no-lock", check=False).returncode, 0)

    def test_hijacked_agent_cannot_destroy_backup(self):
        good = agent_backup(self.cfg, self.remote)[0]
        before = self.state()
        try:  # Restic mengulang DELETE yang ditolak +-1 menit; bukti utamanya perbandingan state di bawah.
            self.assertNotEqual(self.attacker("forget", good, "--prune", timeout=12).returncode, 0)
        except subprocess.TimeoutExpired:
            pass
        self.assertEqual({k: self.state().get(k) for k in before}, before)
        for rel in before:
            path = "/demo/" + (rel if not rel.startswith("data/") else "data/" + Path(rel).name)
            self.assertGreaterEqual(self.http("DELETE", path), 400, path)
            self.assertGreaterEqual(self.http("POST", path, b"rusak"), 400, path)
        self.assertGreaterEqual(self.http("DELETE", "/demo/"), 400)
        self.assertEqual({k: self.state().get(k) for k in before}, before)
        # Kunci sisa serangan tidak boleh menghentikan backup berikutnya.
        self.assertTrue(list((self.repo_dir / "locks").iterdir()))
        agent_backup(self.cfg, self.remote)
        self.assertEqual([r["verdict"] for r in verify_all(self.repo_dir, self.key, self.policy)], ["LULUS"] * 2)

    def test_clients_are_isolated(self):
        agent_backup(self.cfg, self.remote)
        for method, path in (("GET", "/demo/config"), ("GET", "/demo/snapshots/"), ("POST", "/demo/snapshots/" + "0" * 64)):
            self.assertIn(self.http(method, path, b"" if method == "POST" else None, user="lain"), (401, 403), path)

    def test_forged_date_does_not_win(self):
        """Penyerang mengirim snapshot terenkripsi bertanggal lampau dan masa depan."""
        good = agent_backup(self.cfg, self.remote)[0]
        self.encrypt()
        for when in ("2001-01-01 00:00:00", "2099-01-01 00:00:00"):
            (self.work / "x").mkdir(exist_ok=True)
            (self.work / "x" / "manifest.json").write_text(json.dumps({"created": 4e9}))
            self.attacker("backup", "--time", when, str(self.work / "x"), check=True)
        self.assertEqual(server_snapshots(self.repo_dir)[0][0][:8], good[:8])
        reports = verify_all(self.repo_dir, self.key, self.policy)
        self.assertEqual([r["verdict"] for r in reports], ["LULUS", "GAGAL", "GAGAL"])
        self.assertIn(f"Recommended recovery point:</b> {good[:8]}", render(reports))


if __name__ == "__main__":
    unittest.main()
