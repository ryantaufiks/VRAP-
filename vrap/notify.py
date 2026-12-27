"""Peringatan lewat email dan Telegram. Isi pesan sengaja tanpa nama file dan isi data klien."""
import json, re, smtplib, ssl, time, urllib.error, urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .i18n import LANGS, _, lang
from .report import ts

TELEGRAM = "https://api.telegram.org"
HOUR = 3600
REMIND = 24 * HOUR       # masalah yang belum selesai diingatkan tiap hari
ALIVE = 7 * 24 * HOUR    # tanpa kabar selama ini, kirim tanda bahwa VRAP masih bekerja
KEYS = {"smtp_host", "smtp_port", "smtp_user", "smtp_password", "mail_from", "mail_to", "telegram_token", "telegram_chat", "language"}


class NotifyError(Exception):
    pass


def parse(text):
    """Baca baris nama=nilai. Per baris, karena sandi aplikasi email sering mengandung spasi."""
    conf = {}
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            k, eq, v = line.partition("=")
            if not eq or k.strip() not in KEYS:
                raise NotifyError(f"unknown line: {k.strip()[:30]!r}")
            conf[k.strip()] = v.strip()
    return check({k: v for k, v in conf.items() if v})


def check(conf):
    if any(k.startswith(("smtp", "mail")) for k in conf):
        if missing := [k for k in ("smtp_host", "mail_from", "mail_to") if k not in conf]:
            raise NotifyError(f"incomplete email settings: {', '.join(missing)}")
        if ("smtp_user" in conf) != ("smtp_password" in conf):
            raise NotifyError("smtp_user and smtp_password must be set together")
        if not conf.setdefault("smtp_port", "587").isdigit():
            raise NotifyError("smtp_port must be a number")
    if "telegram_chat" in conf and "telegram_token" not in conf:
        raise NotifyError("telegram_token is not set")
    if "telegram_token" in conf and not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", conf["telegram_token"]):
        raise NotifyError("telegram_token is not valid")
    if conf.get("language", "en") not in LANGS:
        raise NotifyError(f"language must be one of: {', '.join(LANGS)}")
    if not channels(conf):
        raise NotifyError("the settings file has no email or Telegram settings")
    return conf


def channels(conf):
    return [n for n, k in (("email", "smtp_host"), ("telegram", "telegram_token")) if k in conf]


def telegram(conf, method, **body):
    req = urllib.request.Request(f"{TELEGRAM}/bot{conf['telegram_token']}/{method}", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)["result"]
    except urllib.error.HTTPError as e:
        try:
            why = json.load(e)["description"]
        except (ValueError, KeyError, TypeError):
            why = e.reason
        raise NotifyError(f"Telegram refused: {why}") from None
    except (OSError, ValueError, KeyError) as e:
        raise NotifyError(f"cannot reach Telegram: {e}") from None


def telegram_chats(conf):
    """Chat yang baru mengirim pesan ke bot, supaya pengguna tidak perlu mencari ID-nya sendiri."""
    found = {}
    for u in telegram(conf, "getUpdates"):
        chat = (u.get("message") or u.get("my_chat_member") or u.get("channel_post") or {}).get("chat")
        if chat:
            found[chat["id"]] = chat.get("title") or chat.get("username") or chat.get("first_name") or "-"
    return found


def email(conf, subject, body):
    port, tls = int(conf["smtp_port"]), ssl.create_default_context()
    try:
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = conf["mail_from"], conf["mail_to"], subject
        m["Date"], m["Message-ID"] = formatdate(), make_msgid(domain="vrap.invalid")
        m.set_content(body)
        # Selalu terenkripsi: 465 langsung TLS, port lain wajib STARTTLS.
        with (smtplib.SMTP_SSL(conf["smtp_host"], port, timeout=20, context=tls) if port == 465
              else smtplib.SMTP(conf["smtp_host"], port, timeout=20)) as s:
            if port != 465:
                s.starttls(context=tls)
            if "smtp_user" in conf:
                s.login(conf["smtp_user"], conf["smtp_password"])
            if refused := s.send_message(m):
                raise NotifyError(f"some email recipients were refused: {', '.join(refused)}")
    except (OSError, smtplib.SMTPException, ValueError) as e:
        raise NotifyError(f"email could not be sent: {e}") from None


def send(conf, channel, subject, body):
    if channel == "email":
        email(conf, subject, body)
    else:
        telegram(conf, "sendMessage", chat_id=conf["telegram_chat"], text=f"{subject}\n\n{body}"[:4000],
                 link_preview_options={"is_disabled": True})


CHANNELS = {"email": "Email", "telegram": "Telegram"}


