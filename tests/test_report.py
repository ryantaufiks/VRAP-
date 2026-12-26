"""Laporan bukti untuk klien: kesimpulan, zona waktu, identitas, dan riwayat. Tanpa PostgreSQL."""
import re, tempfile, unittest
from pathlib import Path
from unittest import mock

from vrap import server_cli as S
from vrap.i18n import lang
from vrap.report import render, when

T = 1_798_254_869  # 2026-12-26 03:14:29 UTC


def test_result(i, verdict="LULUS", t=T, **kw):
    return {"id": f"id{i}", "client": "shop", "backup_time": t, "tested_at": t + 6, "verdict": verdict, "rto_seconds": 5.17, "rto_target": 600, "files": 31,
            "checks": [{"name": "jumlah baris customers", "expect": "500", "got": "500", "ok": True}, {"name": "jumlah baris orders", "expect": "3000", "got": "3000", "ok": True}],
            "problems": [], "signals": ["31 file tampak terenkripsi, contoh: files/a"] if verdict == "CURIGA" else []} | kw


test_result.__test__ = False
BRAND = {"name": "Example IT & Co", "contact": "help@example.com", "timezone": "Asia/Singapore", "clients": {"shop": "Shop Demo Pte Ltd"}}


class ReportTest(unittest.TestCase):
    def test_attack_points_to_the_clean_backup(self):
        html = render([test_result(0), test_result(1, "CURIGA", T + 770)], BRAND, "shop", T + 900)
        self.assertIn("<h1>Shop Demo Pte Ltd data can be restored to <span class=nb>26 Dec 2026, 11:14 SGT</span></h1>", html)
        self.assertIn("Do not use that backup", html)
        self.assertIn("Found in the backup of 26 Dec 2026, 11:27 SGT", html)
        self.assertIn("Recommended recovery point:</b> id0,", html)
        self.assertIn("Example IT &amp; Co", html)
        self.assertIn("1 of 2 passed", html)
        self.assertIn("31 files restored", html)
        self.assertIn("3,500 rows match across 2 required tables", html)
        self.assertNotIn("days old", html)

    def test_no_clean_backup_never_claims_recovery(self):
        for v in ("CURIGA", "GAGAL"):
            html = render([test_result(0, v)], BRAND, "shop", T)
            self.assertIn("No Shop Demo Pte Ltd backup has been proven recoverable yet", html)
            for claim in ("can be restored to", "What was proven", "Recovery time when tested", "decoy file intact"):
                self.assertNotIn(claim, html)

    def test_old_report_is_not_presented_as_current(self):
        self.assertIn("5 days old", render([test_result(0)], None, None, T + 5 * 86400 + 60))

    def test_long_history_keeps_every_problem(self):
        rs = [test_result(i, "CURIGA" if i == 3 else "LULUS", T + i * 3600) for i in range(100)]
        html = render(rs, None, None, T + 100 * 3600)
        self.assertIn("ID id3<", html)
        self.assertIn("31 files look encrypted", html)
        self.assertIn("Older tests not listed: 79.", html)
        self.assertIn("99 of 100 passed", html)

    def test_reports_from_older_versions(self):
        r = test_result(0)
        del r["files"]
        self.assertIn("All files identical", render([r], None, None, T))
        self.assertNotIn("Database contents", render([r | {"checks": []}], None, None, T))

    def test_self_contained_and_escaped(self):
        evil = "<script>alert(1)</script>"
        html = render([test_result(0, "CURIGA", client=evil, signals=[evil], id=evil)], {"name": evil, "contact": evil, "clients": {evil: evil}}, evil, T)
        self.assertNotIn("<script", html)
        self.assertIsNone(re.search(r"(src|href)=|url\(|https?://| style=", html))

    def test_time_zones(self):
        self.assertEqual([when(T, z) for z in ("Asia/Singapore", "Asia/Jakarta", "UTC", "Asia/Dubai")],
                         ["26 Dec 2026, 11:14 SGT", "26 Dec 2026, 10:14 WIB", "26 Dec 2026, 03:14 UTC", "26 Dec 2026, 07:14 UTC+04"])
        token = lang.set("id")
        self.addCleanup(lang.reset, token)
        self.assertEqual(when(T, "Asia/Jakarta"), "26 Des 2026, 10:14 WIB")

    def test_branding_command(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(S, "STATE", Path(d)), mock.patch.object(S, "config"), \
             mock.patch.object(S, "clients", lambda: ["shop"]), mock.patch("builtins.print") as out:
            def run(*args):
                with mock.patch.object(S.sys, "argv", ["vrap-server", "branding", *args]), mock.patch.object(S, "enter_lab_profile"):
                    S.main()
            run("--name", "MSP", "--timezone", "Asia/Singapore")
            run("--client", "shop", "--client-name", "Shop Pte Ltd")
            self.assertEqual(S.load("branding.json"), {"name": "MSP", "timezone": "Asia/Singapore", "clients": {"shop": "Shop Pte Ltd"}})
            for bad in (("--timezone", "Asia/Salah"), ("--timezone", "../../etc/passwd"), ("--client", "shop"), ("--client", "x", "--client-name", "y"), ("--name", "a\nb")):
                with self.assertRaises(SystemExit):
                    run(*bad)


if __name__ == "__main__":
    unittest.main()
