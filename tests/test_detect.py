"""Deteksi ransomware dan jadwal agent. Tidak butuh PostgreSQL, jadi ringan."""
import re, gzip, os, random, shutil, subprocess, tempfile, unittest, zipfile
from pathlib import Path

from vrap.agent import sha256
from vrap.agent_cli import schedule
from vrap.lab import changes, inventory, ransomware_signals

TEXT = "Laporan penjualan toko, baris {}\n"


class DetectTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="rp-"))
        self.addCleanup(shutil.rmtree, self.root)
        self.files = self.root / "files"
        self.files.mkdir()
        self.rng = random.Random(7)
        for i in range(10):
            (self.files / f"catatan{i}.txt").write_text("".join(TEXT.format(i * n) for n in range(6000)))
            with zipfile.ZipFile(self.files / f"faktur{i}.docx", "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("word/document.xml", self.rng.randbytes(9000).hex())
        (self.files / "000_umpan.csv").write_text("nama,gaji\n")
        self.canary = {"files/000_umpan.csv": sha256(self.files / "000_umpan.csv")}
        self.base = inventory(self.root)
        self.assertEqual(self.signals(), [])

    def signals(self):
        return ransomware_signals(inventory(self.root), self.base, self.canary)

    def scramble(self, p, start=0):
        body = p.read_bytes()
        p.write_bytes(body[:start] + self.rng.randbytes(len(body) - start))

    def pick(self, pattern, n):
        return sorted(self.files.glob(pattern))[:n]

    def test_office_files_encrypted_in_place(self):
        self.scramble(self.pick("*.docx", 1)[0])
        self.assertEqual(self.signals(), ["1 file tampak terenkripsi, contoh: files/faktur0.docx"])

    def test_only_later_part_encrypted(self):
        for p in self.pick("*.txt", 5):
            self.scramble(p, 1 << 16)
        self.assertEqual(self.signals(), ["5 file mendadak berisi data acak, contoh: files/catatan0.txt"])

    def test_encrypted_under_harmless_extension(self):
        for p in self.pick("*.txt", 5):
            self.scramble(p)
            p.rename(p.with_suffix(".zip"))
        self.assertEqual(self.signals(), ["5 file tampak terenkripsi, contoh: files/catatan0.zip",
                                          "5 file berganti ekstensi, contoh: files/catatan0.txt"])

    def test_moved_into_real_password_archives(self):
        for p in self.pick("*.txt", 5):
            with zipfile.ZipFile(f"{p}.zip", "w") as z:
                z.writestr("x", self.rng.randbytes(5000))
            p.unlink()
        self.assertEqual(self.signals(), ["5 file berganti ekstensi, contoh: files/catatan0.txt"])

    def test_normal_work_raises_no_alarm(self):
        for p in self.pick("*.txt", 4):  # diedit
            p.write_text(p.read_text() + "tambahan\n")
        for p in self.pick("*.docx", 4):  # disimpan ulang dengan isi baru
            with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("word/document.xml", self.rng.randbytes(9000).hex())
        noise = self.rng.randbytes(20000)
        (self.files / "foto.jpg").write_bytes(b"\x89PNG\r\n\x1a\n" + noise)  # PNG yang dinamai JPG
        (self.files / "video.mp4").write_bytes(b"\0\0\0\x20ftypisom" + noise)
        (self.files / "bersandi.xlsx").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + noise)
        (self.files / "pindaian.pdf").write_bytes(b"\n\n%PDF-1.7\n" + noise)
        for p in self.pick("*.txt", 2):  # arsip log
            Path(f"{p}.gz").write_bytes(gzip.compress(p.read_bytes()))
            p.unlink()
        self.assertEqual(self.signals(), [])

    def test_count_of_changed_files(self):
        x = lambda **k: {n: {"sha256": v} for n, v in k.items()}
        self.assertEqual(changes(x(a=1, b=2, c=3), x(a=1, b=9, d=4)), 3)  # berubah, baru, hilang
        self.assertEqual(changes(x(a=1), x(a=1)), 0)
        self.assertIsNone(changes(x(a=1), None))

    def test_baseline_from_older_version(self):
        for i in self.base.values():
            del i["peak"], i["known"]
        self.assertEqual(self.signals(), [])
        self.scramble(self.pick("*.docx", 1)[0])
        self.assertEqual(len(self.signals()), 1)


class ScheduleTest(unittest.TestCase):
    def test_timer_dropin(self):
        with tempfile.TemporaryDirectory() as t:
            for every, want in ((1, "*-*-* 00/1:00:00"), (6, "*-*-* 00/6:00:00"), (24, "*-*-* 01:00:00")):
                schedule(every, Path(t))
                f = Path(t) / "vrap-agent.timer.d/schedule.conf"
                self.assertIn(f"OnCalendar=\nOnCalendar={want}\n", f.read_text())
                self.assertEqual(f.stat().st_mode & 0o777, 0o644)
                if shutil.which("systemd-analyze"):
                    subprocess.run(["systemd-analyze", "calendar", want], check=True, capture_output=True)


class LabProfileTest(unittest.TestCase):
    def test_manual_commands_enter_the_installed_profile(self):
        """Nama profil di paket, di layanan, dan di perintah manual harus sama; bila tidak, sandbox diblokir di Ubuntu 24.04+."""
        from unittest import mock
        from vrap import server_cli as S
        pack = Path(__file__).resolve().parent.parent / "packaging/server"
        name = re.search(r"^profile (\S+) ", (pack / "apparmor").read_text(), re.M)[1]
        self.assertIn(f"AppArmorProfile=-{name}\n", (pack / "vrap-verify.service").read_text())
        self.assertIn(f"/etc/apparmor.d/{name}\n", (pack / "postinst").read_text())
        files = {"/proc/self/attr/current": "unconfined\n", "/sys/kernel/security/apparmor/profiles": f"lain (enforce)\n{name} (unconfined)\n"}
        with mock.patch.object(S.os, "geteuid", lambda: 0), mock.patch.object(S.shutil, "which", lambda x: x), \
             mock.patch.object(S.Path, "read_text", lambda p: files[str(p)]), mock.patch.object(S.os, "execvp") as run:
            S.enter_lab_profile()
        self.assertEqual(run.call_args[0][1][:4], ["aa-exec", "-p", name, "--"])


if __name__ == "__main__":
    unittest.main()
