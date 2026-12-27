"""Kerangka halaman, formulir masuk, akun, pengguna, dan catatan audit. Semua nilai di-escape; tidak ada skrip atau gaya di dalam halaman.

Aturan WCAG 2.2 AA yang dijaga di sini: label untuk tiap isian, pesan kesalahan yang terhubung ke isiannya dan langsung mendapat fokus,
satu h1, tautan lewati navigasi, tabel lebar yang bisa digulir dengan keyboard, dan status yang tidak hanya dibedakan warna.
"""
import hashlib, time
from contextvars import ContextVar
from datetime import datetime, timedelta
from html import escape

from . import qr
from .i18n import LANGS, _, lang

e = lambda v: escape(str(v))
WHO = ContextVar("who", default=None)  # orang yang membuka halaman ini: {name, role, csrf, left}

ROLES = {"owner": ("Pemilik", "Semua klien dan semua pengaturan"),
         "engineer": ("Teknisi", "Status, laporan, dan catatan audit klien yang ditugaskan"),
         "auditor": ("Auditor", "Sama seperti teknisi, tetapi tidak pernah bisa mengubah apa pun"),
         "client": ("Pengguna klien", "Status dan laporan perusahaannya sendiri")}
ERRORS = {
    "login": "Email atau sandi salah.",
    "locked": "Terlalu banyak percobaan. Tunggu 15 menit, lalu coba lagi.",
    "code": "Kode salah atau sudah dipakai. Tunggu kode berikutnya, lalu coba lagi.",
    "again": "Waktu habis. Masukkan email dan sandi lagi.",
    "setup": "Kode penyiapan salah, sudah dipakai, atau kedaluwarsa. Minta kode baru.",
    "weak": "Sandi terlalu mudah ditebak. Pakai paling sedikit 12 karakter, misalnya beberapa kata acak, tanpa nama atau email Anda.",
    "repeat": "Kedua sandi tidak sama.",
    "confirm": "Sandi Anda salah, jadi tidak ada yang diubah.",
    "email": "Alamat email tidak valid.",
    "name": "Nama harus diisi, paling banyak 80 karakter.",
    "role": "Pilih satu peran.",
    "client": "Klien itu tidak ada.",
    "one_client": "Pengguna klien harus punya tepat satu klien.",
    "one_owner": "Pemilik selalu tepat satu orang. Menggantinya hanya bisa lewat perintah di server.",
    "until": "Tanggal berakhir harus tanggal yang benar, paling cepat hari ini.",
    "exists": "Email itu sudah terdaftar.",
    "unknown": "Orang itu sudah tidak terdaftar.",
    "self": "Akun Anda sendiri tidak bisa diatur ulang dari sini.",
    "client_name": "ID pendek hanya boleh huruf kecil, angka, dan tanda hubung.",
    "client_exists": "Klien dengan ID itu sudah ada.",
    "official": "Pakai paling banyak 100 karakter dalam satu baris.",
    "tables": "Untuk database, isi paling sedikit satu nama tabel.",
    "engine": "Sistem itu belum disiapkan di server ini.",
    "max_age": "Batas terlambat harus angka jam, paling sedikit sama dengan jarak antar backup dan paling banyak 720.",
    "accept": "Yang bisa disetujui hanya backup terbaru, dan hanya selama ia ditandai mencurigakan.",
    "every": "Pilih jarak antar backup dari 1 sampai 24 jam.",
    "rto": "Pilih target waktu pulih.",
    "max_gb": "Batas penyimpanan harus angka lebih dari 0, atau kosong.",
    "limit_low": "Batas itu lebih kecil dari yang sudah terpakai, jadi backup baru akan ditolak.",
    "keep": "Lama simpan harus angka hari, dan yang per bulan tidak boleh lebih pendek dari yang per hari.",
    "need_code": "Perubahan ini mengurangi perlindungan. Isi alasan, sandi, dan kode 6 angka.",
    "canary": "File umpan yang asli tidak ada di backup mana pun. Daftarkan mesin ini sebagai klien baru.",
    "ticket": "File itu sudah diunduh atau waktunya habis. Buat pendaftaran baru dari pengaturan klien.",
    "timezone": "Zona waktu itu tidak dikenal.",
    "token": "Token bot tidak valid. Salin lagi dari BotFather.",
    "chat": "ID obrolan tidak valid.",
    "smtp": "Periksa server email, port, dan nama pengguna.",
    "address": "Periksa alamat email pengirim dan penerima.",
    "smtp_password": "Isi sandi email. Sandi yang tersimpan hanya dipakai untuk server dan pengguna yang sama.",
    "network": "Layanan pengirim tidak menjawab. Periksa vrap-notify-try di server.",
}
FIELD = {"login": "email", "code": "code", "setup": "setup", "weak": "password", "repeat": "again", "confirm": "confirm", "email": "email", "name": "name",
         "until": "until", "exists": "email", "one_client": "clients", "client": "clients", "role": "role", "client_name": "name", "client_exists": "name", "official": "official", "tables": "tables", "engine": "engine",
         "every": "every", "rto": "rto", "max_gb": "max_gb", "limit_low": "max_gb", "keep": "daily", "max_age": "max_age", "timezone": "timezone", "token": "bot", "chat": "chat", "smtp": "host", "address": "from", "smtp_password": "password"}
