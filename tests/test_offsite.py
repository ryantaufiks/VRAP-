"""Salinan kedua: penyerang menguasai root server DAN kredensial S3, lalu server dibangun ulang."""
import json, os, shutil, socket, subprocess, sys, tempfile, time, unittest, unittest.mock
from pathlib import Path

from rap.agent import collect
from rap.repo import restic
from rap.s3 import S3Error
from rap import offsite, stores
from tests.fake_s3 import FakeS3
from tests.test_lab import LabTest as Base

ROOT = Path(__file__).resolve().parent.parent


class OffsiteTest(unittest.TestCase):
    setUpClass = classmethod(Base.setUpClass.__func__)
    tearDownClass = classmethod(Base.tearDownClass.__func__)

    def setUp(self):
        Base.setUp(self)
        self.creds = self.work / "s3.txt"
        self.creds.write_text("access_key=AKIDEMO\nsecret_key=rahasia/uji+1\n")
        self.state = self.work / "state"
        self.state.mkdir()

    def cli(self, *args, ok=True):
        r = subprocess.run([sys.executable, "-c", "from rap.server_cli import main; main()", *map(str, args)], cwd=ROOT,
                           env=os.environ | {"RAP_STATE": str(self.state)}, capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, ok, f"{args}: {r.stdout}{r.stderr}")
        self.assertNotIn("Traceback", r.stderr)
        return r.stdout + r.stderr

    def store(self, **kw):
        s = FakeS3("AKIDEMO", "rahasia/uji+1", **kw)
        self.addCleanup(s.stop)
        return s

    def setup_offsite(self, s, ok=True):
        return self.cli("offsite-setup", "--endpoint", s.url, "--region", "ap-southeast-1", "--bucket", "rap",
                        "--credentials", self.creds, ok=ok)

    def backup(self, tag):
        """Snapshot yang sudah diterima server (jalur agent diuji di test_repo)."""
        stage = self.work / tag
        collect(self.cfg, stage)
        key = json.loads((self.state / "clients/toko.json").read_text())["key"]
        restic(self.state / "repos/toko", key, "backup", ".", cwd=stage)

    def test_total_compromise_then_rebuild(self):
        s = self.store()
        self.cli("init", "--host", "backup.contoh.test")
        self.cli("add-client", "toko", "--tables", "customers,orders", "--out", self.work / "e")
        canary = json.loads((self.work / "e").read_text())["canary"]
        (self.files / canary["name"]).write_text(canary["content"])
        self.backup("a")
        self.assertIn("TIDAK ADA", self.cli("status"))
        (self.state / "offsite").rmdir()  # seperti server yang di-upgrade dari 0.1
        self.setup_offsite(s)
        self.cli("offsite-sync")
        self.assertIn("recovery kit belum dibuat", self.cli("status"))
        self.cli("recovery-kit", "--out", self.work / "kit")
        self.assertEqual((self.work / "kit").stat().st_mode & 0o777, 0o600)
        self.assertNotIn("PERHATIAN", self.cli("status"))
        puts = s.puts
        self.assertIn("0 file baru", self.cli("offsite-sync"))
        self.assertEqual(s.puts, puts)
        (self.files / "baru.txt").write_text("transaksi baru\n" * 50)
        self.backup("b")
        self.cli("offsite-sync")
        self.assertLess(s.puts - puts, puts)
        crt = (self.state / "tls.crt").read_text()

        # Penyerang: hapus semua versi, pasang delete marker, timpa semua objek, lalu hapus isi server.
        s3 = stores.connect(json.loads((self.state / "offsite.json").read_text())["s3"]).s3
        listing = list(s3.versions("toko/"))
        self.assertGreater(len(listing), 8)
        for key, version, _ in listing:
            with self.assertRaises(S3Error):
                s3.delete(key, version)
            with self.assertRaises(S3Error):  # masa kunci tidak bisa dipendekkan
                s3.extend_lock(key, version, time.time() + 1)
            s3.delete(key)
            s3.request("PUT", key, body=b"sampah")
        old = next(o for o in s.objects if o[0].startswith("toko/data/"))
        s.objects.insert(0, [old[0], "v000000", b"sampah lebih tua", 0, old[4] - 100])
        shutil.rmtree(self.state)
        self.state.mkdir()

        time.sleep(1.1)
        self.assertIn("1 versi palsu atau rusak diabaikan", self.cli("offsite-restore", "--kit", self.work / "kit"))
        out = self.cli("verify")
        self.assertEqual(out.count(" LULUS "), 2, out)
        self.assertEqual((self.state / "tls.crt").read_text(), crt)  # agent lama tetap mengenali server baru
        for p in (self.state / "repos/toko/snapshots").iterdir():
            self.assertLess(p.stat().st_mtime, time.time() - 1)
        self.assertIn("sudah disiapkan", self.cli("offsite-restore", "--kit", self.work / "kit", ok=False))
        self.assertIn("kunci diperpanjang", self.cli("offsite-sync"))  # server baru melanjutkan salinan yang sama

    def prepare(self):
        self.cli("init", "--host", "backup.contoh.test")
        self.cli("add-client", "toko", "--tables", "customers,orders", "--out", self.work / "e")
        canary = json.loads((self.work / "e").read_text())["canary"]
        (self.files / canary["name"]).write_text(canary["content"])
        self.backup("a")

    def rebuild(self, *source):
        """Server utama hilang total, lalu dibangun ulang dari kit."""
        shutil.rmtree(self.state)
        self.state.mkdir()
        time.sleep(1.1)
        out = self.cli("offsite-restore", "--kit", self.work / "kit", *source)
        self.assertRegex(out, r"toko: [1-9]\d* file dipulihkan")
        self.assertTrue(json.loads(next((self.state / "offsite").glob("*/toko.json")).read_text())["files"])
        self.assertIn(" LULUS ", self.cli("verify"))
        self.assertNotIn("recovery kit", self.cli("status"))  # kit yang baru dipakai tidak disebut usang
        return out

    def on(self, state, *args, ok=True):
        main, self.state = self.state, state
        try:
            return self.cli(*args, ok=ok)
        finally:
            self.state = main

    def test_second_server(self):
        second = self.work / "kedua"
        second.mkdir()
        with socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            port = x.getsockname()[1]
        self.on(second, "init", "--host", "127.0.0.1", "--port", port)
        srv = subprocess.Popen([sys.executable, "-c", "from rap.server_cli import main; main()", "serve"], cwd=ROOT,
                               env=os.environ | {"RAP_STATE": str(second)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (srv.terminate(), srv.wait()))
        time.sleep(1)
        self.on(second, "accept-copies", "utama", "--out", self.work / "salinan")
        self.assertIn("sudah terdaftar", self.on(second, "accept-copies", "utama", "--out", self.work / "x", ok=False))
        self.on(second, "add-client", "lain", "--tables", "x", "--out", self.work / "lain")
        time.sleep(.5)
        self.prepare()
        self.assertIn("menolak penghapusan", self.cli("offsite-setup", "--server", self.work / "salinan"))
        self.cli("offsite-sync")
        self.assertIn("0 file baru", self.cli("offsite-sync"))
        self.assertRegex(self.cli("status"), r"BELUM DIUJI +OK ")
        self.cli("recovery-kit", "--out", self.work / "kit")
        snap, = (second / "repos/salinan_utama/toko/snapshots").iterdir()
        received = int(time.time()) - 7200
        os.utime(snap, (received, received))
        (self.work / "web").mkdir()
        with unittest.mock.patch.dict(os.environ, RAP_WEB_STATE=str(self.work / "web")):
            self.on(second, "publish")

        # Penyerang memegang server utama beserta sandi salinannya.
        conf = json.loads((self.state / "offsite.json").read_text())["server"]
        store, repo = stores.connect(conf), second / "repos/salinan_utama/toko"
        before = {str(p.relative_to(repo)): p.read_bytes() for p in repo.rglob("*") if p.is_file()}
        self.assertEqual(set(before), set(store.present("toko")))
        for rel in before:
            for method, body in (("DELETE", None), ("POST", b"sampah")):
                with self.assertRaisesRegex(ValueError, "menjawab 4"):
                    store.request(method, store.path(f"toko/{rel}"), body)
        with self.assertRaisesRegex(ValueError, "menjawab 4"):
            store.request("DELETE", "toko/")
        for method in ("DELETE", "POST"):  # catatan waktu terima juga tidak bisa dipalsukan
            with self.assertRaisesRegex(ValueError, "menjawab 403"):
                store.request(method, "waktu_toko/config", b"{}")
        with self.assertRaisesRegex(ValueError, "file berbeda"):
            store.put("toko/config", b"sampah")
        other = stores.connect(conf)
        other.user = "lain"
        with self.assertRaisesRegex(ValueError, "menjawab 401"):
            other.get("config")
        self.assertEqual({str(p.relative_to(repo)): p.read_bytes() for p in repo.rglob("*") if p.is_file()}, before)
        self.assertNotIn("PERHATIAN", self.rebuild())
        self.assertEqual((self.state / "repos/toko/snapshots" / snap.name).stat().st_mtime, received)
        (self.state / "offsite/server/toko.json").unlink()  # catatan hilang: dicocokkan lagi, bukan gagal
        self.cli("offsite-sync")
        self.assertIn("accept-copies", self.cli("offsite-setup", "--server", self.work / "e", ok=False))

    def test_local_and_cloud_together(self):
        disk = next((d for d in ("/dev/shm", "/tmp") if os.stat(d).st_dev != os.stat(self.work).st_dev), None)
        if not disk:
            self.skipTest("tidak ada disk kedua")
        t = tempfile.TemporaryDirectory(dir=disk)
        self.addCleanup(t.cleanup)
        disk = Path(t.name, "usb")
        disk.mkdir()
        self.prepare()
        self.assertIn("disk yang sama", self.cli("offsite-setup", "--folder", self.work, ok=False))
        self.assertIn("satu jenis", self.cli("offsite-setup", "--folder", disk, "--endpoint", "https://x", ok=False))
        self.assertIn("pilih satu", self.cli("offsite-setup", ok=False))
        self.setup_offsite(self.store())
        self.cli("offsite-sync")
        self.assertIn("TIDAK terkunci", self.cli("offsite-setup", "--folder", disk))
        out = self.cli("offsite-sync")  # cloud sudah lengkap, disk baru diisi penuh
        self.assertRegex(out, r"toko -> s3: 0 file baru")
        self.assertRegex(out, r"toko -> folder: [1-9]")
        self.assertRegex(self.cli("status"), r"BELUM DIUJI +OK ")  # satu salinan terkunci sudah melindungi
        self.cli("recovery-kit", "--out", self.work / "kit")
        snap, = (disk / "toko/snapshots").iterdir()
        snap.unlink()
        self.assertIn("1 file baru", self.cli("offsite-sync"))  # yang hilang dari disk disalin lagi
        self.assertTrue(snap.exists())
        disk.rename(disk.with_name("lepas"))  # disk terlepas: folder kosong di disk utama tidak boleh terisi
        disk.mkdir()
        out = self.cli("offsite-sync", ok=False)
        self.assertIn("tidak terpasang", out)
        self.assertIn("toko -> s3:", out)  # cloud tetap jalan walau disk terlepas
        self.assertEqual(list(disk.iterdir()), [])
        disk.rmdir()
        disk.with_name("lepas").rename(disk)
        junk = disk / "toko/data/00" / ("0" * 64)
        junk.parent.mkdir(exist_ok=True)
        junk.write_bytes(b"rusak")
        self.assertIn("Memulihkan dari: s3", self.rebuild())  # yang terkunci didahulukan
        self.assertIn("1 versi palsu atau rusak", self.rebuild("--from", "folder"))
        self.cli("offsite-remove", "s3")
        self.assertIn("TANPA KUNCI", self.cli("status"))
        self.assertIn("tidak ada salinan", self.cli("offsite-remove", "s3", ok=False))

    def test_upgrade_keeps_single_copy(self):
        """Pengaturan sebelum 0.10: satu tempat, catatan langsung di folder offsite."""
        s = self.store()
        self.prepare()
        self.setup_offsite(s)
        self.cli("offsite-sync")
        conf = json.loads((self.state / "offsite.json").read_text())["s3"]
        del conf["type"]
        (self.state / "offsite.json").write_text(json.dumps(conf))
        (self.state / "offsite/s3/toko.json").rename(self.state / "offsite/toko.json")
        self.assertIn("toko -> s3: 0 file baru", self.cli("offsite-sync"))

    def test_unsafe_storage_is_rejected(self):
        self.cli("init", "--host", "127.0.0.1")
        self.setup_offsite(self.store(lock=False), ok=False)
        self.assertIn("bisa dihapus", self.setup_offsite(self.store(enforce=False), ok=False))
        self.creds.write_text("access_key=AKIDEMO\nsecret_key=salah\n")
        self.assertIn("SignatureDoesNotMatch", self.setup_offsite(self.store(), ok=False))
        self.assertIn("https", self.cli("offsite-setup", "--endpoint", "http://s3.contoh.test", "--region", "x",
                                        "--bucket", "b", "--credentials", self.creds, ok=False))
        self.assertFalse((self.state / "offsite.json").exists())

    def test_locks_are_renewed_and_corruption_not_copied(self):
        s = self.store()
        repo, st = self.work / "r", self.work / "st.json"
        restic(repo, "k", "init")
        conf = {"endpoint": s.url, "region": "x", "bucket": "rap", "retain_days": 30,
                "access_key": "AKIDEMO", "secret_key": "rahasia/uji+1"}
        n, _ = offsite.sync(conf, "c", repo, st)
        state = json.loads(st.read_text())
        for f in state["files"].values():
            f[1] = time.time() + 5 * 86400
        st.write_text(json.dumps(state))
        for o in s.objects:
            o[3] = time.time() + 5 * 86400
        self.assertEqual(offsite.sync(conf, "c", repo, st), (0, n))
        self.assertTrue(all(o[3] > time.time() + 29 * 86400 for o in s.objects))
        (repo / "data/00").mkdir(parents=True, exist_ok=True)
        (repo / "data/00" / ("0" * 64)).write_bytes(b"isi tidak cocok dengan nama")
        with self.assertRaises(ValueError):
            offsite.sync(conf, "c", repo, st)

    def test_matches_official_aws_client(self):
        """botocore (klien resmi AWS) dan klien RAP harus saling membaca di server yang sama."""
        try:
            import botocore.session
            from botocore.config import Config
        except ImportError:
            self.skipTest("botocore tidak terpasang")
        s = self.store()
        c = botocore.session.Session().create_client(
            "s3", region_name="ap-southeast-1", endpoint_url=s.url, aws_access_key_id="AKIDEMO",
            aws_secret_access_key="rahasia/uji+1", config=Config(s3={"addressing_style": "path", "payload_signing_enabled": True}))
        self.addCleanup(c.close)
        ours = stores.connect({"endpoint": s.url, "region": "ap-southeast-1", "bucket": "rap",
                                "access_key": "AKIDEMO", "secret_key": "rahasia/uji+1"}).s3
        v = ours.put_locked("a b/ü+.txt", b"isi", time.time() + 99)
        self.assertEqual(c.get_object(Bucket="rap", Key="a b/ü+.txt", VersionId=v)["Body"].read(), b"isi")
        for i in range(4):
            c.put_object(Bucket="rap", Key=f"b/{i}", Body=b"x")
        theirs = [(o["Key"], o["VersionId"]) for p in c.get_paginator("list_object_versions").paginate(Bucket="rap") for o in p["Versions"]]
        self.assertEqual([x[:2] for x in ours.versions("")], theirs)
        self.assertEqual(len(theirs), 5)


if __name__ == "__main__":
    unittest.main()
