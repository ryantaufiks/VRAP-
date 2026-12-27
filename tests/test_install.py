"""Paket .deb diekstrak lalu perintahnya dijalankan sebagai program terpasang, dari pendaftaran sampai laporan."""
import json, os, random, socket, subprocess, time, unittest
from pathlib import Path

from tests.test_lab import LabTest as Base

ROOT = Path(__file__).resolve().parent.parent


class InstallTest(unittest.TestCase):
    setUpClass = classmethod(Base.setUpClass.__func__)
    tearDownClass = classmethod(Base.tearDownClass.__func__)

    def run_(self, side, *args, ok=True):
        # Agent diuji seperti di bawah systemd: seluruh disk hanya-baca kecuali folder miliknya.
        jail = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--bind", self.tmp, self.tmp] \
            if side == "agent" else []
        r = subprocess.run([*jail, self.tmp / side / "usr/bin" / f"vrap-{side}", *map(str, args)],
                           env=self.env, capture_output=True, text=True, cwd="/")
        self.assertEqual(r.returncode == 0, ok, f"{args}: {r.stdout}{r.stderr}")
        self.assertNotIn("Traceback", r.stderr)
        return r.stdout + r.stderr

    def test_packages_end_to_end(self):
        for side in ("server", "agent"):
            deb, = (ROOT / "dist").glob(f"vrap-{side}_*.deb")
            subprocess.run(["dpkg-deb", "-x", deb, self.tmp / side], check=True)
        state, files, enroll = self.tmp / "state", self.tmp / "files", self.tmp / "toko.enroll"
        state.mkdir()
        files.mkdir()
        for i in range(20):
            (files / f"d{i}.txt").write_text(f"Faktur {i}\n" * 300)
        self.env = {"PATH": "/usr/bin", "HOME": str(self.tmp), "TMPDIR": str(self.tmp), "VRAP_STATE": str(state),
                    "VRAP_AGENT_CONF": str(self.tmp / "aconf"), "VRAP_AGENT_STATE": str(self.tmp / "astate")}
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertIn("not set up yet", self.run_("server", "status", ok=False))
        self.run_("server", "doctor")
        self.run_("server", "init", "--host", "127.0.0.1", "--port", port, "--max-size-gb", 1)
        self.run_("server", "init", "--host", "127.0.0.1", ok=False)
        srv = subprocess.Popen([self.tmp / "server/usr/bin/vrap-server", "serve"], env=self.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (srv.terminate(), srv.wait()))
        time.sleep(1)
        # Klien didaftarkan SETELAH server menyala: harus bisa langsung dipakai tanpa restart.
        self.run_("server", "add-client", "toko", "--tables", "customers,orders", "--out", enroll)
        self.assertEqual(enroll.stat().st_mode & 0o777, 0o600)
        self.run_("server", "add-client", "toko", "--tables", "x", "--out", self.tmp / "dup", ok=False)
        self.assertFalse((self.tmp / "dup").exists())
        self.run_("server", "add-client", "../jahat", "--tables", "x", "--out", self.tmp / "dup", ok=False)
        self.assertIn("do not put the password", self.run_(
            "agent", "setup", "--enroll", enroll, "--dsn", self.dsn + " password=x", "--files", files, ok=False))
        time.sleep(0.5)
        self.assertIn("cannot read the database", self.run_(
            "agent", "setup", "--enroll", enroll, "--dsn", f"host={self.tmp} user=tidakada dbname=postgres",
            "--files", files, ok=False))
        self.assertFalse((self.tmp / "aconf/agent.json").exists())
        self.run_("agent", "setup", "--enroll", enroll, "--dsn", self.dsn, "--files", files)
        self.assertEqual((self.tmp / "aconf/agent.json").stat().st_mode & 0o777, 0o600)
        self.run_("agent", "backup")
        self.assertIn("UNTESTED", self.run_("server", "status"))
        self.assertIn("PASSED", self.run_("server", "verify"))
        rng = random.Random(1)
        for p in list(files.iterdir()):
            p.write_bytes(rng.randbytes(p.stat().st_size))
        self.run_("agent", "backup")
        self.assertIn("OK ", self.run_("agent", "status"))
        self.assertIn("decoy file changed", self.run_("server", "verify", ok=False))
        status = self.run_("server", "status")
        self.assertIn("SUSPECT", status)
        good = json.loads(min((state / "reports/toko").glob("*.json"), key=lambda p: json.loads(p.read_text())["backup_time"]).read_text())
        self.assertEqual(good["verdict"], "LULUS")
        self.assertIn(good["id"], status)
        self.run_("server", "report", "toko", "--lang", "id", "--out", self.tmp / "lap.html")
        self.assertIn(f"disarankan:</b> {good['id']}", (self.tmp / "lap.html").read_text())
        self.run_("server", "report", "toko", "--out", self.tmp / "rep.html")
        english = (self.tmp / "rep.html").read_text()
        self.assertIn(f"Recommended recovery point:</b> {good['id']}", english)
        self.assertIn("decoy file changed", english)
        self.recover(files, enroll, good)
        # Backup yang berhenti datang harus terlihat, bukan tetap LULUS.
        for p in (state / "repos/toko/snapshots").iterdir():
            os.utime(p, (time.time() - 90000 - 9000, ) * 2)
        self.assertIn("OVERDUE", self.run_("server", "status"))

    def interrupted_and_full(self, state):
        """Uji memakai disk VRAP bila TMPDIR tidak diatur, membuang sisa yang terputus, dan tidak menyalahkan backup saat disk penuh."""
        env = self.env
        self.env = {k: v for k, v in env.items() if k != "TMPDIR"}
        left = state / "tmp/verify/rp-lab-sisa"
        left.mkdir(parents=True)
        (left / "db.dump").write_text("data klien")
        before = sorted((state / "reports/toko").iterdir())
        self.run_("agent", "backup")
        inner = self.tmp / "server/usr/lib/vrap-server/vrap/lab_inner.py"
        code = inner.read_text()
        inner.write_text('print(\'{"error": "restore: No space left on device", "steps": {}, "checks": []}\')')
        self.assertIn("COULD NOT BE TESTED", self.run_("server", "verify", ok=False))
        self.assertEqual(sorted((state / "reports/toko").iterdir()), before)  # tidak dicatat GAGAL
        self.assertIn("UNTESTED", self.run_("server", "status"))
        inner.write_text(code)
        self.assertIn(" PASSED ", self.run_("server", "verify"))
        self.assertEqual(list((state / "tmp/verify").iterdir()), [])
        self.env = env

    def psql(self, db, q):
        return subprocess.run(["psql", "-XAtq", "-d", self.dsn.rsplit(" dbname=", 1)[0] + f" dbname={db}", "-c", q], env=self.env,
                              capture_output=True, text=True, check=True).stdout.strip()

    def recover(self, files, enroll, good):
        out, new = self.tmp / "pulih", ["--admin-dsn", self.dsn.rsplit(" dbname=", 1)[0], "--database"]
        restore = lambda *a, ok=True: self.run_("agent", "restore", *a, ok=ok)
        before = {p.name: p.read_bytes() for p in files.iterdir()}
        self.assertIn(good["id"], restore())
        self.assertIn("--to is required", restore(good["id"], ok=False))
        self.assertIn("invalid backup ID", restore("latest", "--to", out, ok=False))
        self.assertIn("choose a new folder", restore(good["id"], "--to", files, ok=False))
        self.assertIn("already exists", restore(good["id"], "--to", out, *new, "postgres", ok=False))
        self.assertIn("does not exist", restore(good["id"], "--to", out, *new, "x", "--owner", "hantu", ok=False))
        self.assertIn("database names", restore(good["id"], "--to", out, *new, "a' b", ok=False))
        self.assertIn("restore failed", restore("0" * 8, "--to", out, *new, "x", ok=False))
        self.assertFalse(out.exists())  # tidak ada sisa dari percobaan yang gagal
        self.psql("postgres", "CREATE ROLE aplikasi")
        r = restore(good["id"], "--to", out, *new, "toko_pulih", "--owner", "aplikasi")
        self.assertIn("Done.", r)
        self.assertEqual(out.stat().st_mode & 0o777, 0o700)
        self.assertEqual((out / "files/files/d3.txt").read_text(), "Faktur 3\n" * 300)
        self.assertEqual(self.psql("toko_pulih", "SELECT count(*) FROM orders"), self.psql("postgres", "SELECT count(*) FROM orders"))
        self.assertEqual(self.psql("toko_pulih", "SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname='public'"), "aplikasi")
        self.assertEqual({p.name: p.read_bytes() for p in files.iterdir()}, before)  # data lama tidak disentuh

        # Mesin pengganti: pendaftaran baru, sandi lama mati, lalu setup menerima file hasil pemulihan.
        self.run_("server", "renew-client", "hantu", "--out", self.tmp / "e2", ok=False)
        self.run_("server", "renew-client", "toko", "--out", self.tmp / "e2")
        time.sleep(.5)
        self.assertIn("restore failed", restore(ok=False))
        self.assertIn("restore failed", restore("--enroll", enroll, ok=False))
        (self.tmp / "aconf/agent.json").unlink()
        restore(good["id"], "--to", self.tmp / "baru", "--enroll", self.tmp / "e2")
        self.run_("agent", "setup", "--enroll", self.tmp / "e2", "--dsn", self.dsn.rsplit(" dbname=", 1)[0] + " dbname=toko_pulih",
                  "--files", self.tmp / "baru/files/files")
        self.run_("agent", "backup")
        self.assertIn(" PASSED ", self.run_("server", "verify"))
        self.interrupted_and_full(self.tmp / "state")
        self.psql("postgres", "DROP DATABASE toko_pulih")
        self.psql("postgres", "DROP ROLE aplikasi")

    def test_recovery_reports_tampered_backup(self):
        from vrap import recover
        root = self.tmp / "rusak"
        (root / "files").mkdir(parents=True)
        (root / "files/a").write_text("asli")
        (root / "manifest.json").write_text(json.dumps({"row_counts": {}, "sha256": {"files/a": "0", "files/hilang": "0"}}))
        self.assertEqual(recover.check_manifest(root), ({}, ["files/a", "files/hilang"]))
        (root / "manifest.json").write_text("[]")
        self.assertIn("invalid manifest", recover.check_manifest(root)[1][0])


if __name__ == "__main__":
    unittest.main()