WHAT = {
    "signin": "Masuk", "lock": "Dikunci 15 menit karena terlalu banyak percobaan", "signout": "Keluar", "setup": "Menyiapkan akun", "password": "Mengganti sandi",
    "codes": "Membuat kode pemulihan baru", "user_add": "Menambah pengguna", "user_edit": "Mengubah pengguna", "user_reset": "Mengatur ulang akun",
    "user_remove": "Menghapus pengguna", "denied": "Mencoba membuka halaman yang tidak diizinkan", "refused": "Mencoba membuka klien yang tidak ditugaskan",
    "client_add": "Menambah klien", "client_renew": "Membuat pendaftaran baru untuk klien", "limit": "Mengubah batas atau lama simpan", "copy_on": "Menyalakan salinan kedua",
    "copy_off": "Mematikan salinan kedua", "accept": "Menerima salinan dari server lain", "kit": "Membuat recovery kit", "branding": "Mengubah identitas laporan",
    "notify": "Mengubah notifikasi", "client_file": "Mengunduh file pendaftaran klien", "change_ask": "Meminta perubahan yang mengurangi perlindungan", "change_cancel": "Membatalkan perubahan yang ditunda",
    "change_done": "Perubahan yang ditunda mulai berlaku", "accept_backup": "Menyetujui perubahan besar di backup", "prune": "Membuang backup lama", "suspect": "Backup ditandai mencurigakan", "failed": "Backup gagal dipulihkan",
}
TEXTS = {x for v in ROLES.values() for x in v} | set(ERRORS.values()) | set(WHAT.values())


def csrf(token):
    return hashlib.sha256(b"csrf:" + (token or "").encode()).hexdigest()[:32]


def switch():
    """Tautan ke bahasa lain; alamat halamannya tetap sama."""
    return "".join(f"<a href='?lang={k}' lang={k} hreflang={k}>{v}</a>" for k, v in LANGS.items() if k != lang.get())


def nav(title, demo):
    me = WHO.get()
    items = [("/", _("Ringkasan"))]
    if not demo:
        items.append(("/reports", _("Laporan")))
    if me["role"] == "owner" and not demo:
        items.append(("/notifications", _("Notifikasi")))
        items.append(("/users", _("Pengguna dan peran")))
    if me["role"] != "client" and not demo:
        items.append(("/audit", _("Catatan audit")))
    if not demo:
        items.append(("/account", _("Akun saya")))
    links = "".join(f"<li><a href='{h}'{' aria-current=page' if t == title else ''}>{t}</a></li>" for h, t in items)
    out = "" if demo else f"<form method=post action=/logout>{hidden()}<button>{_('Keluar')}</button></form>"
    return (f"<header class=side><a class=brand href='/'><b class=dot>VRAP</b><span class='mut small'>Manager</span></a><nav aria-label='{_('Utama')}'><ul>{links}</ul></nav>"
            f"<div class=me><b>{e(me['name'])}</b><span class='mut small'>{_(ROLES[me['role']][0])}</span>{out}<span class=small>{switch()}</span></div></header>")


