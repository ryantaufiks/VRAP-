"""Halaman pengaturan: klien, notifikasi, dan laporan. Tiap perubahan meminta sandi; yang mengurangi perlindungan juga kode dua langkah, dan ditunda 24 jam."""
from .i18n import _
from .notify import CHANNELS, change_text
from .pages import FIELD, ROLES, WHO, alert, confirm, e, field, hidden, page, region, status
from .report import ts
from .settings import EVERY, TARGETS

HOST = "spellcheck=false autocapitalize=none autocomplete=off"


def select(name, label, options, value, error=None, help="", id=None):
    id = id or name
    bad = bool(error) and FIELD.get(error) == name
    by = " ".join(x for x in (f"{id}-info" if help else "", "galat" if bad else "") if x)
    return (f"<div class=field><label for={id}>{label}</label>" + (f"<span class='mut small' id={id}-info>{help}</span>" if help else "")
            + f"<select id={id} name={name}{f' aria-describedby={chr(39)}{by}{chr(39)}' if by else ''}>"
            + "".join(f"<option value='{e(v)}'{' selected' if str(v) == str(value) else ''}>{t}</option>" for v, t in options) + "</select></div>")


def hours(n):
    return _("{n} jam", n=n) if n > 1 else _("1 jam")


def span(seconds):
    return hours(seconds // 3600) if seconds % 3600 == 0 else _("{n} menit", n=seconds // 60)


def targets(now=None):
    return [(t, span(t) if t % 60 == 0 else f"{t} s") for t in sorted({*TARGETS, *([now] if now else [])})]


def picks(name, rows, chosen, kind="checkbox"):
    return "".join(f"<label class=pick><input type={kind} name={name} value='{e(v)}'{' checked' if v in chosen else ''}><span>{t}</span></label>" for v, t in rows)


def waiting(rows):
    """Perubahan yang sedang ditunda, masing-masing bisa dibatalkan."""
    if not rows:
        return ""
    return (f"<section class='card pad inv'><h2>{_('Menunggu 24 jam')}</h2>" + "".join(
        f"<div class=note><div>{status('bad', e(change_text(p) if p['client'] else change_text(p)[:1].upper() + change_text(p)[1:]))}<p>{_('Diminta {who}. Mulai berlaku {time}. Alasan: {why}', who=e(p['who']), time=ts(p['due']), why=e(p['reason']))}</p></div>"
        f"<form method=post action=/changes/cancel>{hidden(id=p['id'])}<button>{_('Batalkan')}<span class=sr> {e(change_text(p))}</span></button></form></div>" for p in rows) + "</section>")


def proof(error, why):
    """Tambahan untuk yang mengurangi perlindungan."""
    return (field("reason", _("Alasan, disimpan di catatan audit"), error, extra="required maxlength=200 autocomplete=off", id=why + "-reason")
            + confirm(error, why + "-confirm")
            + field("code", _("Kode 6 angka"), error, extra="required inputmode=numeric autocomplete=one-time-code maxlength=20", id=why + "-code"))


# ---------- klien

def client_new(d, f=None, people=(), error=None):
    f = {"name": "", "official": "", "engine": "files", "tables": "", "every": 6, "rto": 3600, "max_gb": 20, "max_age": ""} | (f or {})
    kinds = {"files": _("Folder saja, Linux atau Windows"), "postgres": _("Linux dengan PostgreSQL"), "mssql": _("Windows dengan SQL Server")}
    team = picks("people", [(p["email"], f"<b>{e(p['name'])}</b><span class='mut small'>{_(ROLES[p['role']][0])}, {e(p['email'])}</span>") for p in d["people"]], people)
    hint = "" if "mssql" in d["engines"] else _("SQL Server belum disiapkan di server ini, jadi belum bisa dipilih.")
    body = (f"{alert(error)}<p class=small><a href='/'>{_('Semua klien')}</a></p><h1>{_('Tambah klien')}</h1>"
            f"<p class=mut>{_('Klien mendapat kunci, akun, dan tempat simpan sendiri. Mesinnya lalu disambungkan dengan satu file.')}</p>"
            f"<form method=post action=/clients/new>{hidden()}<section class='card pad'><h2>{_('Klien')}</h2>"
            + field("official", _("Nama resmi"), error, _("Tampil di laporan."), value=f["official"], extra="maxlength=100 autocomplete=off")
            + field("name", _("ID pendek"), None if error == "name" else error, _("Huruf kecil, angka, dan tanda hubung. Tidak bisa diganti."), value=f["name"], extra=f"required maxlength=41 {HOST}")
            + f"</section><section class='card pad'><h2>{_('Mesin dan jadwal')}</h2>"
            + select("engine", _("Sistem"), [(k, kinds[k]) for k in d["engines"]], f["engine"], error, hint)
            + field("tables", _("Tabel yang wajib ada, khusus database"), error, _("Kosongkan untuk folder saja. Pisahkan dengan koma; barisnya dihitung di tiap uji pulih, misalnya customers, orders."), value=f["tables"], extra=HOST)
            + select("every", _("Backup tiap"), [(n, hours(n)) for n in EVERY], f["every"], error)
            + select("rto", _("Target waktu pulih"), targets(int(f["rto"]) if str(f["rto"]).isdecimal() else None), f["rto"], error)
            + field("max_gb", _("Batas penyimpanan, GB"), error, _("Kosongkan untuk tanpa batas."), value=f["max_gb"] or "", extra="inputmode=decimal autocomplete=off")
            + field("max_age", _("Dianggap terlambat setelah, jam"), error, _("Kosongkan untuk jarak backup ditambah 2 jam. Untuk laptop yang sering dimatikan, pakai 72 atau lebih."), value=f["max_age"], extra="inputmode=numeric autocomplete=off")
            + f"</section><section class='card pad'><h2>{_('Siapa yang boleh melihat klien ini')}</h2><p class=mut>{_('Pemilik selalu bisa. Orang lain tidak bisa sampai Anda menambahkannya.')}</p>"
            + (f"<fieldset><legend class=sr>{_('Orang')}</legend>{team}</fieldset>" if team else f"<p>{_('Belum ada teknisi atau auditor. Tambahkan lewat halaman Pengguna dan peran.')}</p>")
            + f"</section><section class='card pad'><h2>{_('Pastikan ini Anda')}</h2>{confirm(error)}<button class=pri>{_('Buat klien')}</button></section></form>")
    return page(_("Tambah klien"), body, error=bool(error))


def client_file(name, ticket, engine, new=True):
    linux, windows = f"sudo vrap-agent setup --enroll {name}.enroll", f".\\vrap-agent.exe setup --enroll {name}.enroll"
    db = _("NAMA_DATABASE")
    runs = {"mssql": [("Windows", f"{windows} --files D:\\Data --database {db}")],
            "postgres": [("Linux", f"{linux} --files /srv/data --dsn \"host=127.0.0.1 user=backup dbname={db}\"")]}.get(
        engine, [("Linux", f"{linux} --files /home/{_('NAMA')}/Documents --files /srv/data"), ("Windows", f"{windows} --files \"C:\\Users\\{_('NAMA')}\\Documents\" --files D:\\Data")])
    note = "" if engine in ("mssql", "postgres") else f"<p>{_('Ulangi --files untuk tiap folder. Di Windows, jalankan PowerShell sebagai Administrator.')}</p>"
    title = _("{name} siap disambungkan", name=e(name)) if new else _("Pendaftaran baru untuk {name}", name=e(name))
    old = "" if new else f"<p>{_('Sandi agent yang lama sudah tidak berlaku. Mesin lama berhenti mengirim backup sampai memakai file baru ini.')}</p>"
    return page(_("Sambungkan mesin"), f"<h1>{title}</h1><section class='card pad'><h2>{_('1. Unduh file pendaftaran')}</h2>{old}"
                f"<p>{_('File ini berisi kunci klien. Hanya bisa diunduh satu kali, dalam 15 menit. Kirim lewat jalur yang aman.')}</p>"
                f"<form method=post action=/clients/file>{hidden(ticket=ticket)}<button class=pri>{_('Unduh {file}', file=e(name) + '.enroll')}</button></form></section>"
                f"<section class='card pad'><h2>{_('2. Jalankan di mesin klien')}</h2><p>{_('Ganti dengan folder yang ingin di-backup:')}</p>{note}" + "".join(f"<p><b>{o}</b><br><code>{e(r)}</code></p>" for o, r in runs)
                + f"<p>{_('Sesudah berhasil, hapus file itu dari mesin klien.')}</p></section>"
                f"<section class='card pad'><h2>{_('3. Buat ulang recovery kit')}</h2><p>{_('Tanpa itu, kunci klien ini hilang bila server rusak:')} <code>sudo vrap-server recovery-kit --out vrap-kit.json</code></p></section>"
                f"<p><a class=btn href='/client/{e(name)}'>{_('Ke halaman klien')}</a></p>")


def client_edit(c, rows, f=None, error=None, form="", done=False):
    f, name = c | (f or {}), e(c["name"])
    bad = error if form != "renew" else None
    owner = WHO.get()["role"] == "owner"
    ask = bad in ("need_code", "code") or f.get("asked")
    extra = (f"<h3>{_('Mengurangi perlindungan')}</h3><p>{_('Masa simpan yang lebih pendek, atau alarm yang lebih lambat, baru berlaku setelah 24 jam. Pemilik diberi tahu sekarang, dan Anda bisa membatalkannya.')}</p>{hidden(asked='1')}{proof(bad, 'less')}"
             if ask else confirm(bad))
    body = (f"{alert(error)}" + (f"<p class=done role=status>{_('Pengaturan sudah disimpan.')}</p>" if done else "") + f"<p class=small><a href='/client/{name}'>{name}</a></p><h1>{_('Pengaturan {name}', name=name)}</h1>{waiting(rows)}"
            f"<form class='card pad' method=post action='/client/{name}/settings'>{hidden()}"
            + field("official", _("Nama resmi"), bad, _("Tampil di laporan."), value=f["official"], extra="maxlength=100 autocomplete=off")
            + select("rto", _("Target waktu pulih"), targets(c["rto"]), f["rto"], bad)
            + field("max_gb", _("Batas penyimpanan, GB"), bad, _("Terpakai {n} GB. Kosongkan untuk tanpa batas.", n=f"{c['used'] / 1e9:.1f}"), value=f["max_gb"] or "", extra="inputmode=decimal autocomplete=off")
            + field("daily", _("Simpan satu per hari selama, hari"), bad, _("Semua backup disimpan {n} hari pertama.", n=c["full"]), value=f["daily"], extra="required inputmode=numeric autocomplete=off")
            + field("monthly", _("Simpan satu per bulan selama, hari"), bad, value=f["monthly"], extra="required inputmode=numeric autocomplete=off")
            + field("max_age", _("Dianggap terlambat setelah, jam"), bad, _("Backup tiap {n} jam. Untuk laptop yang sering dimatikan, pakai 72 atau lebih.", n=c["every"]), value=f["max_age"], extra="required inputmode=numeric autocomplete=off")
            + f"{extra}<button class=pri>{_('Minta perubahan ini') if ask else _('Simpan')}</button></form>"
            f"<section class='card pad'><h2>{_('Apa yang di-backup')}</h2><p>{_('Folder, database, dan jadwal dipilih di mesin klien, bukan di sini. Jadi server yang dibobol tidak bisa mengambil folder lain.')}</p></section>")
    if owner:
        body += (f"<form class='card pad' method=post action='/client/{name}/renew'>{hidden()}<h2>{_('Pendaftaran baru')}</h2><p>{_('Untuk mesin pengganti, atau bila file pendaftaran bocor. Sandi agent yang lama langsung tidak berlaku; backup yang ada tetap aman.')}</p>"
                 f"{confirm(error if form == 'renew' else None, 'renew-confirm')}<button>{_('Buat pendaftaran baru')}</button></form>")
    return page(_("Pengaturan {name}", name=c["name"]), body, error=bool(error))


def accept(c, error=None):
    """Hanya untuk backup terbaru yang ditandai mencurigakan."""
    last = c["reports"][-1]
    return (f"<section class='card pad'><details{' open' if error else ''}><summary>{_('Perubahan ini memang disengaja?')}</summary>"
            f"<p>{_('Misalnya Anda baru saja merapikan atau memindahkan banyak file. Pastikan dulu isinya, karena backup ini akan dianggap bersih dan menjadi pembanding berikutnya.')}</p>"
            f"<p>{_('Alasan Anda ikut tertulis di laporan. Titik bersih yang lama tetap disimpan.')}</p>"
            f"<form method=post action='/client/{e(c['name'])}/accept'>{hidden(id=last['id'])}{proof(error, 'accept')}<button>{_('Anggap backup {id} bersih', id=e(last['id']))}</button></form></details></section>")


# ---------- notifikasi

def notifications(d, f=None, error=None, form="", failed="", chats=None, done=""):
    f, tg, em = f or {}, d["telegram"], d["email"]
    mine = lambda name: error if form == name else None
    state = lambda x: status("bad", _("Gagal mengirim")) if x["failing"] else status("ok", _("Menyala")) if x["on"] else status("off", _("Belum disiapkan"))
    top = f"<p class=done role=status>{_('Pesan tes terkirim dan pengaturan disimpan. Pastikan pesannya benar-benar sampai, periksa juga folder spam.')}</p>" if done else ""
    if failed:
        top = (f"<div class=alert role=alert tabindex=-1 autofocus id=galat><b>{_('Pesan tes tidak terkirim, jadi tidak ada yang disimpan')}</b><p>{_('Jawaban dari server:')} {e(failed)}</p></div>")
    off = lambda name: "" if not d[name]["on"] or any(p["args"]["channel"] == name for p in d["pending"]) else (
        f"<details{' open' if form == 'off-' + name else ''}><summary>{_('Matikan {channel}', channel=CHANNELS[name])}</summary><form method=post action=/notifications/off>{hidden(channel=name)}"
        f"<p>{_('Ini mengurangi perlindungan, jadi baru berlaku setelah 24 jam. Peringatan dikirim sekarang, dan Anda bisa membatalkannya.')}</p>{proof(mine('off-' + name), 'off-' + name)}<button class=danger>{_('Minta dimatikan')}</button></form></details>")
    if chats is not None:
        pick = (f"<fieldset id=chat><legend>{_('Kirim ke obrolan ini')}</legend>{picks('chat', [(k, e(v) + f' <span class={chr(34)}mut small{chr(34)}>{e(k)}</span>') for k, v in chats.items()], [next(iter(chats), None)], 'radio')}</fieldset>"
                if chats else f"<p class=alert role=alert>{_('Bot itu belum menerima pesan. Buka bot Anda di Telegram, kirim pesan apa saja, lalu tekan tombol di bawah lagi.')}</p>")
    else:
        pick = field("chat", _("ID obrolan"), mine("telegram"), _("Boleh dikosongkan: kirim satu pesan ke bot Anda, lalu VRAP menampilkan obrolannya."), value=f.get("chat", tg["chat"]) if form in ("", "telegram") else tg["chat"], extra=HOST)
    v = lambda k: f.get(k, em[k]) if form == "email" else em[k]
    language = lambda id: select("language", _("Bahasa pesan"), [("en", "English"), ("id", "Bahasa Indonesia")], d["language"], id=id)
    body = (f"{alert(error) if not failed else ''}{top}<h1>{_('Notifikasi')}</h1><p class=mut>{_('Pengaturan hanya disimpan setelah pesan tes terkirim.')}</p>{waiting(d['pending'])}"
            f"<section class='card pad'><div class=head><h2>Telegram</h2>{state(tg)}</div><form method=post action=/notifications/telegram>{hidden()}"
            + (hidden(draft="1") if chats is not None else field("bot", _("Token bot"), mine("telegram"), _("Sudah tersimpan. Isi hanya untuk menggantinya.") if tg["on"] else _("Dari BotFather di Telegram."), "password", extra="autocomplete=off"))
            + pick + language("tg-language") + confirm(mine("telegram"), "tg-confirm") + f"<button class=pri>{_('Kirim tes dan simpan')}</button></form>{off('telegram')}</section>"
            f"<section class='card pad'><div class=head><h2>Email (SMTP)</h2>{state(em)}</div><form method=post action=/notifications/email>{hidden()}"
            + field("host", _("Server email"), mine("email"), _("Contoh: smtp.example.com"), value=v("host"), extra=f"required {HOST}")
            + select("port", _("Port"), [("587", "587, STARTTLS"), ("465", "465, TLS")] + ([(v("port"), e(v("port")))] if str(v("port")) not in ("587", "465") else []), v("port"), mine("email"))
            + field("user", _("Nama pengguna"), mine("email"), value=v("user"), extra=HOST)
            + field("password", _("Sandi email"), mine("email"), (_("Sudah tersimpan. Isi hanya untuk menggantinya.") + " " if em["saved"] else "") + _("Gmail dan Outlook butuh sandi aplikasi."), "password", extra="autocomplete=off")
            + field("from", _("Dikirim dari"), mine("email"), value=v("from"), extra=f"required {HOST} inputmode=email")
            + field("to", _("Dikirim ke"), mine("email"), _("Pisahkan dengan koma bila lebih dari satu."), value=v("to"), extra=f"required {HOST}")
            + language("em-language") + confirm(mine("email"), "em-confirm") + f"<button class=pri>{_('Kirim tes dan simpan')}</button></form>{off('email')}</section>")
    if d["personal"]:
        body += f"<section class='card pad'>{status('bad', _('Email gagal terkirim ke'))}<p>{e(', '.join(d['personal']))}</p></section>"
    yes, no = (lambda t: f"<td>{t}</td>"), f"<td class=mut>{_('Tidak')}</td>"
    every, some, own = yes(_("Semua klien")), yes(_("Yang ditugaskan")), yes(_("Perusahaannya"))
    rows = ((_("Tanda ransomware"), every + some + own), (_("Uji pulih gagal"), every + some + no), (_("Backup berhenti datang"), every + some + own), (_("Batas penyimpanan"), every + some + no),
            (_("Salinan kedua tertinggal"), yes(_("Ya")) + no + no), (_("Permintaan mengurangi perlindungan"), yes(_("Ya")) + no + no))
    body += (f"<section class=card><h2 class=pad>{_('Siapa diberi tahu tentang apa')}</h2><p class='mut small under'>{_('Pemilik memakai tujuan di atas. Orang lain hanya diberi tahu bila Anda menyalakannya di halaman Pengguna dan peran, lewat email.')}</p>"
             + region(_("Siapa diberi tahu tentang apa"), "<table><thead><tr>" + "".join(f"<th scope=col>{t}</th>" for t in (_("Kejadian"), _("Pemilik"), _("Teknisi atau auditor"), _("Pengguna klien"))) + "</tr></thead><tbody>"
                      + "".join(f"<tr><th scope=row>{a}</th>{b}</tr>" for a, b in rows) + "</tbody></table>") + "</section>")
    return page(_("Notifikasi"), body, error=bool(error or failed))


# ---------- laporan

def reports(d, f=None, error=None, done=False):
    b = (d.get("brand") or {}) | (f or {})
    names = (d.get("brand") or {}).get("clients", {})
    rows = "".join(f"<tr><th scope=row>{e(names.get(c['name']) or c['name'])}" + (f"<br><span class='mut small'>{e(c['name'])}</span>" if names.get(c["name"]) else "") + "</th><td class=num>"
                   + (f"{ts(c['reports'][-1]['tested_at'])}</td><td><a class=btn href='/client/{e(c['name'])}/report'>{_('Unduh')}<span class=sr> {e(c['name'])}</span></a>" if c["reports"] else f"{_('belum ada uji')}</td><td>") + "</td></tr>"
                   for c in d["clients"])
    body = (f"{alert(error)}" + (f"<p class=done role=status>{_('Pengaturan sudah disimpan.')}</p>" if done else "") + f"<h1>{_('Laporan')}</h1><p class=mut>{_('Bukti untuk klien: apa yang dipulihkan, kapan diuji, dan apa yang ditemukan. Bisa dicetak atau disimpan sebagai PDF.')}</p><section class=card>"
            + (region(_("Laporan"), f"<table><thead><tr><th scope=col>{_('Klien')}</th><th scope=col>{_('Uji terakhir')}</th><th scope=col><span class=sr>{_('Tindakan')}</span></th></tr></thead><tbody>{rows}</tbody></table>") if rows else f"<p class=pad>{_('Belum ada klien.')}</p>") + "</section>")
    if WHO.get()["role"] == "owner":
        body += (f"<form class='card pad' method=post action=/reports>{hidden()}<h2>{_('Identitas di laporan')}</h2>"
                 + field("name", _("Nama perusahaan Anda"), None, value=b.get("name", ""), extra="maxlength=100 autocomplete=organization")
                 + field("contact", _("Kontak"), error, _("Misalnya alamat email atau nomor telepon."), value=b.get("contact", ""), extra="maxlength=100 autocomplete=off")
                 + field("timezone", _("Zona waktu"), error, _("Contoh: Asia/Singapore"), value=b.get("timezone", "UTC"), extra=f"required list=zones {HOST}")
                 + "<datalist id=zones>" + "".join(f"<option value='{z}'>" for z in ("Asia/Singapore", "Asia/Jakarta", "Asia/Kuala_Lumpur", "Asia/Bangkok", "Asia/Ho_Chi_Minh", "Asia/Manila", "Asia/Hong_Kong", "Australia/Sydney", "UTC")) + "</datalist>"
                 + confirm(error) + f"<button class=pri>{_('Simpan')}</button></form>")
    return page(_("Laporan"), body, error=bool(error))
