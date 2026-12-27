"""Pengaturan dari dashboard: pemeriksaan isian, dan perubahan yang mengurangi perlindungan (ditunda 24 jam)."""
import json, re, secrets, time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .accounts import Refused
from .util import lock, write_json

DELAY = 24 * 3600
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
EVERY, TARGETS = (1, 2, 6, 12, 24), (900, 3600, 4 * 3600, 8 * 3600, 24 * 3600)


class Pending:
    """Perubahan yang menunggu 24 jam, supaya pembajak akun tidak bisa langsung mematikan peringatan atau memperpendek masa simpan."""

    def __init__(self, state):
        self.path = Path(state) / "pending.json"

    def all(self):
        return json.loads(self.path.read_text()) if self.path.exists() else []

    def change(self, fn):
        with lock(self.path.with_suffix(".lock"), wait=True):
            rows = self.all()
            new = fn(rows)
            if new != rows:
                write_json(self.path, new)
            return rows, new

    def add(self, what, args, who, reason, now, client=""):
        row = {"id": secrets.token_hex(6), "what": what, "client": client, "args": args, "who": who, "reason": reason, "asked": now, "due": now + DELAY}
        self.change(lambda rows: [r for r in rows if (r["what"], r["client"], r["args"].get("channel")) != (what, client, args.get("channel"))] + [row])
        return row

    def cancel(self, id, client=None):
        """client: hanya batalkan bila milik salah satu klien ini; None berarti semuanya boleh."""
        old, new = self.change(lambda rows: [r for r in rows if r["id"] != id or client is not None and r["client"] not in client])
        gone = [r for r in old if r not in new]
        if not gone:
            raise Refused("missing")
        return gone[0]

    def due(self, now):
        old, new = self.change(lambda rows: [r for r in rows if r["due"] > now])
        return [r for r in old if r not in new]


def describe(row):
    """Untuk catatan audit, singkat dan selalu bahasa Inggris."""
    a = row["args"]
    return {"notify_off": lambda: f"{a['channel']} off", "keep": lambda: "keep " + ",".join(map(str, a["keep"])), "max_age": lambda: f"overdue after {a['hours']} h"}[row["what"]]()


def line(v, limit=100, need=False, why="text"):
    v = str(v or "").strip()
    if len(v) > limit or not v.isprintable() or need and not v:
        raise Refused(why)
    return v


def whole(v, low, high, why):
    try:
        v = int(str(v).strip())
    except ValueError:
        raise Refused(why) from None
    if not low <= v <= high:
        raise Refused(why)
    return v


def gigabytes(v):
    """Kosong berarti tanpa batas."""
    v = str(v or "").strip().replace(",", ".")
    if not v:
        return None
    if not re.fullmatch(r"\d{1,6}(\.\d{1,3})?", v) or float(v) <= 0:
        raise Refused("max_gb")
    v = float(v)
    return int(v) if v == int(v) else v


def tables(v, need=True):
    out = list(dict.fromkeys(t.strip() for t in re.split(r"[,\n]", str(v or "")) if t.strip()))
    if need and not out or len(out) > 100 or any(len(t) > 128 or not t.isprintable() for t in out):
        raise Refused("tables")
    return out


def timezone(v):
    v = line(v, 60, why="timezone") or "UTC"
    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise Refused("timezone") from None
    return v


def keep(daily, monthly, full):
    daily = whole(daily, full, 3650, "keep")
    return [full, daily, whole(monthly, daily, 3650, "keep")]


# ---------- notifikasi

EMAIL_KEYS = ("smtp_host", "smtp_port", "smtp_user", "smtp_password", "mail_from", "mail_to")
PARTS = {"telegram": ("telegram_token", "telegram_chat"), "email": EMAIL_KEYS}


def merge(conf, channel, form):
    """Pengaturan baru untuk satu saluran. Rahasia yang dikosongkan berarti tetap memakai yang tersimpan."""
    old = conf or {}
    rest = {k: v for k, v in old.items() if k not in PARTS[channel]}
    if channel == "telegram":
        token = line(form.get("bot"), 200, why="token") or old.get("telegram_token", "")
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
            raise Refused("token")
        chat = line(form.get("chat"), 64, why="chat")
        if chat and not re.fullmatch(r"-?\d+|@\w+", chat):
            raise Refused("chat")
        return rest | {"telegram_token": token} | ({"telegram_chat": chat} if chat else {})
    new = {"smtp_host": line(form.get("host"), 253, True, "smtp"), "smtp_port": str(whole(form.get("port"), 1, 65535, "smtp")),
           "mail_from": line(form.get("from"), 200, True, "address"), "mail_to": line(form.get("to"), 500, True, "address")}
    if any("@" not in a for a in [new["mail_from"], *new["mail_to"].split(",")]):
        raise Refused("address")
    if user := line(form.get("user"), 200, why="smtp"):
        password = str(form.get("password") or "")[:500]
        if not password:
            # Sandi yang tersimpan hanya dipakai untuk server yang sama; kalau tidak, ia bisa dikirim ke server milik orang lain.
            if any(old.get(k) != v for k, v in (("smtp_host", new["smtp_host"]), ("smtp_port", new["smtp_port"]), ("smtp_user", user))) or "smtp_password" not in old:
                raise Refused("smtp_password")
            password = old["smtp_password"]
        if not password.isprintable():
            raise Refused("smtp_password")
        new |= {"smtp_user": user, "smtp_password": password}
    return rest | new


def without(conf, channel):
    left = {k: v for k, v in (conf or {}).items() if k not in PARTS[channel]}
    return left if any(k in left for k in ("smtp_host", "telegram_token")) else None


def view(conf, state, health):
    """Yang boleh dilihat di halaman: tidak pernah token atau sandi."""
    conf, seen = conf or {}, (state or {}).get("channels", {})
    return {"health": health, "language": conf.get("language", "en"),
            "telegram": {"on": "telegram_token" in conf, "chat": conf.get("telegram_chat", ""), "failing": "error" in seen.get("telegram", {})},
            "email": {"on": "smtp_host" in conf, "failing": "error" in seen.get("email", {}), "saved": "smtp_password" in conf, "host": conf.get("smtp_host", ""),
                      "port": conf.get("smtp_port", "587"), "user": conf.get("smtp_user", ""), "from": conf.get("mail_from", ""), "to": conf.get("mail_to", "")},
            "personal": sorted(k.partition(":")[2] for k, v in seen.items() if k.startswith("email:") and "error" in v)}