def page(title, body, demo=False, user=True, error=False):
    me = WHO.get()
    user = user and me is not None
    head = (f"<!DOCTYPE html><html lang={lang.get()}><head><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            + ("<script src=/app.js defer></script>" if user else "") +
            f"<title>{_('Kesalahan: ') if error else ''}{e(title)} · VRAP</title><link rel=stylesheet href=/style.css></head>")
    if not user:
        return head + f"<body class=plain><main><p class=brand><b class=dot>VRAP</b></p>{body}<p class='small center'>{switch()}</p></main></body></html>"
    banner = f"<div class=demo>{_('DATA CONTOH: semua klien dan angka di halaman ini fiktif')}</div>" if demo else ""
    ending = (f"<div id=ending class='card pad' role=alert hidden data-left={int(me['left'])} data-csrf={me['csrf']}><p>{_('Sesi Anda hampir berakhir.')}</p>"
              f"<button type=button>{_('Tetap masuk')}</button></div>") if me.get("left") else ""
    pause = (f"<button type=button class=pill id=live hidden data-on='{_('Jeda pembaruan')}' data-paused='{_('Lanjutkan pembaruan')}' data-off='{_('Terputus')}'><i></i><span></span></button>"
             if "data-fresh" in body else "")
    return (head + f"<body><a class=skip href='#isi'>{_('Lewati ke isi')}</a>{banner}<div class=shell>{nav(title, demo)}<main id=isi tabindex=-1>{pause}{ending}{body}</main></div></body></html>")


# ---------- bagian formulir

def hidden(**kw):
    me = WHO.get()
    return "".join(f"<input type=hidden name={k} value='{e(v)}'>" for k, v in (({"csrf": me["csrf"]} if me else {}) | kw).items())


def alert(error, back=""):
    """Mendapat fokus saat halaman dibuka, jadi pembaca layar langsung membacanya."""
    if not error:
        return ""
    at = FIELD.get(error)
    text = _(ERRORS[error]) if error in ERRORS else _("Terjadi kesalahan. Coba lagi.")
    return f"<div class=alert role=alert tabindex=-1 autofocus id=galat><b>{_('Belum berhasil')}</b><p>" + (f"<a href='#{at}'>{text}</a>" if at and at not in ("clients", "role") else text) + "</p></div>"


def field(name, label, error=None, help="", type="text", value="", extra="", id=None):
    id = id or name
    bad = bool(error) and FIELD.get(error) == name
    by = " ".join(x for x in (f"{id}-info" if help else "", "galat" if bad else "") if x)
    return (f"<div class=field><label for={id}>{label}</label>" + (f"<span class='mut small' id={id}-info>{help}</span>" if help else "") +
            f"<input id={id} name={name} type={type} value='{e(value)}'{f' aria-describedby={chr(39)}{by}{chr(39)}' if by else ''}{' aria-invalid=true' if bad else ''} {extra}></div>")


def confirm(error=None, id="confirm"):
    return field("confirm", _("Sandi Anda sekarang"), error, _("Untuk memastikan ini memang Anda."), "password", extra="required autocomplete=current-password", id=id)


def region(label, table):
    """Tabel lebar bisa digulir dengan keyboard dan punya nama."""
    return f"<div class=scroll role=region aria-label='{label}' tabindex=0>{table}</div>"


def when(t):
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M") if t else _("belum pernah")


def until_text(t):
    return datetime.fromtimestamp(t - 1).strftime("%Y-%m-%d") if t else ""


def until_value(text):
    """Berlaku sampai akhir hari itu menurut jam server. ValueError bila bukan tanggal."""
    return (datetime.strptime(text, "%Y-%m-%d") + timedelta(days=1)).timestamp() if text else None


# ---------- masuk dan penyiapan

