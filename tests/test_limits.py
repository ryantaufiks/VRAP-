"""Batas per klien, pembuangan backup lama, dan jam server yang salah."""
import json, os, random, shutil, socket, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

from vrap import server_cli
from vrap.repo import restic, server_snapshots
from vrap.retention import DAY, choose

ROOT = Path(__file__).resolve().parent.parent


class ChooseTest(unittest.TestCase):
    now = 1_800_000_000

    def snaps(self, ages):
        return [(f"s{a}", self.now - a * DAY) for a in sorted(ages, reverse=True)]

    def test_thins_out_with_age(self):
        s = self.snaps([h / 24 for h in range(0, 24 * 400, 6)])
        kept = {x[0] for x in s} - set(choose(s, dict.fromkeys((x[0] for x in s), "LULUS")))
        ages = sorted(float(k[1:]) for k in kept)
        self.assertEqual(sum(a <= 2 for a in ages), 9)
        self.assertIn(sum(2 < a <= 30 for a in ages), (28, 29))
        self.assertIn(sum(a > 30 for a in ages), (11, 12))
        self.assertLessEqual(max(ages), 365)

    def test_attack_freezes_everything(self):
        s = self.snaps([0, 5, 5.1, 5.2, 400])
        v = dict.fromkeys((x[0] for x in s), "LULUS")
        self.assertTrue(choose(s, v))
        for bad in ("CURIGA", "GAGAL", None):
            self.assertEqual(choose(s, v | {"s0": bad}), [])
        self.assertEqual(choose([], {}), [])

    def test_bad_backup_never_replaces_clean_one(self):
        # Pada hari yang sama, yang CURIGA lebih baru. Titik bersihnya harus tetap ada.
        noon = self.now - self.now % DAY + DAY / 2
        s = [("bersih", noon - 5 * DAY), ("curiga", noon - 5 * DAY + 60), ("kini", noon)]
        self.assertEqual(choose(s, {"bersih": "LULUS", "curiga": "CURIGA", "kini": "LULUS"}), [])
        self.assertEqual(choose([("lama", noon - 40 * DAY)] + s, {"lama": "GAGAL", "bersih": "LULUS", "curiga": "CURIGA", "kini": "LULUS"}), ["lama"])


class LimitsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.state, self.web, self.src = self.tmp / "state", self.tmp / "web", self.tmp / "src"
        for d in (self.state, self.web, self.src):
            d.mkdir()
        with socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            port = x.getsockname()[1]
        self.cli("init", "--host", "127.0.0.1", "--port", port)
        for n in ("toko", "lain"):
            self.cli("add-client", n, "--tables", "t", "--out", self.tmp / n)
        srv = subprocess.Popen([sys.executable, "-c", "from vrap.server_cli import main; main()", "serve"], cwd=ROOT, env=self.env(),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (srv.terminate(), srv.wait()))
        time.sleep(1)
        self.rng = random.Random(3)

    def env(self):
        return os.environ | {"VRAP_STATE": str(self.state), "VRAP_WEB_STATE": str(self.web)}

    def cli(self, *args, ok=True):
        r = subprocess.run([sys.executable, "-c", "from vrap.server_cli import main; main()", *map(str, args)], cwd=ROOT,
                           env=self.env(), capture_output=True, text=True)
        self.assertNotIn("Traceback", r.stderr, r.stderr)
        self.assertEqual(r.returncode == 0, ok, f"{args}: {r.stdout}{r.stderr}")
        return r.stdout + r.stderr

    def send(self, name, size=0, ok=True):
        """Kirim lewat jaringan seperti agent."""
        e = json.loads((self.tmp / name).read_text())
        (self.tmp / "crt").write_text(e["cacert"])
        if size:
            (self.src / "isi").write_bytes(self.rng.randbytes(size))
        r = restic(e["repo"], e["key"], "backup", ".", cwd=self.src, user=e["user"], password=e["password"], cacert=self.tmp / "crt", check=False, timeout=60)
        self.assertEqual(r.returncode == 0, ok, r.stderr)

    def data(self):
        return json.loads((self.state / "data.json").read_text())

    def test_people_and_audit(self):
        out = self.cli("user-add", "Bos@x.id", "--name", "Bos", "--role", "owner")
        self.assertRegex(out, r"Setup code: ([0-9a-f]{4}-){3}[0-9a-f]{4}\n")
        self.assertIn("exactly one owner", self.cli("user-add", "b@x.id", "--name", "B", "--role", "owner", ok=False))
        self.assertIn("unknown client", self.cli("user-add", "b@x.id", "--name", "B", "--role", "auditor", "--clients", "toko,gamma", ok=False))
        self.assertIn("--until", self.cli("user-add", "b@x.id", "--name", "B", "--role", "auditor", "--until", "besok", ok=False))
        self.cli("user-add", "b@x.id", "--name", "B", "--role", "auditor", "--clients", "toko, lain", "--until", "2099-01-31")
        self.assertRegex(self.cli("users"), r"b@x.id +auditor +no +lain, toko")
        self.cli("user-remove", "bos@x.id", ok=False)
        self.cli("user-remove", "bos@x.id", "--force")
        self.cli("user-reset", "tidak@ada.id", ok=False)
        self.cli("user-reset", "b@x.id")
        self.cli("limit", "toko", "--max-gb", 1)
        self.cli("limit", "toko")  # hanya melihat, tidak dicatat
        log = self.cli("audit")
        whats = [x.split("terminal:")[1].split()[1] for x in log.splitlines()]
        self.assertEqual(whats, ["client_add", "client_add", "user_add", "user_add", "user_remove", "user_reset", "limit"])
        self.assertIn("OK: 7 entries", self.cli("audit", "--verify"))
        f = self.state / "audit.jsonl"
        f.write_text(f.read_text().replace("user_reset", "user_add"))
        self.assertIn("line 6", self.cli("audit", "--verify", ok=False))
        self.assertEqual((self.state / "users.json").stat().st_mode & 0o777, 0o600)

    def test_greedy_client_is_stopped_alone(self):
        self.send("toko", 3_000_000)
        self.cli("recovery-kit", "--out", self.tmp / "kit")
        self.assertIn("limit 0.002 GB", self.cli("limit", "toko", "--max-gb", 0.002))
        for bad in ("-1", "nan", "inf", "x"):
            self.cli("limit", "toko", f"--max-gb={bad}", ok=False)
        self.cli("recovery-kit", "--out", self.tmp / "kit2")
        self.cli("publish")
        time.sleep(.5)
        self.send("toko", 1000, ok=False)
        self.send("lain", 1000)  # klien lain tidak terganggu
        full = {c["name"]: c["full"] for c in self.data()["clients"]}
        self.assertEqual(full, {"toko": True, "lain": False})
        from vrap import dashboard, notify
        self.assertIn("reached its", dashboard.overview(self.data(), time.time()))
        self.assertIn("toko:batas|penuh", notify.conditions(self.data()))
        self.assertTrue(self.data()["kit_ok"])  # penolakan sementara tidak membuat kit usang
        self.assertNotIn("#", json.loads((self.tmp / "kit2").read_text())["files"]["htpasswd"])
        self.assertIn("limit 5 GB", self.cli("limit", "toko", "--max-gb", 5))
        time.sleep(.5)
        self.send("toko", 1000)
        self.assertIn("from small to large", self.cli("limit", "toko", "--keep", "9,3,1", ok=False))

    def test_prune_frees_space_and_keeps_the_rest_restorable(self):
        repo, disk = self.state / "repos/toko", self.tmp / "usb"
        disk.mkdir()
        (self.state / "offsite.json").write_text(json.dumps({"folder": {"type": "folder", "path": str(disk), "id": "x"}}))
        (disk / ".vrap-copy").write_text("x")
        ages, rdir = (400, 5.02, 5.01, 1, 0), self.state / "reports/toko"
        for _ in ages:
            self.send("toko", 2_000_000)
        now = time.time() // DAY * DAY + DAY / 2
        rdir.mkdir(parents=True)
        for (sid, _), age in zip(server_snapshots(repo), ages):
            os.utime(repo / "snapshots" / sid, (now - age * DAY,) * 2)
            (rdir / f"{sid}.json").write_text(json.dumps({"snapshot": sid, "verdict": "LULUS", "backup_time": now - age * DAY}))
        ids = [s for s, _ in server_snapshots(repo)]
        self.cli("offsite-sync")
        self.assertEqual(len(list((disk / "toko/snapshots").iterdir())), 5)
        self.assertIn("2 of 5", self.cli("prune", "--dry-run"))
        self.assertEqual(len(server_snapshots(repo)), 5)

        (repo / "locks").mkdir(exist_ok=True)
        busy = repo / "locks" / ("a" * 64)  # agent sedang mengirim
        busy.write_text("x")
        self.assertIn("a backup is arriving", self.cli("prune"))
        self.assertEqual(len(server_snapshots(repo)), 5)
        busy.unlink()

        before = server_cli_size(repo)
        self.assertIn("MB freed", self.cli("prune"))
        self.assertLess(server_cli_size(repo), before - 3_500_000)
        self.assertEqual([s for s, _ in server_snapshots(repo)], ids[2:])
        self.assertAlmostEqual(server_snapshots(repo)[0][1], now - 5.01 * DAY, delta=1)  # waktu terima tidak berubah
        key = json.loads((self.state / "clients/toko.json").read_text())["key"]
        restic(repo, key, "check", "--read-data")
        (disk / "toko/data/zz").mkdir()
        stray = disk / "toko/data/zz" / ("b" * 64)  # tidak pernah dibuang oleh server: tidak boleh disentuh
        stray.write_text("x")
        self.cli("offsite-sync")
        self.assertEqual({p.name for p in (disk / "toko/snapshots").iterdir()}, set(ids[2:]))
        self.assertTrue(stray.exists())
        shutil.rmtree(disk / "toko/data/zz")
        restic(disk / "toko", key, "check", "--read-data", "--no-lock")
        time.sleep(.5)
        self.send("toko", 1000)  # diterima lagi setelah selesai
        self.assertIn("0 of 4", self.cli("prune"))  # yang terbaru belum diuji: tidak ada yang dibuang


def server_cli_size(repo):
    return sum(p.stat().st_size for p in repo.rglob("*") if p.is_file())


class ClockTest(unittest.TestCase):
    def test_waits_until_clock_is_past_last_backup(self):
        with tempfile.TemporaryDirectory() as t:
            snap = Path(t) / "repos/toko/snapshots/a"
            snap.parent.mkdir(parents=True)
            snap.write_text("x")
            real, slept = time.time(), []
            clock = iter([real - 5e8, real - 5e8, real + 5])  # seperti laptop yang menyala di tahun 2012
            with mock.patch.object(server_cli, "STATE", Path(t)), mock.patch.object(server_cli.time, "sleep", slept.append), \
                 mock.patch.object(server_cli.time, "time", lambda: next(clock)), mock.patch("builtins.print") as said:
                server_cli.wait_clock()
            self.assertEqual(len(slept), 2)
            said.assert_called_once()


if __name__ == "__main__":
    unittest.main()
