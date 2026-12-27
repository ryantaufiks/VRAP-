"""Laporan bukti pemulihan (HTML) untuk pemilik data, bukan teknisi. Semua nilai di-escape karena berasal dari data klien.

Satu file tanpa skrip dan tanpa sumber luar, supaya bisa dikirim lewat email dan dicetak atau disimpan sebagai PDF dari browser."""
import time
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo

from .i18n import _, lang, message

DAY, ROWS = 86400, 20
MONTHS = {"en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), "id": "Jan Feb Mar Apr Mei Jun Jul Agu Sep Okt Nov Des".split()}
ZONES = {"Asia/Singapore": "SGT", "Asia/Kuala_Lumpur": "MYT"}  # sistem hanya mengenal keduanya sebagai "+08"
MARK = {"LULUS": "✓", "CURIGA": "!", "GAGAL": "✕"}
COUNT, SAME = "jumlah baris ", "file sama dengan catatan"
CSS = """:root{color-scheme:light}*{box-sizing:border-box}
body{margin:0 auto;max-width:820px;padding:2.5rem 1.5rem;background:#fff;color:#16181d;font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
.top{display:flex;flex-wrap:wrap;gap:.3rem 2rem;justify-content:space-between;align-items:baseline;padding-bottom:.9rem;border-bottom:2px solid #16181d}
.top b{font-size:1.15rem}.mut{color:#5b616e}.small{font-size:.87rem}p{margin:.35rem 0}
.sum{margin:1.6rem 0;padding:1.3rem 1.4rem;border-radius:10px;background:#f1f3f6}.sum.LULUS{background:#e8f6ea}.sum.CURIGA{background:#fdf0e6}.sum.GAGAL{background:#fcebeb}
h1{margin:.6rem 0 .3rem;font-size:1.6rem;line-height:1.25;letter-spacing:-.01em;text-wrap:balance}
h2{margin:2rem 0 .5rem;font-size:1.05rem;break-after:avoid}
.v{display:inline-block;padding:.05rem .55rem;border:1.5px solid;border-radius:6px;font-weight:650;font-size:.82rem;white-space:nowrap}
.v.LULUS,.ok{color:#17693b}.v.CURIGA{color:#8a4300}.v.GAGAL{color:#ad1f1f}.v,.sum{-webkit-print-color-adjust:exact;print-color-adjust:exact}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:1rem 1.6rem;margin:0}.facts dt{color:#5b616e;font-size:.87rem}
.facts dd{margin:0}.facts dd b{display:block;font-size:1.35rem;line-height:1.3}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{padding:.5rem .8rem .5rem 0;text-align:left;vertical-align:top;border-bottom:1px solid #dfe2e8}
th{font-weight:500;color:#5b616e;font-size:.87rem}td{overflow-wrap:anywhere}td:first-child{overflow-wrap:normal}tr{break-inside:avoid}thead{display:table-header-group}
ul{margin:0;padding-left:1.1rem}footer{margin-top:2.2rem;padding-top:.9rem;border-top:1px solid #dfe2e8;break-inside:avoid}
.nb{white-space:nowrap}
@media screen and (max-width:560px){h1 .nb{white-space:normal}.hist thead{display:none}.hist tr{display:block;padding:.7rem 0;border-bottom:1px solid #dfe2e8}.hist td{display:block;padding:.1rem 0;border:0}}
@page{size:A4;margin:16mm 15mm}@media print{body{max-width:none;padding:0;font-size:10.5pt}}""".replace("\n", "")


def ts(v):
    return datetime.fromtimestamp(v, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if v else "-"


def when(v, zone="UTC"):
    d = datetime.fromtimestamp(v, ZoneInfo(zone) if zone != "UTC" else timezone.utc)
    name = ZONES.get(zone) or d.strftime("%Z")
    if name[:1] in "+-":
        name = "UTC" + name
    return f"{d.day} {MONTHS[lang.get()][d.month - 1]} {d.year}, {d:%H:%M} {name}"


def figure(v):
    s = f"{v:,}" if isinstance(v, int) else f"{v:,.1f}"
    return s if lang.get() == "en" else s.translate({44: ".", 46: ","})


def span(seconds):
    return _("{n} detik", n=figure(round(float(seconds), 1) if seconds < 10 else round(seconds))) if seconds < 120 else _("{n} menit", n=figure(round(seconds / 60)))


def table(head, rows, kind=""):
    return (f"<table class='{kind}'><thead><tr>" + "".join(f"<th scope=col>{h}</th>" for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")


def render(reports, brand=None, client=None, now=None):
    """reports: hasil uji satu klien. brand: {name, contact, timezone, clients} dari `vrap-server branding`; client: nama di server."""
    brand, now, e = brand or {}, now or time.time(), lambda v: escape(str(v))
    reports = sorted(reports, key=lambda r: r["backup_time"], reverse=True)
    last, clean = reports[0], next((r for r in reports if r["verdict"] == "LULUS"), None)
    at = lambda v: e(when(v, brand.get("timezone", "UTC")))
    client = client or last["client"]
    title = e(brand.get("clients", {}).get(client) or client)
    maker = e(brand.get("name") or "VRAP")
    verdict = lambda r: f"<span class='v {e(r['verdict'])}'>{MARK[r['verdict']]} {e(_(r['verdict']))}</span>"
    found = lambda r: "<ul>" + "".join(f"<li>{e(message(x))}</li>" for x in r["problems"] + r["signals"]) + "</ul>"

    lead = {"LULUS": _("Backup terbaru yang diuji berhasil dipulihkan penuh, dan tidak ada tanda ransomware yang ditemukan."),
            "CURIGA": _("Ada tanda ransomware di backup terbaru yang diuji. Jangan pakai backup itu."),
            "GAGAL": _("Backup terbaru yang diuji tidak bisa dipulihkan dengan benar.")}[last["verdict"]]
    if last.get("accepted"):
        lead = _("Backup terbaru yang diuji berhasil dipulihkan penuh.")
    if clean and clean is not last:
        lead += " " + _("Titik pulih di bawah ini lebih lama, dan sudah lulus uji.")
    parts = [f"<!DOCTYPE html><html lang={lang.get()}><meta charset=utf-8><meta name=viewport content='width=device-width'>"
             f"<title>{_('Bukti pemulihan')}: {title}</title><style>{CSS}</style>",
             f"<header class=top><b>{maker}</b><span class=mut>{_('Laporan bukti pemulihan backup')}</span></header><main>",
             f"<div class='sum {e(last['verdict'])}'><span class=small>{_('Backup terbaru yang diuji:')}</span> {verdict(last)}<h1>"
             + (_("Data {client} bisa dipulihkan ke {time}", client=title, time=f"<span class=nb>{at(clean['backup_time'])}</span>") if clean
                else _("Belum ada backup {client} yang terbukti bisa dipulihkan", client=title)) + f"</h1><p>{lead}</p>"]
    if last.get("accepted"):
        parts.append(f"<p><b>{_('Perubahan besar di backup ini diperiksa dan disetujui {who} pada {time}: {why}', who=e(last['accepted']['who']), time=at(last['accepted']['t']), why=e(last['accepted']['reason']))}</b></p>")
    if last["problems"] or last["signals"]:
        parts.append(f"<p><b>{_('Yang ditemukan di backup {time}:', time=at(last['backup_time']))}</b></p>{found(last)}")
    old = int((now - last["backup_time"]) // DAY)
    if old >= 2:
        parts.append(f"<p><b>{_('Perhatian: backup terbaru yang diuji sudah berumur {n} hari.', n=old)}</b></p>")
    recent = [r for r in reports if r["tested_at"] > now - 30 * DAY]
    parts.append("</div><dl class=facts>")
    if clean:
        parts.append(f"<div><dt>{_('Waktu pulih saat diuji')}</dt><dd><b>{span(clean['rto_seconds'])}</b><span class='mut small'>{_('target {n}', n=span(clean['rto_target']))}</span></dd></div>")
    if recent:
        parts.append(f"<div><dt>{_('Uji pulih 30 hari terakhir')}</dt><dd><b>{_('{n} dari {total} lulus', n=sum(r['verdict'] == 'LULUS' for r in recent), total=len(recent))}</b>"
                     f"<span class='mut small'>{_('setiap backup diuji otomatis')}</span></dd></div>")
    parts.append("</dl>")

    if clean:
        inside = [c for c in clean["checks"] if c["name"] != SAME]
        rows = [c for c in clean["checks"] if str(c["name"]).startswith(COUNT)]
        total = sum(int(c["got"]) for c in rows if str(c["got"]).isdecimal())
        proof = [(_("File"), _("{n} file dipulihkan, semuanya sama persis dengan catatan saat backup dibuat", n=figure(clean["files"])) if clean.get("files") is not None
                  else _("Semua file sama persis dengan catatan saat backup dibuat"))]
        if clean.get("skipped"):
            proof[0] = (proof[0][0], proof[0][1] + ". " + _("{n} file tidak bisa dibaca di mesin klien, jadi tidak ikut di-backup", n=figure(len(clean["skipped"]))))
        if inside:
            proof.append((_("Database"), _("Dipulihkan dan dinyalakan di ruang uji terisolasi; {n} baris di {tables} tabel wajib cocok", n=figure(total), tables=len(rows)) if rows
                          else _("Dipulihkan dan dinyalakan di ruang uji terisolasi")))
        proof += [(_("Tanda ransomware"), _("Ada perubahan besar, sudah diperiksa dan disetujui {who}", who=e(clean["accepted"]["who"])) if clean.get("accepted") else
                   _("Tidak ada yang ditemukan: file umpan utuh, tidak ada enkripsi atau perubahan massal")),
                  (_("Waktu pulih"), _("{n}, di bawah target {target}", n=span(clean["rto_seconds"]), target=span(clean["rto_target"])))]
        parts.append(f"<h2>{_('Yang sudah dibuktikan')}</h2><p class='mut small'><b>{_('Titik pulih yang disarankan:')}</b> {e(clean['id'])}, "
                     + _("backup {backup}, diuji {tested}", backup=at(clean["backup_time"]), tested=at(clean["tested_at"])) + "</p>")
        parts.append(table((_("Bagian"), _("Bukti"), _("Hasil")), [(a, b, "<b class=ok>✓</b>") for a, b in proof]))
        if inside:
            show = lambda v: figure(int(v)) if str(v).isdecimal() else e(message(v))
            parts.append(f"<h2>{_('Isi database setelah dipulihkan')}</h2>" + table(
                (_("Tabel atau pemeriksaan"), _("Seharusnya"), _("Setelah dipulihkan")),
                [(e(str(c["name"]).removeprefix(COUNT)), show(c["expect"]), show(c["got"])) for c in inside]))

    # Yang bermasalah selalu ditampilkan; yang lulus cukup yang terbaru, supaya backup per jam tidak menjadi puluhan halaman.
    listed = [r for i, r in enumerate(reports) if i < ROWS or r["verdict"] != "LULUS"][:3 * ROWS]
    parts.append(f"<h2>{_('Riwayat uji pulih')}</h2>" + table(
        (_("Backup"), _("Hasil"), _("Waktu pulih"), _("Catatan")),
        [(f"<span class=nb>{at(r['backup_time'])}</span><br><span class='mut small'>ID {e(r['id'])}</span>", verdict(r), span(r["rto_seconds"]),
          _("Tidak ada temuan") if not r["problems"] + r["signals"] else _("Lihat temuan di bagian atas") if r is last else found(r)) for r in listed], "hist"))
    if len(reports) > len(listed):
        parts.append(f"<p class='mut small'>{_('{n} uji lain yang lebih lama tidak ditampilkan.', n=len(reports) - len(listed))}</p>")
    contact = f" {_('Kontak: {contact}.', contact=e(brand['contact']))}" if brand.get("contact") else ""
    parts.append(f"</main><footer class='mut small'><p>{_('Disusun oleh {maker} pada {time}.', maker=maker, time=at(now))}{contact}</p><p>"
                 + _("Waktu pulih diukur di server backup. Memulihkan ke mesin Anda bisa lebih lama, tergantung jaringan dan mesinnya.") + "</p><p>"
                 + _("LULUS berarti data pulih dan tidak ada sinyal yang dikenal, bukan jaminan bebas malware.") + "</p><p>"
                 + _("Dibuat dengan VRAP, Verified Recovery Automation Platform.") + "</p></footer></html>")
    return "".join(parts)