def signin(error=None, email="", note=""):
    return page(_("Masuk"), f"<form class='card pad narrow' method=post action=/login>{alert(error)}{note}<h1>{_('Masuk')}</h1>"
                + field("email", _("Email"), error, value=email, extra="required autocomplete=username inputmode=email autocapitalize=none spellcheck=false")
                + field("password", _("Sandi"), error, type="password", extra="required autocomplete=current-password")
                + f"<button class=pri>{_('Lanjut')}</button><p class=small><a href='/setup'>{_('Punya kode penyiapan? Siapkan akun Anda')}</a></p></form>", user=False, error=bool(error))


def second(pending, error=None):
    return page(_("Kode dua langkah"), f"<form class='card pad narrow' method=post action=/login/code>{alert(error)}<h1>{_('Pastikan ini Anda')}</h1>{hidden(pending=pending)}"
                + field("code", _("Kode 6 angka"), error, _("Dari aplikasi autentikator Anda. Tanpa ponsel, masukkan satu kode pemulihan."), extra="required autocomplete=one-time-code autocapitalize=none spellcheck=false")
                + f"<button class=pri>{_('Masuk')}</button><p class=small><a href='/login'>{_('Mulai lagi')}</a></p></form>", user=False, error=bool(error))


def setup(error=None):
    return page(_("Siapkan akun"), f"<form class='card pad narrow' method=post action=/setup>{alert(error)}<h1>{_('Siapkan akun Anda')}</h1>"
                + field("setup", _("Kode penyiapan"), error, _("Dari orang yang menambahkan Anda. Berlaku 24 jam dan hanya sekali."), extra="required autocomplete=off autocapitalize=none spellcheck=false")
                + f"<button class=pri>{_('Lanjut')}</button><p class=small><a href='/login'>{_('Kembali ke halaman masuk')}</a></p></form>", user=False, error=bool(error))


def setup_form(code, who, error=None):
    uri = f"otpauth://totp/VRAP:{who['email'].replace('@', '%40')}?secret={who['secret']}&issuer=VRAP"
    spaced = " ".join(who["secret"][i:i + 4] for i in range(0, len(who["secret"]), 4))
    return page(_("Siapkan akun"), f"<form class='card pad narrow' method=post action=/setup/finish>{alert(error)}<h1>{_('Halo, {name}', name=e(who['name']))}</h1>{hidden(setup=code)}"
                f"<h2>{_('1. Buat sandi')}</h2>" + field("email", _("Email"), value=who["email"], extra="readonly autocomplete=username")
                + field("password", _("Sandi baru"), error, _("Paling sedikit 12 karakter. Beberapa kata acak lebih kuat dan lebih mudah diingat."), "password", extra="required minlength=12 autocomplete=new-password")
                + field("again", _("Ulangi sandi"), error, type="password", extra="required autocomplete=new-password")
                + f"<h2>{_('2. Hubungkan aplikasi autentikator')}</h2><p>{_('Pindai kode ini dengan aplikasi autentikator di ponsel Anda.')}</p>{qr.svg(uri, _('Kode QR untuk aplikasi autentikator. Kuncinya juga tertulis di bawah.'))}"
                f"<p class=small>{_('Tidak bisa memindai? Ketik kunci ini di aplikasi:')}<br><code class=key>{spaced}</code></p>"
                + field("code", _("Kode 6 angka dari aplikasi"), error, extra="required autocomplete=one-time-code inputmode=numeric")
                + f"<button class=pri>{_('Selesai')}</button></form>", user=False, error=bool(error))


def codes(rows, first):
    body = (f"<h1>{_('Simpan kode pemulihan Anda')}</h1><div class='card pad'><p>{_('Bila ponsel Anda hilang, satu kode ini menggantikan kode 6 angka. Tiap kode berlaku sekali, dan semuanya tidak akan ditampilkan lagi.')}</p>"
            "<ul class=codes>" + "".join(f"<li><code>{e(c)}</code></li>" for c in rows) + f"</ul><p>{_('Cetak atau tulis, lalu simpan terpisah dari ponsel Anda.')}</p>"
            f"<p><a class='btn pri' href='/'>{_('Sudah saya simpan')}</a></p></div>")
    return page(_("Kode pemulihan"), body, user=not first)


