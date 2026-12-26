"""Peringatan lewat email dan Telegram. Isi pesan sengaja tanpa nama file dan isi data klien."""
import json, re, smtplib, ssl, time, urllib.error, urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .report import ts

TELEGRAM = "https://api.telegram.org"
HOUR = 3600
REMIND = 24 * HOUR       # masalah yang belum selesai diingatkan tiap hari
ALIVE = 7 * 24 * HOUR    # tanpa kabar selama ini, kirim tanda bahwa RAP masih bekerja
KEYS = {"smtp_host", "smtp_port", "smtp_user", "smtp_password", "mail_from", "mail_to", "telegram_token", "telegram_chat"}


class NotifyError(Exception):
    pass


def parse(text):
    """Baca baris nama=nilai. Per baris, karena sandi aplikasi email sering mengandung spasi."""
    conf = {}
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            k, eq, v = line.partition("=")
            if not eq or k.strip() not in KEYS:
                raise NotifyError(f"baris tidak dikenal: {k.strip()[:30]!r}")
            conf[k.strip()] = v.strip()
    conf = {k: v for k, v in conf.items() if v}
    if any(k.startswith(("smtp", "mail")) for k in conf):
        if missing := [k for k in ("smtp_host", "mail_from", "mail_to") if k not in conf]:
            raise NotifyError(f"pengaturan email belum lengkap: {', '.join(missing)}")
        if ("smtp_user" in conf) != ("smtp_password" in conf):
            raise NotifyError("smtp_user dan smtp_password harus diisi berdua")
        if not conf.setdefault("smtp_port", "587").isdigit():
            raise NotifyError("smtp_port harus angka")
    if "telegram_chat" in conf and "telegram_token" not in conf:
        raise NotifyError("telegram_token belum diisi")
    if "telegram_token" in conf and not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", conf["telegram_token"]):
        raise NotifyError("telegram_token tidak valid")
    if not conf:
        raise NotifyError("file pengaturan kosong")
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
        raise NotifyError(f"Telegram menolak: {why}") from None
    except (OSError, ValueError, KeyError) as e:
        raise NotifyError(f"Telegram tidak bisa dihubungi: {e}") from None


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
        m["Date"], m["Message-ID"] = formatdate(), make_msgid(domain="rap.invalid")
        m.set_content(body)
        # Selalu terenkripsi: 465 langsung TLS, port lain wajib STARTTLS.
        with (smtplib.SMTP_SSL(conf["smtp_host"], port, timeout=20, context=tls) if port == 465
              else smtplib.SMTP(conf["smtp_host"], port, timeout=20)) as s:
            if port != 465:
                s.starttls(context=tls)
            if "smtp_user" in conf:
                s.login(conf["smtp_user"], conf["smtp_password"])
            if refused := s.send_message(m):
                raise NotifyError(f"sebagian penerima email ditolak: {', '.join(refused)}")
    except (OSError, smtplib.SMTPException, ValueError) as e:
        raise NotifyError(f"email gagal dikirim: {e}") from None


def send(conf, channel, subject, body):
    if channel == "email":
        email(conf, subject, body)
    else:
        telegram(conf, "sendMessage", chat_id=conf["telegram_chat"], text=f"{subject}\n\n{body}"[:4000],
                 link_preview_options={"is_disabled": True})


