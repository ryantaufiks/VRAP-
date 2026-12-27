"""Dashboard web.

Berjalan sebagai pengguna vrap-web yang tidak bisa membaca kunci, backup, ringkasan, maupun daftar pengguna. Semua data dan
izin diminta ke `vrap-server manager` lewat soket, dan yang diterima hanya klien yang boleh dilihat orang yang sedang masuk.
"""
import hashlib, hmac, json, math, statistics, threading, time
from collections import deque
from html import escape
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

from . import manager, pages, panels
from .accounts import Refused
from .i18n import LANGS, _, lang, message
from .pages import WHO, page
from .report import render, ts

STALE = 300  # ringkasan diterbitkan tiap menit; lebih tua dari ini berarti penerbitnya mati
# status: (urutan, kelas, simbol, label, penjelasan)
# urutan kegawatan, tanda (bulat hitam, kotak merah, atau cincin), nama, penjelasan
STATES = {
    "GAGAL": (0, "bad", "Gagal pulih", "Backup terbaru tidak pulih dengan benar. Buka rincian untuk melihat pemeriksaan yang gagal."),
    "CURIGA": (1, "bad", "Curiga ransomware", "Ada tanda ransomware di backup terbaru. Periksa server klien, dan pulihkan hanya dari titik bersih."),
    "TERLAMBAT": (2, "bad", "Terlambat", "Backup berhenti datang. Periksa agent dan koneksi di server klien."),
    "BELUM ADA BACKUP": (3, "off", "Belum ada backup", "Agent belum pernah mengirim backup. Selesaikan pemasangan di server klien."),
    "BELUM DIUJI": (4, "off", "Menunggu uji", "Backup terbaru sudah diterima dan menunggu uji pulih berikutnya."),
    "LULUS": (5, "ok", "Lulus uji pulih", ""),
}
COPY = {"OK": ("ok", "Terlindungi"), "TANPA KUNCI": ("off", "Tidak terkunci"), "TERTINGGAL": ("bad", "Tertinggal"), "TIDAK ADA": ("off", "Tidak ada")}
PLACES = {"folder": "Lokal", "server": "Server kedua", "s3": "Cloud"}

CSS, JS = (Path(__file__).with_name(f"dashboard.{x}").read_text() for x in ("css", "js"))
FONT = Path(__file__).with_name("doto.woff2").read_bytes()  # angka dan nama saja; lisensi OFL ikut di paket
DAY = 86400
VERDICTS = ("LULUS", "CURIGA", "GAGAL")
e = lambda v: escape(str(v))


def number(v):
    return local(f"{v:.1f}" if v < 100 else f"{v:,.0f}")


def local(s):
    """1,234.5 menjadi 1.234,5 untuk bahasa Indonesia."""
    return s if lang.get() == "en" else s.translate({44: ".", 46: ","})