# ---------- akun sendiri

def account(me, error=None, form="", done=""):
    bad = lambda f: error if form == f else None
    return page(_("Akun saya"), f"{alert(error)}{done and f'<p class=done role=status>{done}</p>'}<h1>{_('Akun saya')}</h1><div class='card pad'><dl class=facts><div><dt>{_('Nama')}</dt><dd>{e(me['name'])}</dd></div>"
                f"<div><dt>{_('Email')}</dt><dd>{e(me['email'])}</dd></div><div><dt>{_('Peran')}</dt><dd>{_(ROLES[me['role']][0])}</dd></div><div><dt>{_('Klien')}</dt>"
                f"<dd>{_('Semua klien') if me['role'] == 'owner' else e(', '.join(me['clients'])) or _('Belum ada')}</dd></div></dl></div>"
                f"<form class='card pad' method=post action=/account/password>{hidden()}<h2>{_('Ganti sandi')}</h2><p class='mut small'>{_('Semua perangkat lain langsung keluar.')}</p>{confirm(bad('password'), 'confirm-1' if form == 'codes' else 'confirm')}"
                + field("password", _("Sandi baru"), bad("password"), _("Paling sedikit 12 karakter. Beberapa kata acak lebih kuat dan lebih mudah diingat."), "password", extra="required minlength=12 autocomplete=new-password")
                + field("again", _("Ulangi sandi"), bad("password"), type="password", extra="required autocomplete=new-password")
                + f"<button class=pri>{_('Ganti sandi')}</button></form>"
                f"<form class='card pad' method=post action=/account/codes>{hidden()}<h2>{_('Kode pemulihan')}</h2><p>{_('Tersisa {n} dari 8 kode. Membuat kode baru mematikan semua kode lama.', n=me['codes'])}</p>"
                f"{confirm(bad('codes'), 'confirm' if form == 'codes' else 'confirm-2')}<button>{_('Buat kode baru')}</button></form>", error=bool(error))


# ---------- pengguna dan peran

def status(kind, text):
    return f"<span class='mark {kind}'><i></i>{text}</span>"


def users(d, done=""):
    rows = "".join(
        f"<tr><th scope=row>{e(u['name'])}<br><span class='mut small'>{e(u['email'])}</span></th><td>{_(ROLES[u['role']][0])}</td><td class=wrap>{_('Semua klien') if u['role'] == 'owner' else e(', '.join(u['clients'])) or _('Belum ada')}"
        + (f"<br><span class='mut small'>{_('sampai {date}', date=until_text(u['until']))}</span>" if u["until"] else "") +
        f"</td><td>{status('bad', _('Berakhir')) if u['expired'] else status('ok', _('Aktif')) if u['ready'] else status('off', _('Belum disiapkan'))}</td><td class=num>{when(u['last'])}</td>"
        f"<td><a class=btn href='/users/edit?email={e(u['email'].replace('+', '%2B').replace('&', '%26'))}'>{_('Ubah')}<span class=sr> {e(u['name'])}</span></a></td></tr>" for u in d["users"])
    yes, no = (lambda t: f"<td>{t}</td>"), f"<td class=mut>{_('Tidak')}</td>"
    mine, own, every = yes(_("Yang ditugaskan")), yes(_("Perusahaannya")), yes(_("Semua klien"))
    nobody = yes(_("Tidak seorang pun")) * 4
    can = ((_("Melihat status dan laporan"), every + mine + mine + own), (_("Membaca catatan audit"), every + mine + mine + no), (_("Melihat kondisi server"), yes(_("Ya")) + no * 3),
           (_("Mengubah batas, lama simpan, dan menyetujui perubahan besar"), every + mine + no * 2), (_("Menambah klien dan mengatur notifikasi"), yes(_("Ya")) + no * 3),
           (_("Mengatur pengguna"), yes(_("Ya")) + no * 3), (_("Membuka file di dalam backup"), nobody), (_("Menghapus backup"), nobody))
    head = lambda *x: "<thead><tr>" + "".join(f"<th scope=col>{t}</th>" for t in x) + "</tr></thead>"
    return page(_("Pengguna dan peran"), f"{done}<div class=lead><div><h1>{_('Pengguna dan peran')}</h1><p class=mut>{_('Tiap orang hanya melihat klien yang ditugaskan kepadanya. Yang lain disembunyikan, termasuk namanya.')}</p></div>"
                f"<a class='btn pri' href='/users/new'>{_('Tambah orang')}</a></div><section class=card><h2 class=pad>{_('Orang')}</h2>"
                + region(_("Orang"), "<table>" + head(_("Nama"), _("Peran"), _("Klien"), _("Status"), _("Terakhir masuk"), f"<span class=sr>{_('Tindakan')}</span>") + f"<tbody>{rows}</tbody></table>")
                + f"</section><section class=card><h2 class=pad>{_('Yang bisa dilakukan tiap peran')}</h2>"
                + region(_("Yang bisa dilakukan tiap peran"), "<table>" + head(_("Tindakan"), *(_(ROLES[r][0]) for r in ROLES)) + "<tbody>" + "".join(f"<tr><th scope=row>{a}</th>{b}</tr>" for a, b in can) + "</tbody></table>") + "</section>")


