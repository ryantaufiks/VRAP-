"""Klien tanpa database: beberapa folder pribadi atau folder kerja. Alur yang sama dijalankan dengan agent Linux dan
agent Windows (kode Go yang sama dengan rilisnya, kecuali fungsi khusus Windows)."""
import json, os, random, shutil, socket, subprocess, sys, tempfile, time, unittest, zlib
from pathlib import Path

from vrap import folders
from vrap.lab import decoys, random_files, ransomware_signals

ROOT = Path(__file__).resolve().parent.parent
GO = ROOT / ".tools/bin/vrap-agent-test"
DECOY = "000_payroll_summary.csv"


class RulesTest(unittest.TestCase):
    def test_names_and_exclusions(self):
        self.assertEqual(folders.label("/home/a/My Documents", []), "My-Documents")
        self.assertEqual(folders.label("/srv/Data", ["data", "data-2"]), "Data-3")
        self.assertEqual(folders.label("/", []), "root")
        for rel, want in (("a/.cache/x", False), ("a/.cache", True), ("NODE_MODULES", True), ("x/thumbs.db", True), (".Trash-1000", True), ("cache", False),
                          (".local/share/Trash", True), ("Trash", False), ("~$surat.docx", True), ("film.iso", False)):
            self.assertEqual(folders.excluded(rel, folders.EXCLUDE), want, rel)
        self.assertTrue(folders.excluded("a/film.ISO", ["*.iso"]))

    def inv(self, **files):
        return {f"files/x/{k.replace('__', '.')}": {"sha256": str(v), "size": 9000, "entropy": 7.9 if v < 0 else 4, "peak": 7.9 if v < 0 else 4, "known": False} for k, v in files.items()}

    def test_mixed_folders_look_at_change(self):
        text = {f"t{i}": i + 1 for i in range(100)}
        vault = {"brankas": -1, "kunci": -2}
        base = self.inv(**text, **vault)
        look = lambda now, before=base: len(random_files(now, before, True))
        self.assertEqual(look(base, None), 0)                       # beberapa file terenkripsi milik pengguna: wajar
        self.assertEqual(look(self.inv(**{f"r{i}": -i - 1 for i in range(9)}), None), 9)
        self.assertEqual(look(self.inv(**text | vault | {"brankas": -9})), 0)  # brankas yang sama disimpan ulang
        self.assertEqual(look(self.inv(**text | vault | {"t1": -5, "t2": -6})), 0)
        self.assertEqual(look(self.inv(**text | vault | {"t1": -5, "t2": -6, "t3": -7})), 3)
        new = lambda n: {f"n{i}": -i - 1 for i in range(n)}
        self.assertEqual(look(self.inv(**text, **vault, **new(9))), 0)
        self.assertEqual(look(self.inv(**text, **vault, **new(10))), 10)
        self.assertEqual(len(random_files(self.inv(**text, t200=-1), base, False)), 1)  # folder aplikasi tetap ketat

    def test_decoy_in_every_folder(self):
        f = lambda **k: {f"files/{n}/{DECOY}": {"sha256": v, "size": 1, "entropy": 1, "peak": 1, "known": False} for n, v in k.items()}
        c = {f"files/{DECOY}": "ok"}
        self.assertEqual(ransomware_signals(f(a="ok", b="ok"), f(a="ok", b="ok"), c, mixed=True), [])
        self.assertEqual(ransomware_signals(f(a="ok", b="ok", c="ok"), f(a="ok", b="ok"), c, mixed=True), [])
        self.assertEqual(ransomware_signals({}, None, c, mixed=True), [f"file umpan hilang: files/{DECOY}"])
        self.assertIn(f"file umpan hilang: files/b/{DECOY}", ransomware_signals(f(a="ok"), f(a="ok", b="ok"), c, mixed=True))
        self.assertIn(f"file umpan berubah: files/b/{DECOY}", ransomware_signals(f(a="ok", b="x"), f(a="ok", b="ok"), c, mixed=True))
        self.assertEqual(decoys({"files/a/lain-" + DECOY: 1}, f"files/{DECOY}"), [])