def ago(t, now):
    if not t:
        return _("belum pernah")
    m = max(0, int(now - t)) // 60
    return (_("baru saja") if m < 1 else _("{n} menit lalu", n=m) if m < 60 else _("{n} jam lalu", n=m // 60) if m < 2880
            else _("{n} hari lalu", n=m // 1440))


def mark(kind, label):
    return f"<span class='mark {kind}'><i></i>{label}</span>"


def copies(c):
    """Kondisi gabungan, lalu tiap tempat salinannya."""
    places = c.get("copies") or {}
    return mark(COPY[c["copy"]][0], _(COPY[c["copy"]][1])) + (f"<br><span class='mut small'>{', '.join(_(PLACES[k]) + (' (!)' if v == 'TERTINGGAL' else '') for k, v in places.items())}</span>" if places else "")


def state_mark(state):
    return mark(STATES[state][1], _(STATES[state][2]))


def note(kind, title, text, link=""):
    more = f"<a class=btn href='{link}'>{_('Buka')}</a>" if link else ""
    return f"<div class=note><div>{mark(kind, title)}<p>{text}</p></div>{more}</div>"


def size(b):
    return f"{number(b / 1e12)} TB" if b >= 1e12 else f"{number(b / 1e9)} GB" if b >= 1e9 else f"{number(b / 1e6)} MB"


def duration(v):
    return _("{n} detik", n=number(v)) if v < 120 else _("{n} menit", n=number(v / 60))


def fresh(name, html, cls="card pad"):
    """Bagian yang diganti di tempat oleh dashboard.js saat isinya berubah."""
    return f"<section class='{cls}' id={name} data-fresh>{html}</section>"


def stale_note(d, now):
    if now - d["generated"] <= STALE:
        return ""
    return "<div class='card pad inv'>" + note("bad", _("Data dashboard berhenti diperbarui {ago}.", ago=ago(d["generated"], now)),
                                               _("Status di bawah mungkin sudah tidak benar. Periksa layanan <code>vrap-publish</code> di server.")) + "</div>"


def actions(d, cl, now):
    """(mendesak, saran): yang mendesak tampil di kartu hitam, paling gawat dulu."""
    now_, later = [], []
    for c in cl:
        if c["state"] in ("GAGAL", "CURIGA", "TERLAMBAT", "BELUM ADA BACKUP"):
            _n, kind, label, why = STATES[c["state"]]
            clean = c["clean"]
            text = _(why) + (" " + _("Titik bersih terakhir: {id}, {ago}.", id=e(clean["id"]), ago=ago(clean["backup_time"], now)) if clean else "")
            (now_ if kind == "bad" else later).append(note(kind, f"{e(c['name'])}: {_(label)}", text, f"/client/{e(c['name'])}"))
    if "disk" not in d:  # bukan pemilik: hanya kondisi kliennya sendiri
        return now_, later
    if d.get("notify") == "GAGAL":
        now_.append(note("bad", _("Notifikasi gagal terkirim"), _("Peringatan tidak sampai ke Anda. Periksa layanan <code>vrap-notify</code>.")))
    free = d["disk"]["free"] / d["disk"]["total"]
    if free < .15:
        now_.append(note("bad", _("Ruang server tersisa {pct}", pct=f"{free:.0%}"), _("Tinggal {size}. Backup berhenti jika disk penuh.", size=size(d["disk"]["free"]))))
    for c in cl:
        if c.get("full"):
            now_.append(note("bad", _("{name} mencapai batas {n} GB", name=e(c["name"]), n=c["max_gb"]),
                             _("Backup baru ditolak. Periksa pertumbuhannya, lalu naikkan batasnya di pengaturan klien."), f"/client/{e(c['name'])}/settings"))
    late = [c["name"] for c in cl if c["copy"] == "TERTINGGAL"]
    if late:
        now_.append(note("bad", _("Salinan kedua tertinggal"), _("{names}. Periksa layanan <code>vrap-offsite</code>.", names=e(", ".join(late)))))
    if cl and not d["offsite"]:
        later.append(note("off", _("Salinan kedua belum disiapkan"), _("Siapa pun yang menguasai server ini bisa menghapus semua backup. "
                          "Siapkan dengan <code>vrap-server offsite-setup</code>.")))
    if any(c["copy"] == "TANPA KUNCI" for c in cl):
        later.append(note("off", _("Salinan kedua tidak terkunci"), _("Aman dari disk rusak, tetapi peretas yang menguasai server ini bisa menghapusnya.")))
    if cl and not d["kit_ok"]:
        later.append(note("off", _("Recovery kit belum dibuat atau sudah usang"), _("Buat ulang dengan <code>vrap-server recovery-kit</code> dan simpan di luar server.")))
    if cl and d.get("notify") == "TIDAK ADA":
        later.append(note("off", _("Notifikasi belum disiapkan"), _("Peringatan hanya terlihat di halaman ini. Siapkan di halaman Notifikasi."), "/notifications"))
    if not cl:
        later.append(note("off", _("Daftarkan klien pertama"), _("Klien mendapat kunci, akun, dan tempat simpan sendiri. Mesinnya lalu disambungkan dengan satu file."), "/clients/new"))
    return now_, later


def tile(label, value, sub):
    return f"<div class='card pad tile'><span class='mut small'>{label}</span><b class=num>{value}</b><span class='mut small'>{sub}</span></div>"


def matrix(cl, now):
    """Satu tanda per klien per hari (UTC), 30 hari terakhir. Label tiap baris menyebut semua hari yang bermasalah, jadi tidak perlu melihat gambarnya."""
    keys = [time.strftime("%Y-%m-%d", time.gmtime(now - DAY * i)) for i in range(29, -1, -1)]
    h = []
    for c in cl:
        g, bad, none = [], [], 0
        for i, day in enumerate(keys):
            n, x = c.get("days", {}).get(day), 20 * i
            if not n or not sum(n):
                none += 1
                shape, tip = f"<circle class=o cx={x + 10} cy=10 r=3.5 />", _("tidak ada uji")
            elif n[1] or n[2]:
                tip = ", ".join(_(STATES[v][2]).lower() for v, k in zip(VERDICTS[1:], n[1:]) if k)
                shape = f"<rect class=x x={x + 2} y=2 width=16 height=16 />"
                bad.append(f"{day} {tip}")
            else:
                shape, tip = f"<circle class=fill cx={x + 10} cy=10 r=6.5 />", _("semua uji lulus")
            g.append(f"<g><title>{e(c['name'])}, {day}: {tip}</title><rect class=hit x={x} width=20 height=20 />{shape}</g>")
        label = _("{n} hari lulus, {none} hari tanpa uji", n=30 - len(bad) - none, none=none) + "".join(f"; {b}" for b in bad)
        h.append(f"<div class=mx><a href='/client/{e(c['name'])}'>{e(c['name'])}</a><svg role=img aria-label='{e(c['name'])}: {e(label)}' viewBox='0 0 600 20'>{''.join(g)}</svg></div>")
    total = [sum(c.get("days", {}).get(k, (0, 0, 0))[i] for c in cl for k in keys) for i in range(3)]
    return (f"<h2>{_('30 hari terakhir')}</h2><p class='mut small'>{_('Satu tanda per klien per hari. {ok} dari {n} uji pulih lulus.', ok=local(f'{total[0]:,}'), n=local(f'{sum(total):,}'))}</p>"
            + "".join(h) + f"<div class=key>{mark('ok', _('Semua lulus'))}{mark('bad', _('Curiga atau gagal'))}{mark('off', _('Tidak ada uji'))}<span class=span>{keys[0]} - {keys[-1]}</span></div>")


def speed(cl):
    """Waktu pulih uji terakhir dibanding targetnya, yang paling dekat target di atas."""
    rs = sorted((c for c in cl if c["reports"]), key=lambda c: -c["reports"][-1]["rto_seconds"] / c["rto_target"])
    h = [f"<h2>{_('Waktu pulih')}</h2><p class='mut small'>{_('Uji terakhir dibanding target')}</p>"]
    for c in rs[:8]:
        v = c["reports"][-1]["rto_seconds"]
        part = v / c["rto_target"]
        h.append(f"<div class=gauge><div><span>{e(c['name'])}</span><span class=num>{_('{v} dari {target}', v=duration(v), target=duration(c['rto_target']))}</span></div>"
                 f"<svg viewBox='0 0 400 8' preserveAspectRatio=none aria-hidden=true><rect class=track width=400 height=8 /><rect class={'x' if part > 1 else 'fill'} width={min(400, max(4, 400 * part)):.0f} height=8 /></svg></div>")
    if len(rs) > 8:
        h.append(f"<p class='mut small'>{_('{n} klien lain lebih jauh dari targetnya.', n=len(rs) - 8)}</p>")
    return "".join(h) if rs else h[0] + f"<p class=mut>{_('belum ada uji')}</p>"


def line(points, label, show, zero=False):
    """Satu seri [(waktu, nilai)]; show(nilai) menjadi teks. Nilai tiap titik muncul saat disorot."""
    W, H, L, B, T = 420, 150, 8, 122, 28
    t0, t1 = points[0][0], points[-1][0]
    lo, hi = 0 if zero else min(v for _t, v in points), max(v for _t, v in points)
    x = lambda t: L + (W - 2 * L) * ((t - t0) / (t1 - t0) if t1 > t0 else .5)
    y = lambda v: B - (B - T) * ((v - lo) / (hi - lo) if hi > lo else .5)
    d = "L".join(f"{x(t):.1f} {y(v):.1f}" for t, v in points)
    s = [f"<svg class=trend viewBox='0 0 {W} {H}' role=group aria-label='{e(label)}'><line class=grid x1={L} x2={W - L} y1={B} y2={B} />"
         + (f"<path class=ar d='M{x(t0):.1f} {B}L{d}L{x(t1):.1f} {B}z'/>" if zero else "") + f"<path class=ln d='M{d}'/>"]
    edges = [L] + [(x(a[0]) + x(b[0])) / 2 for a, b in zip(points, points[1:])] + [W - L]
    for i, (t, v) in enumerate(points):
        s.append(f"<g class=b tabindex=0><rect class=hit x={edges[i]:.1f} y=0 width={edges[i + 1] - edges[i]:.1f} height={B} />"
                 f"<line class=rule x1={x(t):.1f} x2={x(t):.1f} y1={T} y2={B} /><circle class=dot cx={x(t):.1f} cy={y(v):.1f} r=4 />"
                 f"<text class=tip x={L} y=14>{ts(t)[:10]}: {e(show(v))}</text></g>")
    s.append(f"<text x={L} y={B + 18}>{ts(t0)[:10]}</text><text x={W - L} y={B + 18} text-anchor=end>{ts(t1)[:10]}</text></svg>")
    return "".join(s)


def storage(d):
    disk, hist = d["disk"], [h for h in d.get("history", []) if h[0] > d["generated"] - 30 * DAY]
    used = disk["total"] - disk["free"]
    h = f"<h2>{_('Penyimpanan server')}</h2><p class='mut small'>{_('{used} dari {total} terpakai', used=size(used), total=size(disk['total']))}</p>"
    daily = list({time.gmtime(t)[:3]: (t, v) for t, v in hist}.values())
    if len(daily) < 4:
        return h + f"<p>{_('Perkiraan kapan disk penuh muncul setelah data terkumpul 4 hari.')}</p>"
    slope = statistics.linear_regression(*zip(*daily)).slope * DAY
    left = disk["free"] / slope if slope > 0 else math.inf
    text = (f"<p class=big><b class=dot>{int(left)}</b> <span>{_('hari sampai penuh, bertambah {size} per hari', size=size(slope))}</span></p>" if left < 730
            else f"<p>{_('Pemakaian stabil, belum terlihat akan penuh dalam 2 tahun.')}</p>")
    return h + text + line(daily, _("Ruang terpakai 30 hari terakhir"), size, True)


def live_panel():
    """Digambar oleh dashboard.js dari /live.json; tersembunyi bila JavaScript mati."""
    h = [f"<section class='card pad' id=server hidden><div class=head><h2>{_('Aktivitas server sekarang')}</h2>"
         f"<span class='mut small'>{_('5 menit terakhir, diperbarui tiap 2 detik')}</span></div><div class='row live'>"]
    for key, name, unit, top in ((1, _("Data masuk"), "MB/s", ""), (2, _("Prosesor"), "%", 100), (3, _("Memori"), "%", 100)):
        h.append(f"<figure class=s4 data-key={key} data-unit='{unit}' data-max='{top}' data-from='{_('-5 menit')}' data-to='{_('sekarang')}'>"
                 f"<figcaption class='mut small'>{name} <span class=at></span></figcaption><div class='now num'>-</div>"
                 f"<svg viewBox='0 0 420 150' role=img aria-label='{name}'></svg></figure>")
    return "".join(h) + "</div></section>"


def overview(d, now, demo=False):
    cl = sorted(d["clients"], key=lambda c: (STATES[c["state"]][0], c["name"]))
    ok = sum(c["state"] == "LULUS" for c in cl)
    rest = [c for c in cl if c["state"] != "LULUS"]
    who = lambda x: e(", ".join(c["name"] for c in x)) if len(x) < 4 else _("{n} klien", n=len(x))
    old, none = [c for c in rest if c["clean"]], [c for c in rest if not c["clean"]]
    text = ((_("Titik bersih yang lebih lama masih bisa dipulihkan: {names}.", names=who(old)) + " ") if old else "") + (_("Belum punya titik bersih: {names}.", names=who(none)) if none else "")
    hero = (f"<div class='dot huge' aria-hidden=true>{ok}/{len(cl)}</div><div><h2 class=h1><span class=sr>{_('{n} dari {total}', n=ok, total=len(cl))} </span>"
            f"{_('klien terbukti bisa dipulihkan dari backup terbaru')}</h2>" + (f"<p class=mut>{text}</p>" if text else "") + "</div>" if cl else f"<h2 class=h1>{_('Belum ada klien terdaftar')}</h2>")
    now_, later = actions(d, cl, now)
    add = f"<a class='btn pri' href='/clients/new'>{_('Tambah klien')}</a>" if "disk" in d and not demo else ""
    h = [f"<div class=lead><div><h1>{_('Ringkasan')}</h1>", fresh("updated", _("Diperbarui {ago}", ago=ago(d["generated"], now)), "mut"), f"</div>{add}</div>",
         fresh("stale", stale_note(d, now), ""), fresh("waiting", panels.waiting(d.get("pending")), ""), fresh("hero", hero, "card hero"),
         fresh("todo", (f"<div class='card pad inv'><h2>{_('Perlu ditindak')}</h2>{''.join(now_)}</div>" if now_ else "")
               + (f"<div class='card pad'><h2>{_('Disarankan')}</h2>{''.join(later)}</div>" if later else "")
               + ("" if now_ or later else f"<div class='card pad'>{mark('ok', _('Tidak ada yang perlu ditindak sekarang.'))}</div>"), "")]
    if cl:
        h.append(fresh("days", matrix(cl, now)))
    h += ["<div class=row>", fresh("storage", storage(d), "card pad s6") if "disk" in d else "", fresh("speed", speed(cl), f"card pad {'s6' if 'disk' in d else 's12'}") if cl else "", "</div>"]
    if "disk" in d:
        h.append(live_panel())
    if cl:
        t = [f"<div class='head pad'><h2>{_('Klien')}</h2></div><div class=scroll role=region aria-label='{_('Klien')}' tabindex=0><table><thead><tr>" + _(
            "<th>Klien<th>Kondisi<th>Backup terakhir<th>Titik pulih bersih<th>Ukuran<th>Salinan kedua") + "</tr></thead><tbody>"]
        for c in cl:
            clean = c["clean"]
            t.append(f"<tr><th scope=row><a href='/client/{e(c['name'])}'>{e(c['name'])}</a><td>{state_mark(c['state'])}"
                     f"<td><span title='{ts(c['last_backup'])}'>{ago(c['last_backup'], now)}</span>"
                     f"<td>{ago(clean['backup_time'], now) if clean else _('tidak ada')}<td class=num>{size(c['size']) if c.get('size') else '-'}<td>{copies(c)}</tr>")
        h.append(fresh("clients", "".join(t) + "</tbody></table></div>", "card"))
    return page(_("Ringkasan"), "".join(h), demo)


def row_trends(rs):
    """Jumlah baris tiap tabel dari uji ke uji: data yang tiba-tiba menyusut terlihat walau ujinya lulus."""
    series = {}
    for r in rs:
        for c in r["checks"]:
            if str(c["name"]).startswith("jumlah baris ") and str(c["got"]).isdecimal():
                series.setdefault(c["name"], []).append((r["backup_time"], int(c["got"])))
    show = lambda v: local(f"{v:,}")
    h = []
    for name, pts in list(series.items())[:6]:
        if len(pts) < 2:
            continue
        a, b = pts[-2][1], pts[-1][1]
        h.append(f"<div class='card pad s4 tile'><span class='mut small wrap'>{e(name.removeprefix('jumlah baris '))}</span><b class=num>{show(b)}</b>"
                 f"<span class='mut small num'>{_('{n} sejak uji sebelumnya', n=('+' if b >= a else '-') + show(abs(b - a)))}</span>{line(pts, message(name), show)}</div>")
    return f"<div class=head><h2>{_('Jumlah baris tiap tabel')}</h2></div><div class=row>{''.join(h)}</div>" if h else ""


def chart(reports, target):
    return columns([(r["backup_time"], r["rto_seconds"], f"{_('{n} detik', n=number(r['rto_seconds']))}, {_(STATES[r['verdict']][2]).lower()}", r["verdict"] != "LULUS") for r in reports],
                   _("Waktu pulih tiap uji dalam detik"), target)


def columns(items, label, target=None):
    """Satu batang per uji: [(waktu backup, nilai, keterangan, bermasalah)]. Yang bermasalah merah, dan keterangannya menyebut hasilnya."""
    W, H, L, B, T = 640, 236, 72, 204, 62
    top = max([v for _t, v, _k, _b in items] + [.1])
    show = target and top >= target / 4  # garis target yang terlalu jauh akan membuat semua batang rata
    if show:
        top = max(top, target)
    unit = 10 ** (len(str(int(top))) - 1) if top >= 1 else .1
    step = next(s * unit for s in (.25, .5, 1, 2, 2.5, 5) if top / (s * unit) <= 4)
    n = int(top / step - 1e-9) + 1
    y = lambda v: B - (B - T) * v / (n * step)
    s = [f"<svg class=wide viewBox='0 0 {W} {H}' role=group aria-label='{label}'>"]
    for i in range(n + 1):
        v = i * step
        s.append(f"<line class=grid x1={L} x2={W} y1={y(v):.1f} y2={y(v):.1f} /><text x={L - 8} y={y(v) + 4:.1f} text-anchor=end>"
                 f"{local(format(v, ',.10g'))}</text>")
    slot = min(60, (W - L) / len(items))
    w = min(24, slot * .8)
    for i, (t, v, tip, bad) in enumerate(items):
        x, yy = L + i * slot + (slot - w) / 2, min(y(v), B - 2)
        q = min(4, w / 2, B - yy)
        s.append(f"<g class='b{' bad' if bad else ''}' tabindex=0><rect class=hit x={L + i * slot:.1f} y={T} width={slot:.1f} height={B - T} />"
                 f"<path d='M{x:.1f} {B}V{yy + q:.1f}q0 {-q:.1f} {q:.1f} {-q:.1f}h{w - 2 * q:.1f}q{q:.1f} 0 {q:.1f} {q:.1f}V{B}z'/>"
                 f"<text class=tip x={L} y=22>{e(ts(t))}: <tspan x={L} dy=1.15em>{e(tip)}</tspan></text></g>")
    if show:
        s.append(f"<line class=ref x1={L} x2={W} y1={y(target):.1f} y2={y(target):.1f} /><text x={W} y={y(target) - 6:.1f} text-anchor=end>{_('Target {n} detik', n=number(target))}</text>")
    s.append(f"<text x={L} y={B + 26}>{e(ts(items[0][0])[:10])}</text>")
    if len(items) > 5:
        s.append(f"<text x={L + len(items) * slot:.0f} y={B + 26} text-anchor=end>{e(ts(items[-1][0])[:10])}</text>")
    return "".join(s) + "</svg>"


def changed(rs):
    """File yang berubah di tiap backup. Lonjakan terlihat di sini walau belum cukup besar untuk dianggap curiga."""
    rs = [r for r in rs if r.get("changed") is not None][-14:]
    if len(rs) < 2:
        return ""
    last, usual = rs[-1], [r["changed"] for r in rs[:-1] if r["verdict"] == "LULUS"]
    show = lambda v: local(f"{v:,}")
    text = _("file berubah di backup {time}.", time=e(ts(last["backup_time"]))) + (
        " " + _("Biasanya {a} sampai {b}.", a=show(min(usual)), b=show(max(usual))) if usual else "")
    items = [(r["backup_time"], r["changed"], f"{_('{n} file berubah', n=show(r['changed']))}, {_(STATES[r['verdict']][2]).lower()}", r["verdict"] != "LULUS") for r in rs]
    return (f"<h2>{_('File berubah, {n} backup terakhir', n=len(rs))}</h2><p class='mut small'>{_('Baru, berubah, atau hilang sejak titik bersih sebelumnya')}</p>"
            f"<p class='big{' bad' if last['verdict'] != 'LULUS' else ''}'><b class=dot>{last['changed']}</b> <span>{text}</span></p>"
            f"{columns(items, _('File berubah tiap backup'))}")


def detail(d, c, now, demo=False, error=None, done=False):
    rs, clean, name = c["reports"], c["clean"], e(c["name"])
    why = _(STATES[c["state"]][3])
    if c["state"] == "TERLAMBAT" and rs and rs[-1]["verdict"] != "LULUS":
        why += _(" Hasil uji terakhirnya juga bermasalah: {label}.", label=_(STATES[rs[-1]["verdict"]][2]).lower())
    status = (state_mark(c["state"]) + "<h2 class='h1 num'>" + (
        _("Data bisa dipulihkan ke {time}", time=ts(clean["backup_time"])) + "</h2>" + (f"<p>{why}</p>" if why else "") + "<p class='mut small'>"
        + _("Titik bersih {id}, {ago}, pulih dalam {n} saat diuji.", ago=ago(clean["backup_time"], now), id=e(clean["id"]), n=duration(clean["rto_seconds"]))
        + f"</p><p class=small>{_('Pulihkan di server klien:')} <code>vrap-agent restore {e(clean['id'])}</code></p>" if clean
        else f"{_('Belum ada titik pulih bersih')}</h2><p>{why}</p><p class='mut small'>{_('Belum ada backup yang lulus uji.')}</p>"))
    v = rs[-1]["rto_seconds"] if rs else 0
    left = c["last_backup"] + c["max_age_hours"] * 3600 - now if c["last_backup"] else 0
    facts = (tile(_("Backup terakhir"), ago(c["last_backup"], now), _("backup berikutnya paling lambat {n} jam lagi", n=int(left // 3600)) if left > 0
                  else _("batas {n} jam", n=c["max_age_hours"]))
             + tile(_("Waktu pulih terakhir"), duration(v) if rs else "-", _("target {n}", n=duration(c["rto_target"])))
             + tile(_("Backup tersimpan"), local(f"{c['snapshots']:,}"), size(c["size"]) if c.get("size") else "")
             + f"<div class='card pad tile'><span class='mut small'>{_('Salinan kedua')}</span><div class=copy>{copies(c)}</div></div>")
    get = f"<a class=btn href='/client/{name}/report'>{_('Unduh laporan bukti')}</a>" if rs else ""
    if "pending" in d and not demo:  # hanya Pemilik dan teknisi
        get += f"<a class=btn href='/client/{name}/settings'>{_('Pengaturan')}</a>"
    h = [f"<p class=small><a href='/'>{_('Semua klien')}</a></p><div class=lead><div><h1>{name}</h1></div><div class=acts>{get}</div></div>", fresh("stale", stale_note(d, now), ""),
         fresh("waiting", panels.waiting([p for p in d.get("pending", []) if p["client"] == c["name"]]), ""),
         fresh("hero", status, "card pad" + (" inv" if STATES[c["state"]][1] == "bad" else "")), fresh("tiles", facts, "tiles")]
    last = rs[-1] if rs else {}
    if last.get("skipped"):
        h.append(fresh("skipped", f"{mark('off', _('{n} file tidak ikut di-backup terbaru', n=local(format(last['skipped'], ','))))}<p>{_('Agent tidak bisa membacanya. Biasanya karena sedang dikunci program lain, atau hanya tersimpan di cloud seperti OneDrive.')}</p>"
                       "<ul>" + "".join(f"<li><code>{e(x)}</code></li>" for x in last.get("missed", [])) + "</ul>"))
    if last.get("accepted"):
        h.append(fresh("accepted", f"<p>{_('Perubahan besar di backup ini diperiksa dan disetujui {who} pada {time}: {why}', who=e(last['accepted']['who']), time=ts(last['accepted']['t']), why=e(last['accepted']['reason']))}</p>"))
    if c["state"] == "CURIGA" and "pending" in d and not demo:
        h.append(f"<p class=done role=status>{_('Disetujui. Backup ini diuji ulang dalam satu jam, lalu statusnya berubah.')}</p>" if done else panels.accept(c, error))
    moved = changed(rs)
    if moved:
        h.append(fresh("changed", moved))
    if len(rs) > 1:
        h.append(fresh("rto", f"<h2>{_('Waktu pulih tiap uji (detik)')}</h2>{chart(rs, c['rto_target'])}"))
    h.append(fresh("rows", row_trends(rs), ""))
    if rs:
        t = [f"<div class='head pad'><h2>{_('Riwayat uji pulih')}</h2></div>"
             "<div class=scroll role=region aria-label='" + _('Riwayat uji pulih') + "' tabindex=0><table class=top><thead><tr>" + _("<th>Backup diterima<th>Hasil<th>Waktu pulih<th>Pemeriksaan<th>Temuan") + "</tr></thead><tbody>"]
        for r in rs[::-1]:
            found = r["problems"] + r["signals"]
            passed = sum(bool(x["ok"]) for x in r["checks"])
            t.append(f"<tr><th scope=row class=num>{ts(r['backup_time'])}<td>{state_mark(r['verdict'])}<td class=num>{duration(r['rto_seconds'])}"
                     f"<td class=num>{_('{ok} dari {n} lolos', ok=passed, n=len(r['checks']))}<td class=wrap>"
                     + ("<ul>" + "".join(f"<li>{e(message(x))}</li>" for x in found) + "</ul>" if found else f"<span class=mut>{_('tidak ada')}</span>") + "</tr>")
        h.append(fresh("history", "".join(t) + "</tbody></table></div>", "card") + "<p class='mut small'>" + _("Menampilkan paling banyak 90 uji terakhir. "
                 "Lulus berarti data pulih dan tidak ada sinyal yang dikenal, bukan jaminan bebas malware.") + "</p>")
    return page(c["name"], pages.alert(error) + "".join(h), demo, error=bool(error))


def day_counts(reports, now):
    """Jumlah [LULUS, CURIGA, GAGAL] per hari UTC selama 30 hari terakhir."""
    days = {}
    for r in reports:
        if now - r["tested_at"] < 30 * DAY:
            days.setdefault(time.strftime("%Y-%m-%d", time.gmtime(r["tested_at"])), [0, 0, 0])[VERDICTS.index(r["verdict"])] += 1
    return days


class Live:
    """Aktivitas server 5 menit terakhir dari /proc: [waktu, MB/s masuk, % prosesor, % memori]. Tanpa data klien."""
    STEP, KEEP = 2, 151

    def __init__(self, demo=False):
        self.demo, self.points, self.last = demo, deque(maxlen=self.KEEP), None

    def read(self):
        cpu = list(map(int, Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]))
        mem = {x.split(":")[0]: int(x.split()[1]) for x in Path("/proc/meminfo").read_text().splitlines()[:5]}
        routes = [x.split() for x in Path("/proc/net/route").read_text().splitlines()[1:]]
        main = {r[0] for r in routes if r[1] == "00000000"}  # hanya jalur keluar utama, supaya bridge tidak terhitung dua kali
        rx = 0
        for x in Path("/proc/net/dev").read_text().splitlines()[2:]:
            name, _sep, v = x.partition(":")
            if name.strip() in main or not main and name.strip() != "lo":
                rx += int(v.split()[0])
        return time.time(), rx, sum(cpu), cpu[3] + cpu[4], 100 * (1 - mem["MemAvailable"] / mem["MemTotal"])

    def sample(self):
        new, old = self.read(), self.last
        self.last = new
        if old and new[0] > old[0] and new[2] > old[2]:
            self.points.append([round(new[0], 1), round(max(0, new[1] - old[1]) / (new[0] - old[0]) / 1e6, 3),
                                round(100 * (1 - (new[3] - old[3]) / (new[2] - old[2])), 1), round(new[4], 1)])

    def run(self):
        while True:
            try:
                self.sample()
            except (OSError, ValueError, KeyError, IndexError):
                self.last = None
            time.sleep(self.STEP)

    def data(self, now):
        if not self.demo:
            return list(self.points)
        out, end = [], int(now) // self.STEP * self.STEP
        for t in range(end - self.STEP * (self.KEEP - 1), end + 1, self.STEP):
            wave = lambda period, shift=0: math.sin(2 * math.pi * (t + shift) / period)
            busy = max(0, wave(170) + .35 * wave(47, 9)) ** .7  # backup datang bergelombang
            noise = int(hashlib.sha256(str(t).encode()).hexdigest()[:4], 16) / 65535
            out.append([t, round(38 * busy * (.82 + .3 * noise) + .2 * noise, 2), round(9 + 46 * busy + 7 * noise, 1), round(41 + 9 * busy + 1.2 * wave(260) + noise, 1)])
        return out


START = time.time()


def demo_data():
    now = time.time()

    def client(name, verdicts, base, state=None, age=7.0, copy="OK", rto=900, gb=10):
        rs = []
        for i, v in enumerate(verdicts):
            t = START - (age + 24 * (len(verdicts) - 1 - i)) * 3600
            bad = v == "GAGAL"
            rs.append({"id": hashlib.sha256(f"{name}{i}".encode()).hexdigest()[:8], "client": name, "backup_time": t, "tested_at": t + 1800,
                       "files": 1840 + 6 * i, "changed": 1284 if v == "CURIGA" else 6 + i * 7 % 19 if i else None, "verdict": v, "rto_seconds": round(base * (1 + .012 * i + .07 * (i * 7 % 5)), 1), "rto_target": rto,
                       "checks": [{"name": "jumlah baris orders", "expect": 41200 + 310 * i, "got": 41200 + 310 * i - 95 * bad, "ok": not bad},
                                  {"name": "jumlah baris customers", "expect": 8100 + 12 * i, "got": 8100 + 12 * i, "ok": True}],
                       "problems": [f"pemeriksaan gagal: jumlah baris orders (harap {41200 + 310 * i}, dapat {41200 + 310 * i - 95})"] if bad else [],
                       "signals": ["file umpan berubah: files/000_payroll_summary.csv", "1284 file tampak terenkripsi, contoh: files/000_payroll_summary.csv"] if v == "CURIGA" else []})
        clean = [r for r in rs if r["verdict"] == "LULUS"]
        return {"name": name, "state": state or (verdicts[-1] if verdicts else "BELUM ADA BACKUP"), "last_backup": rs[-1]["backup_time"] if rs else None,
                "snapshots": len(rs), "max_age_hours": 26, "rto_target": rto, "clean": clean[-1] if clean else None, "copy": copy,
                "copies": {} if copy == "TIDAK ADA" else {"folder": "TANPA KUNCI", "s3": copy}, "size": gb * 1e9, "reports": rs, "days": day_counts(rs, now)}
    L = "LULUS"
    cl = [client("demo-clinic", [L] * 29 + ["CURIGA"], 212, age=1.2, gb=184), client("demo-retail", [L] * 24, 64, age=3.6, gb=42.5),
          client("demo-logistics", [L] * 11 + ["GAGAL"] + [L] * 9, 388, age=5.1, gb=231), client("demo-hotel", [L] * 16, 95, "TERLAMBAT", 53, gb=76),
          client("demo-factory", [L] * 28, 540, age=8.4, gb=166.5)]
    used = [(now - DAY * i, 7e11 - 5.6e9 * i + 4e9 * math.sin(i)) for i in range(29, -1, -1)]
    return {"generated": now, "disk": {"free": 1.3e12, "total": 2e12}, "offsite": True, "kit_ok": True, "notify": "OK", "clients": cl,
            "history": used, "brand": {"name": "Example IT Services", "contact": "support@example.com", "timezone": "Asia/Singapore", "clients": {"demo-clinic": "Demo Clinic"}},
            "days": day_counts([r for c in cl for r in c["reports"]], now)}


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "VRAP", "", 15

    def send(self, code, body, kind="text/html; charset=utf-8", style="'self'", script="'self'", **headers):
        raw = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        for k, v in {"Content-Type": kind, "Content-Length": len(raw), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                     "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY", "Content-Security-Policy":
                     f"default-src 'none'; style-src {style}; script-src {script}; connect-src {script}; font-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"}.items():
            self.send_header(k, str(v))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(raw)

    def token(self, name="vrap"):
        try:
            return SimpleCookie(self.headers.get("Cookie", ""))[name].value
        except (KeyError, CookieError):
            return ""

    def ask(self, op, **a):
        return self.server.ask(op, token=self.token(), **a)

    def identify(self):
        """Siapa yang membuka halaman ini, menurut pengelola; None bila belum masuk."""
        if self.server.demo:
            return DEMO
        if not self.token():
            return None
        try:
            me = self.ask("me")
        except Refused:
            return None
        return me | {"csrf": pages.csrf(self.token()), "left": me["until"] - time.time()}

    def cookie(self, value, age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return f"vrap={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}"

    def handle_safely(self, fn):
        chosen = self.token("lang")
        lang.set(chosen if chosen in LANGS else self.server.lang)
        WHO.set(None)
        try:
            fn()
        except ConnectionError:
            pass
        except Refused:  # sesi habis di tengah permintaan
            self.go("/login")
        except (OSError, ValueError, KeyError) as x:
            self.log_error("%r", x)
            self.send(503, page(_("Belum siap"), _("<h1>Data belum tersedia</h1><p>Ringkasan belum diterbitkan. Tunggu satu menit, lalu "
                                                       "periksa layanan <code>vrap-manager</code> dan <code>vrap-publish</code> di server.</p>"), user=False))

    def do_GET(self):
        self.handle_safely(self.get)

    def do_POST(self):
        self.handle_safely(self.post)

    def missing(self):
        self.send(404, page(_("Tidak ditemukan"), _("<h1>Halaman tidak ditemukan</h1><p><a href='/'>Kembali ke semua klien</a></p>"), self.server.demo))

    def go(self, where, **headers):
        self.send(303, "", Location=where, **headers)

    def get(self):
        path, _sep, query = self.path.partition("?")
        path, q = unquote(path), {k: v[0] for k, v in parse_qs(query).items()}
        if path == "/style.css":
            return self.send(200, CSS, "text/css")
        if path == "/app.js":
            return self.send(200, JS, "text/javascript; charset=utf-8")
        if path == "/doto.woff2":
            return self.send(200, FONT, "font/woff2")
        if q.get("lang") in LANGS:  # lstrip dan quote: alamat tujuan tidak pernah bisa menunjuk ke situs lain
            return self.go("/" + quote(path.lstrip("/")), Set_Cookie=f"lang={q['lang']}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000")
        srv, now, me = self.server, time.time(), self.identify()
        WHO.set(me)
        if me is None:
            if path == "/login":
                return self.send(200, pages.signin())
            return self.send(200, pages.setup()) if path == "/setup" else self.go("/login")
        if path in ("/login", "/setup", "/login/code", "/setup/finish"):
            return self.go("/")
        if path == "/live.json":
            return self.send(200, json.dumps(srv.live.data(now)), "application/json") if me["role"] == "owner" else self.send(404, "[]", "application/json")
        parts = path.split("/")
        if parts[1] == "client" and parts[3:] == ["settings"] and not srv.demo:
            try:
                return self.send(200, panels.client_edit(self.ask("client_get", name=parts[2]), self.waits(parts[2]), done="saved" in q))
            except Refused:
                return self.missing()
        if path == "/" or parts[1] == "client" and len(parts) in (3, 4):
            return self.client_pages(parts, now)
        if srv.demo:
            return self.missing()
        try:
            if path == "/account":
                return self.send(200, pages.account(me))
            if path == "/audit":
                return self.send(200, pages.audit(self.ask("audit", person=q.get("person", ""), client=q.get("client", ""), failed=q.get("failed", "")), q))
            if path == "/reports":
                return self.send(200, panels.reports(self.ask("data"), done="saved" in q))
            if path == "/notifications":
                return self.send(200, panels.notifications(self.ask("notify_get"), done="saved" in q))
            if path == "/clients/new":
                return self.send(200, panels.client_new(self.ask("client_form")))
            if path == "/users":
                return self.send(200, pages.users(self.ask("users")))
            if path in ("/users/new", "/users/edit"):
                d = self.ask("users")
                u = next((u for u in d["users"] if u["email"] == q.get("email")), None)
                if path == "/users/new" or u:
                    return self.send(200, pages.person(d["known"], u, new=path == "/users/new"))
        except Refused:
            pass  # tidak diizinkan dijawab sama seperti tidak ada
        self.missing()

    def waits(self, name):
        return [p for p in self.ask("client", name=name)["pending"] if p["client"] == name]

    def settings(self, f, form):
        """Semua formulir pengaturan. Izin diperiksa pengelola; yang tidak diizinkan dijawab sama seperti halaman yang tidak ada."""
        path, parts = self.path, self.path.split("/")
        f = {k: v for k, v in f.items() if k not in ("op", "path", "token", "csrf")}  # milik sistem, tidak pernah dari formulir
        fill = {k: v for k, v in f.items() if k not in ("confirm", "code", "password", "bot")}
        try:
            if path == "/clients/new":
                people = form.get("people", [])
                try:
                    got = self.ask("client_add", **f | {"people": people})
                    return self.send(200, panels.client_file(got["name"], got["ticket"], got["engine"]))
                except Refused as x:
                    return self.send(400, panels.client_new(self.ask("client_form"), fill, people, str(x)))
            if path == "/clients/file":
                got = self.ask("client_file", ticket=f.get("ticket", ""))
                return self.send(200, json.dumps(got["file"], indent=1), "application/octet-stream", Content_Disposition=f'attachment; filename="{got["name"]}.enroll"')
            if len(parts) == 4 and parts[1] == "client" and parts[3] in ("settings", "renew"):
                name = unquote(parts[2])
                c, renew = self.ask("client_get", name=name), parts[3] == "renew"
                try:
                    got = self.ask("client_renew" if renew else "client_edit", **f | {"name": name})
                    if renew:
                        return self.send(200, panels.client_file(name, got["ticket"], got["engine"], False))
                    return self.go(f"/client/{quote(name)}/settings?saved")
                except Refused as x:
                    if str(x) in ("denied", "missing"):
                        raise
                    return self.send(400, panels.client_edit(c, self.waits(name), None if renew else fill, str(x), parts[3]))
            if len(parts) == 4 and parts[1] == "client" and parts[3] == "accept":
                name = unquote(parts[2])
                try:
                    self.ask("accept", **f | {"name": name})
                    return self.go(f"/client/{quote(name)}?accepted")
                except Refused as x:
                    if str(x) in ("denied", "missing"):
                        raise
                    d = self.ask("client", name=name)
                    return self.send(400, detail(d, next(c for c in d["clients"] if c["name"] == name), time.time(), error=str(x)))
            if path == "/changes/cancel":
                self.ask("change_cancel", id=f.get("id", ""))
                return self.go("/")
            if path in ("/notifications/telegram", "/notifications/email", "/notifications/off"):
                off, d = path.endswith("off"), self.ask("notify_get")
                name = f"off-{f.get('channel', '')}" if off else path.rpartition("/")[2]
                try:
                    got = self.ask("notify_off", **f) if off else self.ask("notify_save", **f | {"channel": name})
                except Refused as x:
                    if str(x) == "missing":
                        raise
                    return self.send(400, panels.notifications(d, fill, str(x), name))
                if off or got.get("saved"):
                    return self.go("/notifications" + ("" if off else "?saved"))
                return self.send(200 if "chats" in got else 400, panels.notifications(d, fill, form=name, failed=got.get("failed", ""), chats=got.get("chats")))
            if path == "/reports":
                try:
                    self.ask("brand_save", **f)
                    return self.go("/reports?saved")
                except Refused as x:
                    if str(x) == "denied":
                        raise
                    return self.send(400, panels.reports(self.ask("data"), fill, str(x)))
        except Refused as x:
            if str(x) == "ticket":
                return self.send(410, page(_("Tidak ditemukan"), pages.alert("ticket") + f"<h1>{_('File pendaftaran')}</h1><p><a href='/'>{_('Semua klien')}</a></p>", error=True))
        self.missing()

    def client_pages(self, parts, now):
        srv, name = self.server, parts[2] if len(parts) > 2 else ""
        try:
            d = demo_data() if srv.demo else self.ask("client", name=name) if name else self.ask("data")
        except Refused:
            return self.missing()
        if parts == ["", ""]:
            return self.send(200, overview(d, now, srv.demo))
        c = next((c for c in d["clients"] if c["name"] == name), None)
        if c and len(parts) == 3:
            return self.send(200, detail(d, c, now, srv.demo, done="accepted" in self.path.partition("?")[2]))
        if c and parts[3:] == ["report"] and c["reports"]:
            rs = c["reports"][::-1]
            if c["clean"] and c["clean"]["id"] not in [r["id"] for r in rs]:
                rs.append(c["clean"])  # titik bersih yang lebih tua dari riwayat yang ditampilkan
            html = render(rs, d.get("brand"), c["name"])
            if srv.demo:
                html = html.replace("<h1>", "<h1>" + _("DATA CONTOH. "), 1)
            return self.send(200, html, style="'unsafe-inline'", script="'none'",
                             Content_Disposition=f'attachment; filename="{_("laporan")}-{c["name"]}.html"')
        self.missing()

    def post(self):
        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or int(size) > 16384:
            self.close_connection = True
            return self.send(413, "")
        form = parse_qs(self.rfile.read(int(size)).decode("utf-8", "replace"))
        f = {k: v[0] for k, v in form.items()}
        if self.server.demo:
            return self.send(404, "")
        me = self.identify()
        WHO.set(me)
        if self.path == "/login":
            try:
                return self.send(200, pages.second(self.ask("login", email=f.get("email", ""), password=f.get("password", ""))["pending"]))
            except Refused as x:
                WHO.set(None)
                return self.send(401, pages.signin(str(x), f.get("email", "")))
        if self.path == "/login/code":
            try:
                return self.enter(self.ask("code", pending=f.get("pending", ""), code=f.get("code", "")))
            except Refused as x:
                return self.send(401, pages.signin(str(x)) if str(x) == "again" else pages.second(f.get("pending", ""), str(x)))
        if self.path in ("/setup", "/setup/finish"):
            return self.prepare(f)
        if me is None:
            return self.go("/login")
        if not hmac.compare_digest(f.get("csrf", ""), me["csrf"]):
            return self.send(403, "")
        if self.path == "/logout":
            self.ask("logout")
            return self.go("/login", Set_Cookie=self.cookie("", 0))
        if self.path == "/extend":
            age = self.ask("extend")["age"]
            return self.send(200, json.dumps({"left": age}), "application/json", Set_Cookie=self.cookie(self.token(), age))
        if self.path in ("/account/password", "/account/codes"):
            return self.own(self.path.rpartition("/")[2], f, me)
        if self.path in ("/users/new", "/users/edit", "/users/reset", "/users/remove"):
            return self.people(self.path.rpartition("/")[2], f, form.get("clients", []))
        self.settings(f, form)

    def enter(self, got, body=None):
        c = self.cookie(got["token"], got["age"])
        return self.send(200, body, Set_Cookie=c) if body else self.go("/", Set_Cookie=c)

    def prepare(self, f):
        WHO.set(None)
        code, who = f.get("setup", ""), None
        try:
            who = self.ask("setup_start", setup=code)
            if self.path == "/setup":
                return self.send(200, pages.setup_form(code, who))
            if f.get("password") != f.get("again"):
                raise Refused("repeat")
            got = self.ask("setup_finish", setup=code, password=f.get("password", ""), code=f.get("code", ""))
        except Refused as x:
            return self.send(400, pages.setup_form(code, who, str(x)) if who and str(x) not in ("setup", "locked") else pages.setup(str(x)))
        self.enter(got, pages.codes(got["codes"], True))

    def own(self, what, f, me):
        try:
            if what == "codes":
                return self.send(200, pages.codes(self.ask("codes", confirm=f.get("confirm", ""))["codes"], False))
            if f.get("password") != f.get("again"):
                raise Refused("repeat")
            got = self.ask("password", confirm=f.get("confirm", ""), password=f.get("password", ""))
        except Refused as x:
            return self.send(400, pages.account(me, str(x), what))
        WHO.set(me | {"csrf": pages.csrf(got["token"])})  # sesi baru, jadi formulirnya juga harus memakai penanda baru
        self.enter(got, pages.account(me, done=_("Sandi sudah diganti. Perangkat lain sudah keluar.")))

    def people(self, what, f, clients):
        try:
            d = self.ask("users")
        except Refused:
            return self.missing()
        u = next((u for u in d["users"] if u["email"] == f.get("email")), None)
        if what != "new" and not u:
            return self.missing()
        typed = {"email": f.get("email", ""), "name": f.get("name", ""), "role": f.get("role", ""), "clients": clients, "until": None, "alerts": bool(f.get("alerts"))}
        try:
            if what in ("new", "edit"):
                try:
                    typed["until"] = pages.until_value(f.get("until", ""))
                except (ValueError, OverflowError):
                    raise Refused("until")
            got = self.ask({"new": "user_add"}.get(what, "user_" + what), confirm=f.get("confirm", ""), **typed)
        except Refused as x:
            shown = typed if what in ("new", "edit") else u
            return self.send(400, pages.person(d["known"], shown, str(x), what if what in ("reset", "remove") else "save", new=what == "new"))
        if "code" in got:
            return self.send(200, pages.invite(typed["name"] or u["name"], got["code"]))
        self.go("/users")


DEMO = {"name": "Sample owner", "email": "owner@example.com", "role": "owner", "clients": [], "csrf": "", "left": 0}


def create(port, demo=False, language="en", ask=manager.ask):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)  # sengaja lokal saja; lihat README untuk akses jarak jauh
    srv.ask, srv.demo, srv.lang, srv.live = ask, demo, language, Live(demo)
    return srv


def serve(port, demo=False, language="en"):
    srv = create(port, demo, language)
    if not demo:
        threading.Thread(target=srv.live.run, daemon=True).start()
    print(f"Dashboard: http://127.0.0.1:{srv.server_port}" + (" (sample data)" if demo else ""), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