def person(known, u=None, error=None, form="", new=True):
    """Formulir tambah atau ubah. u: isian terakhir, supaya tidak perlu diketik ulang setelah kesalahan."""
    u = u or {"email": "", "name": "", "role": "", "clients": [], "until": None}
    bad = error if form in ("", "save") else None
    owner = u["role"] == "owner"
    mark = lambda code: " aria-describedby=galat" if bad and FIELD.get(bad) == code else ""
    roles = "".join(f"<label class=pick><input type=radio name=role value={r} required{' checked' if u['role'] == r else ''}><span><b>{_(t)}</b><span class='mut small'>{_(x)}</span></span></label>"
                    for r, (t, x) in ROLES.items() if r != "owner")
    boxes = "".join(f"<label class=pick><input type=checkbox name=clients value='{e(c)}'{' checked' if c in u['clients'] else ''}><span>{e(c)}</span></label>" for c in known) or f"<p>{_('Belum ada klien.')}</p>"
    title = _("Tambah orang") if new else _("Ubah {name}", name=u["name"])
    body = (f"{alert(error)}<p class=small><a href='/users'>{_('Pengguna dan peran')}</a></p><h1>{e(title)}</h1><form class='card pad' method=post action='/users/{'new' if new else 'edit'}'>"
            + (hidden() if new else hidden(email=u["email"]) + f"<p class=mut>{e(u['email'])}</p>")
            + field("name", _("Nama"), bad, value=u["name"], extra="required maxlength=80 autocomplete=off")
            + (field("email", _("Email"), bad, _("Dipakai untuk masuk, dan untuk peringatan bila Anda menyalakannya di bawah."), value=u["email"], extra="required autocomplete=off inputmode=email autocapitalize=none spellcheck=false") if new else ""))
    if owner:
        body += hidden(role="owner") + f"<p>{_('Pemilik melihat semua klien. Perannya tidak bisa diubah dari sini.')}</p>"
    else:
        body += (f"<fieldset id=role{mark('role')}><legend>{_('Peran')}</legend>{roles}</fieldset><fieldset id=clients{mark('clients')}><legend>{_('Klien yang boleh dilihat')}</legend>{boxes}</fieldset>"
                 + field("until", _("Berlaku sampai, boleh kosong"), bad, _("Sesudah tanggal ini orang itu tidak bisa masuk. Berguna untuk auditor."), "date", until_text(u["until"]))
                 + f"<label class=pick><input type=checkbox name=alerts value=1{' checked' if u.get('alerts') else ''}><span><b>{_('Kirim peringatan lewat email')}</b><span class='mut small'>{_('Hanya tentang klien yang ditugaskan. Butuh email yang sudah disiapkan di halaman Notifikasi.')}</span></span></label>")
    body += confirm(bad) + f"<button class=pri>{_('Tambah dan buat kode') if new else _('Simpan')}</button></form>"
    if not new and not owner:
        body += (f"<form class='card pad' method=post action=/users/reset>{hidden(email=u['email'])}<h2>{_('Atur ulang akun')}</h2><p>{_('Untuk sandi yang lupa atau ponsel yang hilang. Orang ini langsung keluar dan mendapat kode penyiapan baru.')}</p>"
                 f"{confirm(error if form == 'reset' else None, 'confirm-2')}<button>{_('Atur ulang')}</button></form>"
                 f"<form class='card pad' method=post action=/users/remove>{hidden(email=u['email'])}<h2>{_('Hapus orang ini')}</h2><p>{_('Orang ini langsung keluar. Catatan auditnya tetap ada.')}</p>"
                 f"{confirm(error if form == 'remove' else None, 'confirm-3')}<button class=danger>{_('Hapus')}</button></form>")
    return page(_("Tambah orang") if new else _("Ubah {name}", name=u["name"]), body, error=bool(error))