def change_text(p):
    """Satu kalimat untuk perubahan yang sedang ditunda; dipakai juga di dashboard."""
    if p["what"] == "notify_off":
        return _("notifikasi {channel} dimatikan", channel=CHANNELS[p["args"]["channel"]])
    if p["what"] == "max_age":
        return _("{name} baru dianggap terlambat setelah {n} jam tanpa backup", name=p["client"], n=p["args"]["hours"])
    return _("{name} menyimpan backup harian {a} hari dan bulanan {b} hari", name=p["client"], a=p["args"]["keep"][1], b=p["args"]["keep"][2])


def concerns(person, key):
    """Orang selain Pemilik hanya dikabari tentang klien yang ditugaskan kepadanya."""
    name, colon, topic = key.partition(":")
    if not colon or name not in person["clients"]:
        return False
    return topic in ("uji|curiga", "datang|terlambat") if person["role"] == "client" else topic.split("|")[0] in ("uji", "datang", "belum-diuji", "batas")


def conditions(d):
    """Semua masalah saat ini: kunci "topik|jenis" -> (tenggang detik, mendesak, pesan, pesan saat selesai)."""
    out = {}
    for c in d["clients"]:
        n, last = c["name"], c["reports"][-1]["verdict"] if c["reports"] else None
        clean = _("Titik pulih bersih: {id} ({time}).", id=c["clean"]["id"], time=ts(c["clean"]["backup_time"])) if c["clean"] else _("Belum ada titik pulih bersih.")
        # Dilihat dari hasil uji terakhir, bukan dari status: klien yang diserang lalu berhenti mengirim backup tetap berbahaya.
        if last == "CURIGA":
            out[f"{n}:uji|curiga"] = (0, True, n + _(": backup terakhir menunjukkan tanda ransomware. Periksa server klien sekarang. ") + clean,
                                  n + _(": backup terbaru tidak lagi mencurigakan."))
        elif last == "GAGAL":
            out[f"{n}:uji|gagal"] = (0, True, n + _(": backup terakhir GAGAL dipulihkan saat diuji. ") + clean, n + _(": backup terbaru tidak lagi gagal diuji."))
        if c["state"] == "TERLAMBAT":
            out[f"{n}:datang|terlambat"] = (0, True, n + _(": backup berhenti datang. Terakhir {time}. ", time=ts(c["last_backup"])) + clean, n + _(": backup datang lagi."))
        elif c["state"] == "BELUM ADA BACKUP":
            out[f"{n}:datang|kosong"] = (c["max_age_hours"] * HOUR, True, n + _(": sudah terdaftar tetapi belum pernah mengirim backup."),
                                  n + _(": backup pertama sudah diterima."))
        elif c["state"] == "BELUM DIUJI":  # normal selama beberapa jam; lebih lama berarti lab bermasalah
            out[f"{n}:belum-diuji"] = (6 * HOUR, True, n + _(": backup terbaru belum juga diuji pulih. Periksa: vrap-server doctor"),
                                       n + _(": backup terbaru sudah diuji."))
        if c.get("full"):
            out[f"{n}:batas|penuh"] = (0, True, n + _(": batas penyimpanan {gb} GB tercapai, backup baru ditolak. Periksa apakah pertumbuhannya wajar, "
                                                      "lalu naikkan dengan: vrap-server limit {name} --max-gb ANGKA", gb=c["max_gb"], name=n),
                                       n + _(": penyimpanan kembali di bawah batas."))
        elif c.get("max_gb") and (c["size"] or 0) > .8 * c["max_gb"] * 1e9:
            out[f"{n}:batas|hampir"] = (0, False, n + _(": penyimpanan sudah lebih dari 80% dari batas {gb} GB.", gb=c["max_gb"]), n + _(": penyimpanan kembali di bawah 80%."))
        if c["copy"] == "TERTINGGAL":  # sudah memperhitungkan tenggang 3 jam
            out[f"{n}:salinan"] = (0, False, n + _(": salinan kedua tertinggal lebih dari 3 jam."), n + _(": salinan kedua sudah lengkap."))
    free = d["disk"]["free"] / d["disk"]["total"]
    if free < .15:
        out["disk|kritis" if free < .05 else "disk|rendah"] = (
            0, free < .05, _("Ruang server tersisa {pct}. Backup berhenti jika disk penuh.", pct=f"{free:.0%}"), _("Ruang server sudah cukup lagi."))
    for p in d.get("pending", []):
        out[f"change-{p['id']}"] = (0, True, _("{who} meminta perubahan yang mengurangi perlindungan: {what}. Mulai berlaku {time}. Bila Anda tidak mengenalinya, "
                                               "batalkan di dashboard sekarang.", who=p["who"], what=change_text(p), time=ts(p["due"])), _("Permintaan perubahan tadi sudah diterapkan atau dibatalkan."))
    if d["clients"] and not d["kit_ok"]:
        out["kit"] = (24 * HOUR, False, _("Recovery kit belum dibuat atau sudah usang."), _("Recovery kit sudah diperbarui."))
    return out


