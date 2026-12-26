"""Alur nyata SQL Server: agent Go (kode yang sama dengan rilis Windows, kecuali fungsi khusus Windows) -> server -> lab."""
import json, os, random, socket, subprocess, sys, time, unittest, tempfile, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / ".tools"
PASSWORD = "Uji-lokal-1234x"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless((TOOLS / "x-mssql").exists() and (TOOLS / "bin/vrap-agent-test").exists(), "SQL Server atau hasil go/build.sh tidak ada")
class MssqlTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.agent_dir, db = self.tmp / "agent", self.tmp / "db"
        for d in (self.agent_dir / "data", self.agent_dir / "staging", db, self.tmp / "state", self.tmp / "files"):
            d.mkdir(parents=True)
        self.sql_port = free_port()
        self.start(["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/opt", "--tmpfs", "/var/opt",
                    "--ro-bind", TOOLS / "x-mssql/opt/mssql", "/opt/mssql", "--bind", db, "/var/opt/mssql",
                    "--bind", self.agent_dir / "staging", self.agent_dir / "staging", "--die-with-parent", "/opt/mssql/bin/sqlservr"],
                   {"PATH": "/usr/bin", "HOME": "/tmp", "LD_LIBRARY_PATH": str(TOOLS / "mssql-stub"), "ACCEPT_EULA": "Y", "MSSQL_PID": "Developer",
                    "MSSQL_SA_PASSWORD": PASSWORD, "MSSQL_TCP_PORT": str(self.sql_port), "MSSQL_IP_ADDRESS": "127.0.0.1", "MSSQL_MEMORY_LIMIT_MB": "2048"})
        self.env = {"PATH": "/usr/bin", "HOME": str(self.tmp), "TMPDIR": str(self.tmp), "VRAP_STATE": str(self.tmp / "state"),
                    "VRAP_AGENT_TEST_DIR": str(self.agent_dir), "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
        self.files = self.tmp / "files"
        for i in range(20):
            (self.files / "Faktur Désember").mkdir(exist_ok=True)
            (self.files / "Faktur Désember" / f"d{i}.txt").write_text(f"Faktur {i}\n" * 300)

    def start(self, cmd, env):
        p = subprocess.Popen(list(map(str, cmd)), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))

    def sql(self, *batches, wait=False):
        r = subprocess.run([TOOLS / "bin/vrap-sql-test", f"127.0.0.1:{self.sql_port}", PASSWORD, "120" if wait else "0", *batches], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def run_(self, side, *args, ok=True):
        cmd = [TOOLS / "bin/vrap-agent-test"] if side == "agent" else [sys.executable, "-c", "from vrap.server_cli import main; main()"]
        r = subprocess.run([*map(str, cmd), *map(str, args)], env=self.env, capture_output=True, text=True, cwd="/")
        self.assertEqual(r.returncode == 0, ok, f"{args}: {r.stdout}{r.stderr}")
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn("panic", r.stderr)
        return r.stdout + r.stderr

    def reports(self):
        rs = [json.loads(p.read_text()) for p in (self.tmp / "state/reports/toko").glob("*.json")]
        return sorted(rs, key=lambda r: r["backup_time"])

    def test_full_flow(self):
        self.run_("server", "init", "--host", "127.0.0.1", "--port", free_port())
        self.assertIn("not set up", self.run_("server", "add-client", "toko", "--engine", "mssql", "--tables", "x", "--out", self.tmp / "x", ok=False))
        self.assertIn("accept-eula", self.run_("server", "mssql-setup", "--edition", "Developer", ok=False))
        self.sql("CREATE DATABASE [toko.utama]", "USE [toko.utama]", """
            CREATE TABLE customers(id int PRIMARY KEY, name nvarchar(50));
            CREATE TABLE dbo.orders(id int PRIMARY KEY, customer_id int REFERENCES customers, total money);
            CREATE TABLE jejak(id int IDENTITY PRIMARY KEY, waktu datetime2 DEFAULT SYSDATETIME());
            INSERT customers SELECT TOP 1000 ROW_NUMBER() OVER(ORDER BY (SELECT 1)), N'Pelanggan' FROM sys.all_columns;
            INSERT orders SELECT TOP 20000 ROW_NUMBER() OVER(ORDER BY (SELECT 1)), 1, 10 FROM sys.all_columns a, sys.all_columns b;""", wait=True)
        self.assertIn("sql server lab ready", self.run_("server", "mssql-setup", "--edition", "Developer", "--accept-eula").lower())
        self.start([sys.executable, "-c", "from vrap.server_cli import main; main()", "serve"], self.env)
        time.sleep(1)
        enroll, login = self.tmp / "toko.enroll", self.tmp / "login"
        login.write_text(f"sa\r\n{PASSWORD}\r\n")
        self.run_("server", "add-client", "toko", "--engine", "mssql", "--tables", "customers,dbo.orders,jejak", "--out", enroll)
        policy = self.tmp / "state/clients/toko.json"
        c = json.loads(policy.read_text())
        c["policy"]["checks"] = [{"name": "tidak ada order yatim", "expect": 0,
                                  "sql": "SELECT COUNT(*) FROM orders o LEFT JOIN customers c ON c.id=o.customer_id WHERE c.id IS NULL"}]
        policy.write_text(json.dumps(c))
        setup = ["setup", "--enroll", enroll, "--files", self.files, "--instance", f"127.0.0.1:{self.sql_port}", "--sql-login", login, "--database"]
        self.assertIn("database does not exist", self.run_("agent", *setup, "salah", ok=False))
        self.assertIn("cannot read required table", self.run_("agent", *setup, "master", ok=False))
        self.assertFalse((self.agent_dir / "data/agent.json").exists())
        self.run_("agent", *setup, "toko.utama")
        self.assertIn("already set up", self.run_("agent", *setup, "toko.utama", ok=False))
        self.assertIn("Last backup: never", self.run_("agent", "status"))

        # Aplikasi terus menulis selama backup; hasil pulih harus tetap dinyatakan cocok.
        self.start([TOOLS / "bin/vrap-sql-test", f"127.0.0.1:{self.sql_port}", PASSWORD, "0", "USE [toko.utama]",
                    "SET NOCOUNT ON; WHILE 1=1 BEGIN INSERT jejak DEFAULT VALUES; WAITFOR DELAY '00:00:00.002' END"], {"PATH": "/usr/bin"})
        time.sleep(1)
        self.run_("agent", "backup")
        self.assertIn(" OK ", self.run_("agent", "status"))
        self.assertEqual(list((self.agent_dir / "staging").iterdir()), [])  # data klien tidak tertinggal
        self.assertIn("PASSED", self.run_("server", "verify"))
        good, = self.reports()
        busy = next(x for x in good["checks"] if x["name"] == "jumlah baris jejak")
        self.assertIn(" sampai ", busy["expect"])
        self.assertEqual({x["name"]: x["got"] for x in good["checks"] if x != busy},
                         {"tidak ada order yatim": "0", "jumlah baris customers": "1000", "jumlah baris dbo.orders": "20000"})
        self.assertIn("checkdb", good["steps"])

        # Ransomware mengenkripsi file, dan aplikasi yang rusak menghapus pelanggan tanpa ordernya.
        rng = random.Random(1)
        for p in [p for p in self.files.rglob("*") if p.is_file()]:
            p.write_bytes(rng.randbytes(p.stat().st_size))
        self.run_("agent", "backup")
        self.assertIn("decoy file changed", self.run_("server", "verify", ok=False))
        self.assertEqual(self.reports()[-1]["verdict"], "CURIGA")
        self.sql("USE [toko.utama]", "ALTER TABLE orders NOCHECK CONSTRAINT ALL; DELETE customers WHERE id=1")
        self.run_("agent", "backup")
        self.run_("server", "verify", ok=False)
        bad = self.reports()[-1]
        self.assertEqual(bad["verdict"], "GAGAL")
        self.assertIn("tidak ada order yatim (harap 0, dapat 20000)", " ".join(bad["problems"]))
        self.assertIn(good["id"], self.run_("server", "status"))  # titik bersih tetap disarankan

        # Pemulihan ke folder dan database baru; database asli yang rusak tidak disentuh.
        out = self.tmp / "pulih"
        restore = lambda *a, ok=True: self.run_("agent", "restore", *a, ok=ok)
        self.assertIn(good["id"], restore())
        self.assertIn("--to is required", restore(good["id"], ok=False))
        self.assertIn("invalid backup ID", restore("latest", "--to", out, ok=False))
        self.assertIn("choose a new folder", restore(good["id"], "--to", self.files, ok=False))
        self.assertIn("already exists", restore(good["id"], "--to", out, "--database", "toko.utama", ok=False))
        self.assertIn("restore failed", restore("0" * 8, "--to", out, "--database", "toko_pulih", ok=False))
        self.assertFalse(out.exists())
        r = restore(good["id"], "--to", out, "--database", "toko_pulih")
        self.assertIn("customers 1000 rows, dbo.orders 20000 rows", r)
        self.assertEqual((out / "files/Faktur Désember/d3.txt").read_text(), "Faktur 3\n" * 300)
        self.assertEqual(list((self.agent_dir / "staging").iterdir()), [])
        self.sql("USE [toko_pulih]", "IF (SELECT COUNT(*) FROM customers) <> 1000 THROW 50000, 'salah', 1",
                 "USE [toko.utama]", "IF (SELECT COUNT(*) FROM customers) <> 999 THROW 50000, 'asli tersentuh', 1")
        self.assertIn("already exists", restore(good["id"], "--to", self.tmp / "x", "--database", "toko_pulih", ok=False))

        # Agent yang dibajak tidak bisa menghapus backup.
        cfg = json.loads((self.agent_dir / "data/agent.json").read_text())
        snaps = self.tmp / "state/repos/toko/snapshots"
        before = {p.name: p.read_bytes() for p in snaps.iterdir()}
        r = subprocess.run(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code}", "-X", "DELETE", "-u", f"{cfg['user']}:{cfg['password']}",
                            cfg["repo"].removeprefix("rest:") + "snapshots/" + next(iter(before))], capture_output=True, text=True)
        self.assertEqual(r.stdout, "403")
        self.assertEqual({p.name: p.read_bytes() for p in snaps.iterdir()}, before)

        # Mesin pengganti: belum disiapkan, memakai pendaftaran baru.
        self.run_("server", "renew-client", "toko", "--out", self.tmp / "e2")
        time.sleep(.5)
        restore(ok=False)
        (self.agent_dir / "data/agent.json").unlink()
        restore(good["id"], "--to", self.tmp / "baru", "--enroll", self.tmp / "e2", "--instance", f"127.0.0.1:{self.sql_port}", "--sql-login", login)
        self.assertTrue((self.tmp / "baru/db.bak").exists())


class MssqlLabTest(unittest.TestCase):
    @unittest.skipUnless((TOOLS / "x-mssql").exists(), "SQL Server tidak ada")
    def test_corrupt_bak_fails(self):
        from vrap.agent import sha256
        from vrap.lab import verify
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "db.bak").write_bytes(random.Random(1).randbytes(1 << 20))
            (root / "manifest.json").write_text(json.dumps({"row_counts": {"a": [1, 2]}, "sha256": {"db.bak": sha256(root / "db.bak")}}))
            rep = verify(root, {"engine": "mssql", "mssql_pid": "Developer", "tables": ["a"], "rto_seconds": 300})
        self.assertEqual(rep["verdict"], "GAGAL")
        self.assertIn("restore:", rep["problems"][0])


if __name__ == "__main__":
    unittest.main()