class LinuxAgentTest(unittest.TestCase):
    side = "linux"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-"))
        self.addCleanup(self.clean)
        self.state = self.tmp / "state"
        for d in ("state", "web", "agent"):
            (self.tmp / d).mkdir()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp), "TMPDIR": str(self.tmp), "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1",
                    "VRAP_STATE": str(self.state), "VRAP_WEB_STATE": str(self.tmp / "web"), "VRAP_AGENT_CONF": str(self.tmp / "agent/conf"),
                    "VRAP_AGENT_STATE": str(self.tmp / "agent/state"), "VRAP_AGENT_TEST_DIR": str(self.tmp / "agent")}
        self.server("init", "--host", "127.0.0.1", "--port", port)
        srv = subprocess.Popen([sys.executable, "-c", "from vrap.server_cli import main; main()", "serve"], env=self.env, cwd="/", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (srv.terminate(), srv.wait()))
        time.sleep(1)
        self.rng = random.Random(5)
        self.docs, self.work = self.tmp / "rumah/My Documents", self.tmp / "kerja/Désain"
        for d in (self.docs / "surat", self.docs / ".cache/x", self.work / "node_modules/a", self.work / ".git/objects/ab", self.work / "kosong"):
            d.mkdir(parents=True)
        for i in range(30):
            (self.docs / "surat" / f"surat {i}.txt").write_text(f"Yang terhormat, nomor {i}\n" * 200)
            (self.work / f"catatan-é{i}.md").write_text(f"# Catatan {i}\n" * 200)
            (self.work / ".git/objects/ab" / f"{i:038x}").write_bytes(zlib.compress(self.rng.randbytes(6000)))  # wajar di folder kerja
        (self.docs / ".cache/x/sampah").write_text("x")
        (self.work / "node_modules/a/index.js").write_text("x")
        (self.docs / "kunci.kdbx").write_bytes(b"\x03\xd9\xa2\x9a" + self.rng.randbytes(9000))
        (self.docs / "brankas.bin").write_bytes(self.rng.randbytes(9000))  # terenkripsi oleh pemiliknya sendiri
        (self.docs / "tautan").symlink_to("surat")
        os.mkfifo(self.docs / "pipa")
        os.utime(self.docs / "surat/surat 1.txt", (1_600_000_000, 1_600_000_000))

    def clean(self):
        subprocess.run(["chmod", "-R", "u+rwx", self.tmp], check=False)
        shutil.rmtree(self.tmp)

    def run_(self, cmd, args, ok):
        r = subprocess.run([*map(str, cmd), *map(str, args)], env=self.env, capture_output=True, text=True, cwd="/")
        self.assertEqual(r.returncode == 0, ok, f"{args}: {r.stdout}{r.stderr}")
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotIn("panic", r.stderr)
        return r.stdout + r.stderr

    def server(self, *args, ok=True):
        return self.run_([sys.executable, "-c", "from vrap.server_cli import main; main()"], args, ok)

    def agent(self, *args, ok=True):
        return self.run_([sys.executable, "-c", "from vrap.agent_cli import main; main()"], args, ok)

    def report(self):
        rs = [json.loads(p.read_text()) for p in (self.state / "reports/laptop").glob("*.json")]
        return max(rs, key=lambda r: r["backup_time"])

    def cycle(self, want):
        """Satu backup dan satu uji pulih. Mengembalikan laporannya."""
        time.sleep(1.1)
        self.agent("backup")
        self.server("verify", ok=want == "LULUS")
        r = self.report()
        self.assertEqual(r["verdict"], want, r["problems"] + r["signals"])
        return r

    def setup_agent(self):
        self.server("add-client", "laptop", "--out", self.tmp / "e")
        e = json.loads((self.tmp / "e").read_text())
        self.assertEqual((e["engine"], e["tables"]), ("files", []))
        two = ["--files", self.docs, "--files", self.work]
        self.assertIn("overlap", self.agent("setup", "--enroll", self.tmp / "e", *two, "--files", self.docs / "surat", ok=False))
        self.assertIn("agent's own files", self.agent("setup", "--enroll", self.tmp / "e", "--files", self.tmp, ok=False))
        self.assertIn("does not exist", self.agent("setup", "--enroll", self.tmp / "e", "--files", self.tmp / "hantu", ok=False))
        self.assertFalse((self.docs / DECOY).exists())
        out = self.agent("setup", "--enroll", self.tmp / "e", *two, "--exclude", "*.iso")
        self.assertIn("My Documents", out)
        self.assertIn("*.iso", out)
        self.assertTrue((self.docs / DECOY).exists() and (self.work / DECOY).exists())
        self.assertIn("already set up", self.agent("setup", "--enroll", self.tmp / "e", *two, ok=False))

    def test_whole_life(self):
        self.setup_agent()
        secret = self.docs / "surat/surat 3.txt"
        secret.chmod(0)
        time.sleep(1.1)
        out = self.agent("backup")
        self.assertIn("1 files could not be read", out)
        self.assertIn("My-Documents/surat/surat 3.txt", out)
        self.assertIn("could not be read", self.agent("status"))
        self.assertIn("PASSED", self.server("verify"))
        first = self.report()
        self.assertEqual(first["skipped"], ["My-Documents/surat/surat 3.txt"])
        self.assertEqual([c["ok"] for c in first["checks"]], [True])
        self.server("report", "laptop", "--out", self.tmp / "r.html")
        html = (self.tmp / "r.html").read_text()
        self.assertIn("1 files could not be read on the client's machine", html)
        self.assertNotIn("What the database contains", html)
        self.assertNotIn("surat 3", html)
        secret.chmod(0o600)

        # Pekerjaan sehari-hari tidak memicu alarm.
        for i in range(8):
            (self.docs / "surat" / f"surat {i}.txt").write_text("diubah\n" * 50)
        for i in range(40):
            (self.work / ".git/objects/ab" / f"{i + 99:038x}").write_bytes(zlib.compress(self.rng.randbytes(6000)))
        (self.docs / "brankas.bin").write_bytes(self.rng.randbytes(9000))
        self.assertEqual(self.cycle("LULUS")["skipped"], [])

        # Pemulihan: isi, waktu, dan folder kosong kembali; cache tidak pernah ikut.
        out = self.tmp / "pulih"
        self.assertIn(self.report()["id"], self.agent("restore"))
        self.agent("restore", self.report()["id"], "--to", out)
        got = {str(p.relative_to(out / "files")) for p in (out / "files").rglob("*") if p.is_file() and not p.is_symlink()}
        want = {f"{n}/{p.relative_to(d)}" for n, d in (("My-Documents", self.docs), ("Désain", self.work)) for p in d.rglob("*")
                if p.is_file() and not p.is_symlink() and not {".cache", "node_modules"} & set(p.parts)}
        self.assertEqual(got, want)
        old = out / "files/My-Documents/surat/surat 1.txt"
        self.assertEqual(old.read_text(), (self.docs / "surat/surat 1.txt").read_text())
        self.assertEqual(int((out / "files/My-Documents/surat/surat 20.txt").stat().st_mtime), int((self.docs / "surat/surat 20.txt").stat().st_mtime))
        self.assertTrue((out / "files/Désain/kosong").is_dir())

        # Merapikan folder: curiga, lalu disetujui, lalu normal lagi.
        for i in range(30):
            (self.work / f"catatan-é{i}.md").unlink()
        shutil.rmtree(self.work / ".git")
        r = self.cycle("CURIGA")
        self.assertIn("only the latest backup", self.server("accept-backup", "laptop", first["id"], "--reason", "x", ok=False))
        self.server("accept-backup", "laptop", r["id"], "--reason", " ", ok=False)
        self.server("accept-backup", "laptop", r["id"], "--reason", "proyek selesai <b>")
        self.assertIn("PASSED", self.server("verify"))
        r = self.report()
        self.assertEqual((r["verdict"], r["accepted"]["reason"]), ("LULUS", "proyek selesai <b>"))
        self.assertTrue(r["signals"])  # yang ditemukan tetap tercatat
        self.server("report", "laptop", "--out", self.tmp / "r2.html")
        html = (self.tmp / "r2.html").read_text()
        self.assertIn("proyek selesai &lt;b&gt;", html)
        self.assertNotIn("None found", html)
        self.cycle("LULUS")

        # Menambah folder tidak memicu alarm; menghapus folder harus disetujui.
        new = self.tmp / "foto"
        new.mkdir()
        (new / "a.txt").write_text("foto")
        self.assertIn(str(new), self.agent("folders", "--add", new, "--exclude", "*.tmp"))
        self.assertIn("overlap", self.agent("folders", "--add", new, ok=False))
        self.cycle("LULUS")
        self.assertIn("this list" if self.side == "linux" else "on the list", self.agent("folders", "--remove", self.tmp, ok=False))
        self.agent("folders", "--remove", new)
        self.assertNotIn(str(new), self.agent("folders"))
        r = self.cycle("CURIGA")
        self.assertEqual(r["signals"], [f"file umpan hilang: files/foto/{DECOY}"])

    def test_attack(self):
        self.setup_agent()
        good = self.cycle("LULUS")
        # Hanya satu folder yang diserang, dan umpannya dilewati.
        for i in range(6):
            p = self.docs / "surat" / f"surat {i}.txt"
            p.write_bytes(self.rng.randbytes(4000))
        r = self.cycle("CURIGA")
        self.assertIn("6 file tampak terenkripsi", r["signals"][0])
        (self.docs / DECOY).write_bytes(self.rng.randbytes(500))
        self.assertIn(f"file umpan berubah: files/My-Documents/{DECOY}", self.cycle("CURIGA")["signals"])
        self.assertIn(good["id"], self.server("status", ok=True))
        # Mesin pengganti: umpan yang asli diambil dari salah satu folder di backup.
        self.server("renew-client", "laptop", "--out", self.tmp / "e2")
        self.assertEqual(json.loads((self.tmp / "e2").read_text())["canary"], json.loads((self.tmp / "e").read_text())["canary"])
        time.sleep(1)
        self.assertIn("the server refused this agent", self.agent("backup", ok=False))

    def test_no_space_and_nothing_to_back_up(self):
        self.setup_agent()
        big = self.docs / "besar.img"
        with open(big, "wb") as f:
            f.truncate(1 << 43)  # file jarang: tampak 8 TB, tidak memakai disk
        self.assertIn("not enough free space", self.agent("backup", ok=False))
        self.assertIn("FAILED", self.agent("status", ok=False))


@unittest.skipUnless(GO.exists(), "hasil go/build.sh tidak ada")
class WindowsAgentTest(LinuxAgentTest):
    side = "windows"

    def agent(self, *args, ok=True):
        return self.run_([GO], args, ok)


if __name__ == "__main__":
    unittest.main()