def test(conf, channel, host):
    token = lang.set(conf.get("language", "en"))
    try:
        send(conf, channel, _("[VRAP] Tes notifikasi dari {host}", host=host), _("Jika pesan ini sampai, notifikasi VRAP sudah bekerja."))
    finally:
        lang.reset(token)


def changed(conf, channel, host, who):
    """Kabar terakhir ke tujuan lama, supaya peringatan tidak bisa dialihkan diam-diam."""
    token = lang.set(conf.get("language", "en"))
    try:
        send(conf, channel, _("[VRAP] Tujuan notifikasi diganti di {host}", host=host),
             _("{who} mengganti pengaturan notifikasi ini. Peringatan berikutnya mungkin tidak dikirim ke sini lagi. Bila Anda tidak mengenalinya, periksa catatan audit di dashboard.", who=who))
    finally:
        lang.reset(token)


def run(conf, d, state, host, now=None, people=()):
    token = lang.set(conf.get("language", "en"))
    try:
        return deliver(conf, d, state, host, now, people)
    finally:
        lang.reset(token)


def deliver(conf, d, state, host, now, people=()):
    """Kirim yang perlu dikirim dan perbarui state. Tiap saluran dicatat terpisah, jadi yang gagal dicoba lagi."""
    now = state["run"] = now or time.time()
    cur, seen = conditions(d), state.setdefault("seen", {})
    for k in [k for k in seen if k not in cur]:
        del seen[k]
    for k in cur:
        seen.setdefault(k, now)
    active = {k: v for k, v in cur.items() if now - seen[k] >= v[0]}
    errors = {}
    chans = state.setdefault("channels", {})
    targets = [(n, n, conf, None) for n in channels(conf)]
    if "smtp_host" in conf:
        targets += [("email:" + p["email"], "email", conf | {"mail_to": p["email"]}, p) for p in people]
    for name in [n for n in chans if n not in [t[0] for t in targets]]:
        del chans[name]
    everything = active
    for name, how, conf, person in targets:
        active = {k: v for k, v in everything.items() if person is None or concerns(person, k)}
        ch = chans.setdefault(name, {"sent": {}, "last": now})
        sent = ch["sent"]
        new = [k for k in active if k not in sent]
        done = [k for k in sent if k not in active]
        # CURIGA yang berubah menjadi GAGAL bukan kabar baik, jadi tidak dilaporkan sebagai selesai.
        good = [k for k in done if k.split("|")[0] not in {a.split("|")[0] for a in active}]
        remind = any(now - sent[k]["time"] >= REMIND for k in active if k in sent)
        if not (new or done or remind or person is None and now - ch["last"] >= ALIVE):
            ch.pop("error", None)
            continue
        old = [k for k in active if k not in new] if remind or new else []
        parts = [(t, ls) for t, ls in ((_("MASALAH BARU"), [active[k][2] for k in new]), (_("BELUM SELESAI"), [active[k][2] for k in old]),
                                       (_("SUDAH SELESAI"), [sent[k]["done"] for k in good])) if ls]
        body = "\n\n".join(t + "\n" + "\n".join(f"- {x}" for x in ls) for t, ls in parts)
        if new or old:
            urgent = any(active[k][1] for k in new + old)
            subject = "[VRAP] " + (_("PENTING: ") if urgent else "") + _("{n} masalah di {host}", n=len(active), host=host)
        elif done:
            subject = "[VRAP] " + (_("Sebagian masalah selesai di {host}", host=host) if active else _("Semua masalah selesai di {host}", host=host))
        else:
            subject, body = _("[VRAP] Kabar mingguan dari {host}", host=host), _("VRAP masih bekerja. {n} klien terdaftar, tidak ada masalah.", n=len(d["clients"]))
        try:
            send(conf, how, subject, body + "\n\n" + _("Rincian ada di dashboard VRAP."))
        except NotifyError as e:
            errors[name] = str(e)
            ch["error"] = ch.get("error") or now
            continue
        ch.pop("error", None)
        ch["last"] = now
        ch["sent"] = {k: {"time": now if new or remind else sent[k]["time"], "done": active[k][3]} for k in active}
    return errors


def health(conf, state, now):
    """TIDAK ADA, OK, atau GAGAL: pengirim yang diam-diam mati harus terlihat di dashboard."""
    if not conf:
        return "TIDAK ADA"
    if now - state.get("run", 0) > HOUR or any(now - c.get("error", now) > HOUR for n, c in state.get("channels", {}).items() if ":" not in n):
        return "GAGAL"
    return "OK"