def conditions(d):
    """Semua masalah saat ini: kunci "topik|jenis" -> (tenggang detik, mendesak, pesan, pesan saat selesai)."""
    out = {}
    for c in d["clients"]:
        n, last = c["name"], c["reports"][-1]["verdict"] if c["reports"] else None
        clean = f"Titik pulih bersih: {c['clean']['id']} ({ts(c['clean']['backup_time'])})." if c["clean"] else "Belum ada titik pulih bersih."
        # Dilihat dari hasil uji terakhir, bukan dari status: klien yang diserang lalu berhenti mengirim backup tetap berbahaya.
        if last == "CURIGA":
            out[f"{n}:uji|curiga"] = (0, True, f"{n}: backup terakhir menunjukkan tanda ransomware. Periksa server klien sekarang. {clean}",
                                  f"{n}: backup terbaru tidak lagi mencurigakan.")
        elif last == "GAGAL":
            out[f"{n}:uji|gagal"] = (0, True, f"{n}: backup terakhir GAGAL dipulihkan saat diuji. {clean}", f"{n}: backup terbaru tidak lagi gagal diuji.")
        if c["state"] == "TERLAMBAT":
            out[f"{n}:datang|terlambat"] = (0, True, f"{n}: backup berhenti datang. Terakhir {ts(c['last_backup'])}. {clean}", f"{n}: backup datang lagi.")
        elif c["state"] == "BELUM ADA BACKUP":
            out[f"{n}:datang|kosong"] = (c["max_age_hours"] * HOUR, True, f"{n}: sudah terdaftar tetapi belum pernah mengirim backup.",
                                  f"{n}: backup pertama sudah diterima.")
        elif c["state"] == "BELUM DIUJI":  # normal selama beberapa jam; lebih lama berarti lab bermasalah
            out[f"{n}:belum-diuji"] = (6 * HOUR, True, f"{n}: backup terbaru belum juga diuji pulih. Periksa: rap-server doctor",
                                       f"{n}: backup terbaru sudah diuji.")
        if c.get("full"):
            out[f"{n}:batas|penuh"] = (0, True, f"{n}: batas penyimpanan {c['max_gb']} GB tercapai, backup baru ditolak. Periksa apakah pertumbuhannya wajar, "
                                       f"lalu naikkan dengan: rap-server limit {n} --max-gb ANGKA", f"{n}: penyimpanan kembali di bawah batas.")
        elif c.get("max_gb") and (c["size"] or 0) > .8 * c["max_gb"] * 1e9:
            out[f"{n}:batas|hampir"] = (0, False, f"{n}: penyimpanan sudah lebih dari 80% dari batas {c['max_gb']} GB.", f"{n}: penyimpanan kembali di bawah 80%.")
        if c["copy"] == "TERTINGGAL":  # sudah memperhitungkan tenggang 3 jam
            out[f"{n}:salinan"] = (0, False, f"{n}: salinan kedua tertinggal lebih dari 3 jam.", f"{n}: salinan kedua sudah lengkap.")
    free = d["disk"]["free"] / d["disk"]["total"]
    if free < .15:
        out["disk|kritis" if free < .05 else "disk|rendah"] = (
            0, free < .05, f"Ruang server tersisa {free:.0%}. Backup berhenti jika disk penuh.", "Ruang server sudah cukup lagi.")
    if d["clients"] and not d["kit_ok"]:
        out["kit"] = (24 * HOUR, False, "Recovery kit belum dibuat atau sudah usang.", "Recovery kit sudah diperbarui.")
    return out


def run(conf, d, state, host, now=None):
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
    for name in [n for n in chans if n not in channels(conf)]:
        del chans[name]
    for name in channels(conf):
        ch = chans.setdefault(name, {"sent": {}, "last": now})
        sent = ch["sent"]
        new = [k for k in active if k not in sent]
        done = [k for k in sent if k not in active]
        # CURIGA yang berubah menjadi GAGAL bukan kabar baik, jadi tidak dilaporkan sebagai selesai.
        good = [k for k in done if k.split("|")[0] not in {a.split("|")[0] for a in active}]
        remind = any(now - sent[k]["time"] >= REMIND for k in active if k in sent)
        if not (new or done or remind or now - ch["last"] >= ALIVE):
            ch.pop("error", None)
            continue
        old = [k for k in active if k not in new] if remind or new else []
        parts = [(t, ls) for t, ls in (("MASALAH BARU", [active[k][2] for k in new]), ("BELUM SELESAI", [active[k][2] for k in old]),
                                       ("SUDAH SELESAI", [sent[k]["done"] for k in good])) if ls]
        body = "\n\n".join(t + "\n" + "\n".join(f"- {x}" for x in ls) for t, ls in parts)
        if new or old:
            urgent = any(active[k][1] for k in new + old)
            subject = f"[RAP] {'PENTING: ' if urgent else ''}{len(active)} masalah di {host}"
        elif done:
            subject = f"[RAP] {'Sebagian masalah selesai' if active else 'Semua masalah selesai'} di {host}"
        else:
            subject, body = f"[RAP] Kabar mingguan dari {host}", f"RAP masih bekerja. {len(d['clients'])} klien terdaftar, tidak ada masalah."
        try:
            send(conf, name, subject, body + "\n\nRincian ada di dashboard RAP.")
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
    if now - state.get("run", 0) > HOUR or any(now - c.get("error", now) > HOUR for c in state.get("channels", {}).values()):
        return "GAGAL"
    return "OK"