def invite(name, code):
    return page(_("Kode penyiapan"), f"<h1>{_('Kode penyiapan untuk {name}', name=e(name))}</h1><div class='card pad'><p class=h1><code>{e(code)}</code></p>"
                f"<p>{_('Berikan kode ini langsung kepada orangnya, misalnya lewat telepon. Di halaman masuk, ia memilih {b}Siapkan akun{x}, lalu membuat sandinya sendiri.', b='<b>', x='</b>')}</p>"
                f"<p>{_('Kode berlaku 24 jam, hanya sekali, dan tidak ditampilkan lagi.')}</p><p><a class='btn pri' href='/users'>{_('Selesai')}</a></p></div>")


# ---------- catatan audit

def audit(d, q):
    pick = lambda name, label, every, items: (f"<div class=field><label for={name}>{label}</label><select id={name} name={name}><option value=''>{every}</option>"
                                              + "".join(f"<option{' selected' if x == q.get(name) else ''}>{e(x)}</option>" for x in items) + "</select></div>")
    rows = "".join(f"<tr><td class=num>{when(r['t'])}</td><td>{_('Tidak dikenal') if r['who'] == 'unknown' else e(r['who'])}</td><td class=wrap>{_(WHAT[r['what']]) if r['what'] in WHAT else e(r['what'])}"
                   + (f"<br><span class='mut small'>{e(r['info'])}</span>" if r["info"] else "") + f"</td><td>{e(r['client']) or '-'}</td><td>{status('ok', _('Berhasil')) if r['ok'] else status('bad', _('Ditolak atau bermasalah'))}</td></tr>" for r in d["rows"])
    shown = _("{n} catatan terbaru ditampilkan dari {total}.", n=len(d["rows"]), total=d["total"]) if d["total"] else _("Tidak ada catatan yang cocok.")
    return page(_("Catatan audit"), f"<h1>{_('Catatan audit')}</h1><p class=mut>{_('Tiap masuk, perubahan, dan percobaan yang ditolak. Tidak ada yang bisa mengubahnya dari sini, termasuk pemilik.')}</p>"
                f"<form class=filters method=get action=/audit>{pick('person', _('Orang'), _('Semua orang'), d['people'])}{pick('client', _('Klien'), _('Semua klien'), d['clients'])}"
                f"<div class=field><label for=failed>{_('Hasil')}</label><select id=failed name=failed><option value=''>{_('Semua hasil')}</option><option value=1{' selected' if q.get('failed') else ''}>{_('Hanya yang ditolak')}</option></select></div>"
                f"<button>{_('Saring')}</button></form><p class=small role=status>{shown}</p><section class=card>"
                + region(_("Catatan audit"), "<table><thead><tr>" + "".join(f"<th scope=col>{t}</th>" for t in (_("Waktu"), _("Siapa"), _("Apa"), _("Klien"), _("Hasil"))) + f"</tr></thead><tbody>{rows}</tbody></table>") + "</section>")
