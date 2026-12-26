"""Uji nyata: PostgreSQL klien sementara -> agent -> lab sandbox. Jalankan: python3 -m unittest -v"""
import os, random, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path

from vrap.agent import collect, sha256
from vrap.lab import PG_BIN, verify
from vrap.report import render



class LabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="rp-"))
        cls.pg = cls.tmp / "pg"
        subprocess.run([f"{PG_BIN}/initdb", "--no-sync", "-D", cls.pg, "-U", "app", "-A", "trust", "-E", "UTF8"],
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run([f"{PG_BIN}/pg_ctl", "-D", cls.pg, "-w", "-l", cls.tmp / "log",
                        "-o", f"-c listen_addresses='' -k {cls.tmp}", "start"], check=True, stdout=subprocess.DEVNULL)
        cls.dsn = f"host={cls.tmp} user=app dbname=postgres"
        subprocess.run(["psql", "-Xq", "-v", "ON_ERROR_STOP=1", cls.dsn, "-c", """
            CREATE TABLE customers(id int PRIMARY KEY, name text);
            CREATE TABLE orders(id int PRIMARY KEY, customer_id int REFERENCES customers, total numeric);
            INSERT INTO customers SELECT g, 'Pelanggan '||g FROM generate_series(1,1000) g;
            INSERT INTO orders SELECT g, 1+g%1000, g*10 FROM generate_series(1,20000) g;"""], check=True)

    @classmethod
    def tearDownClass(cls):
        subprocess.run([f"{PG_BIN}/pg_ctl", "-D", cls.pg, "-m", "immediate", "stop"], stdout=subprocess.DEVNULL)
        shutil.rmtree(cls.tmp)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(dir=self.tmp))
        self.files = self.work / "live"
        self.files.mkdir()
        for i in range(20):
            (self.files / f"dokumen{i}.txt").write_text(f"Faktur nomor {i}\n" * 200)
        (self.files / "000_gaji.csv").write_text("nama,gaji\numpan,1\n" * 100)
        self.cfg = {"client": "demo", "dsn": self.dsn, "tables": ["customers", "orders"], "files_dir": self.files}
        self.policy = {"rto_seconds": 120, "tables": ["customers", "orders"],
                       "canaries": {"files/000_gaji.csv": sha256(self.files / "000_gaji.csv")},
                       "checks": [{"name": "tidak ada order yatim", "expect": 0, "sql":
                                   "SELECT count(*) FROM orders o LEFT JOIN customers c ON c.id=o.customer_id WHERE c.id IS NULL"}]}

    def backup(self, name):
        collect(self.cfg, self.work / name)
        return self.work / name

    def encrypt(self):
        rng = random.Random(1)
        for p in list(self.files.iterdir()):
            p.write_bytes(rng.randbytes(p.stat().st_size))

    def test_clean_then_ransomware(self):
        good = verify(self.backup("a"), self.policy)
        self.assertEqual(good["verdict"], "LULUS", good["problems"] + good["signals"])
        self.assertEqual({c["name"]: c["got"] for c in good["checks"]}["jumlah baris orders"], "20000")
        self.encrypt()
        bad = verify(self.backup("b"), self.policy, good["inventory"])
        self.assertEqual(bad["verdict"], "CURIGA", bad["problems"])
        self.assertEqual(len(bad["signals"]), 3)
        good["id"], bad["id"] = "backup-1", "backup-2"
        html = render([good, bad])
        self.assertIn("Recommended recovery point:</b> backup-1", html)

    def test_corrupt_dump_fails(self):
        d = self.backup("a")
        data = bytearray((d / "db.dump").read_bytes())
        data[len(data) // 2:] = b""
        (d / "db.dump").write_bytes(data)
        r = verify(d, self.policy)
        self.assertEqual(r["verdict"], "GAGAL")
        self.assertTrue(any(p.startswith("restore:") for p in r["problems"]), r["problems"])

        # Dump dari PostgreSQL yang lebih baru daripada lab: pesannya harus menjelaskan jalan keluarnya.
        d = self.backup("b")
        data = bytearray((d / "db.dump").read_bytes())
        self.assertEqual(data[:5], b"PGDMP")
        data[6] = 99
        (d / "db.dump").write_bytes(data)
        r = verify(d, self.policy)
        self.assertEqual(r["verdict"], "GAGAL")
        self.assertIn("PostgreSQL klien lebih baru dari lab", str(r["problems"]))

    def test_missing_table_and_wrong_business_rule_fail(self):
        self.cfg["tables"] = ["customers"]
        self.policy["checks"][0]["expect"] = 1
        r = verify(self.backup("a"), self.policy)
        self.assertEqual(r["verdict"], "GAGAL")
        self.assertEqual(len(r["problems"]), 2, r["problems"])

    def test_malicious_dump_cannot_reach_host(self):
        """SQL superuser di lab tidak boleh melihat home host, jaringan, atau menulis ke backup."""
        d = self.backup("a")
        probe = ("CREATE TEMP TABLE o(l text); COPY o FROM PROGRAM "
                 "'ls /home 2>/dev/null | wc -l; tail -n +3 /proc/net/dev | grep -vc lo: ; "
                 "touch /data/x 2>/dev/null && echo tulis || echo tolak'; "
                 "SELECT string_agg(trim(l), ',') FROM o")
        self.policy["checks"] = [{"name": "isolasi", "expect": "0,0,tolak", "sql": probe}]
        r = verify(d, self.policy)
        self.assertEqual(r["verdict"], "LULUS", r["problems"])
        self.assertFalse((d / "x").exists())

    def test_rto_breach_fails(self):
        self.policy["rto_seconds"] = 0.01
        self.assertEqual(verify(self.backup("a"), self.policy)["verdict"], "GAGAL")

    def test_report_escapes_client_data(self):
        r = verify(self.backup("a"), self.policy)
        r["id"], r["client"] = "x", "<script>alert(1)</script>"
        self.assertNotIn("<script>", render([r]))

    def test_stopped_verify_leaves_no_data(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "data").mkdir()
            (Path(t) / "tmp").mkdir()
            code = ("import sys; from pathlib import Path; from vrap.util import exit_on_signals; from vrap.lab import restore_in_sandbox; "
                    "exit_on_signals(); restore_in_sandbox(Path(sys.argv[1]), {'checks': []}, 60)")
            p = subprocess.Popen([sys.executable, "-c", code, Path(t) / "data"], env=os.environ | {"TMPDIR": f"{t}/tmp"})
            while not list(Path(t, "tmp").glob("rp-db-*")) and p.poll() is None:
                time.sleep(0.01)
            self.assertIsNone(p.poll())
            time.sleep(0.2)
            p.terminate()
            self.assertEqual(p.wait(20), 143)
            self.assertEqual(list(Path(t, "tmp").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
