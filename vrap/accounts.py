"""Akun per orang: sandi, kode dua langkah, peran, dan catatan audit. Hanya dipakai proses pengguna `vrap`, tidak pernah oleh halaman web.

Hak akses diperiksa di sini, bukan di halaman. Halaman web hanya menerima data yang sudah disaring `scope`, jadi
klien yang tidak ditugaskan tidak pernah sampai ke sana, termasuk namanya.
"""
import base64, hashlib, hmac, json, os, re, secrets, struct, threading, time
from pathlib import Path

from .util import lock, write_json

DAY = 86400
SESSION, PENDING, INVITE = 12 * 3600, 300, DAY
TRIES, LOCKED = 5, 900
MIN_PASSWORD = 12
ROLES = ("owner", "engineer", "auditor", "client")
CAN = {"view": ROLES, "audit": ("owner", "engineer", "auditor"), "server": ("owner",), "users": ("owner",), "settings": ("owner",), "edit": ("owner", "engineer")}
EMAIL = re.compile(r"[^@\s\"<>]{1,64}@[^@\s\"<>]{1,120}\.[^@\s\"<>.]{2,30}")


class Refused(Exception):
    """Pesan berupa kode pendek; halaman web yang menjadikannya kalimat."""


from .settings import Pending, describe, line  # noqa: E402  settings memakai Refused di atas


def can(user, what):
    return user["role"] in CAN[what]


def expired(user, now):
    return bool(user.get("until")) and now >= user["until"]


def assigned(user, now):
    """None berarti semua klien."""
    if user["role"] == "owner":
        return None
    return set() if expired(user, now) else set(user["clients"])


def scope(user, d, now):
    """Ringkasan yang boleh dilihat orang ini. Yang tidak dikenal tidak ikut, supaya field baru tidak bocor diam-diam."""
    mine = assigned(user, now)
    cl = [c for c in d["clients"] if mine is None or c["name"] in mine]
    days = {}
    for c in cl:
        for day, n in c.get("days", {}).items():
            days[day] = [a + b for a, b in zip(days.get(day, (0, 0, 0)), n)]
    brand = d.get("brand") or {}
    names = {c["name"] for c in cl}
    out = {"generated": d["generated"], "clients": cl, "days": days,
           "brand": {k: brand[k] for k in ("name", "contact", "timezone") if k in brand} | {"clients": {k: v for k, v in brand.get("clients", {}).items() if k in names}}}
    if can(user, "server"):
        out |= {k: d[k] for k in ("disk", "offsite", "kit_ok", "notify", "history") if k in d}
    return out


# ---------- sandi dan kode dua langkah

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ":" + hashlib.scrypt(password.encode(), salt=salt.encode(), n=2 ** 15, r=8, p=1, maxmem=2 ** 26).hex()


def same_password(password, stored):
    return hmac.compare_digest(hash_password(password, stored.split(":")[0]), stored)


def weak(password, email):
    p = password.lower()
    return (len(password) < MIN_PASSWORD or len(password) > 200 or len(set(p)) < 5 or email.split("@")[0] in p and len(email.split("@")[0]) > 3
            or re.search(r"password|sandi|vrap|qwerty|123456", p) is not None and len(password) < 20)


def totp(secret, counter):
    h = hmac.new(base64.b32decode(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    at = h[-1] & 15
    return f"{(struct.unpack('>I', h[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def match_totp(secret, code, now, last=0):
    """Nomor langkah yang cocok, atau None. Kode yang sudah pernah dipakai tidak berlaku lagi."""
    for c in range(int(now // 30) - 1, int(now // 30) + 2):
        if c > last and hmac.compare_digest(totp(secret, c), code):
            return c
    return None


digest = lambda s: hashlib.sha256(s.encode()).hexdigest()
plain = lambda s: re.sub(r"[\s-]", "", s).lower()
new_code = lambda: "-".join(secrets.token_hex(2) for _ in range(4))  # 64 bit, mudah diketik


# ---------- catatan audit

class Audit:
    """Tiap baris memuat hash baris sebelumnya, jadi baris yang diubah atau dihapus ketahuan lewat `vrap-server audit --verify`."""

    def __init__(self, state):
        self.path = Path(state) / "audit.jsonl"

    def last(self):
        if not self.path.exists() or not self.path.stat().st_size:
            return ""
        with self.path.open("rb") as f:
            f.seek(max(0, self.path.stat().st_size - 8192))
            return json.loads(f.read().splitlines()[-1])["h"]

    @staticmethod
    def seal(row):
        return digest(json.dumps({k: row[k] for k in ("t", "who", "what", "client", "ok", "info", "prev")}, sort_keys=True, ensure_ascii=False))

    def add(self, who, what, client="", ok=True, info=""):
        with lock(f"{self.path}.lock", wait=True):
            row = {"t": round(time.time(), 1), "who": who[:120], "what": what, "client": client, "ok": ok, "info": str(info)[:300], "prev": self.last()}
            row["h"] = self.seal(row)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(fd)

    def rows(self):
        return [json.loads(x) for x in self.path.read_text().splitlines()] if self.path.exists() else []

    def broken(self):
        """Nomor baris pertama yang tidak cocok, atau 0."""
        prev = ""
        try:
            for i, row in enumerate(self.rows(), 1):
                if row["prev"] != prev or row["h"] != self.seal(row):
                    return i
                prev = row["h"]
        except (ValueError, KeyError, TypeError):
            return i + 1 if prev else 1
        return 0


# ---------- penyimpanan akun

class Users:
    """users.json dibaca ulang setiap kali, jadi perubahan lewat perintah server langsung berlaku untuk sesi yang sedang berjalan."""

    def __init__(self, state):
        self.state = Path(state)
        self.path = self.state / "users.json"

    def all(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def change(self, fn):
        with lock(self.state / "users.lock", wait=True):
            users = self.all()
            out = fn(users)
            write_json(self.path, users)
            return out

    @staticmethod
    def check(users, email, name, role, clients, until, known, now):
        if not EMAIL.fullmatch(email):
            raise Refused("email")
        if not name or len(name) > 80 or not name.isprintable():
            raise Refused("name")
        if role not in ROLES:
            raise Refused("role")
        if role == "owner" and any(u["role"] == "owner" and k != email for k, u in users.items()):
            raise Refused("one_owner")
        if not set(clients) <= set(known):
            raise Refused("client")
        if role == "client" and len(clients) != 1:
            raise Refused("one_client")
        if until is not None and until <= now:
            raise Refused("until")

    def add(self, email, name, role, clients=(), until=None, known=(), now=None, alerts=False):
        """Mengembalikan kode penyiapan sekali pakai; orang itu sendiri yang membuat sandinya."""
        email, name, now, code = email.strip().lower(), name.strip(), now or time.time(), new_code()

        def fn(users):
            if email in users:
                raise Refused("exists")
            self.check(users, email, name, role, clients, until, known, now)
            users[email] = {"name": name, "role": role, "clients": sorted(clients) if role != "owner" else [], "until": until if role != "owner" else None,
                            "alerts": bool(alerts) and role != "owner", "epoch": secrets.token_hex(8), "invite": {"code": digest(plain(code)), "until": now + INVITE}}
        self.change(fn)
        return code

    def edit(self, email, name, role, clients, until, known, now=None, alerts=False):
        def fn(users):
            old = self.need(users, email)
            if (old["role"] == "owner") != (role == "owner"):
                raise Refused("one_owner")  # selalu tepat satu Owner; menggantinya lewat perintah di server
            self.check(users, email, name, role, clients, until, known, now or time.time())
            old |= {"name": name.strip(), "role": role, "clients": sorted(clients) if role != "owner" else [], "until": until if role != "owner" else None, "alerts": bool(alerts) and role != "owner"}
        self.change(fn)

    def reset(self, email, now=None):
        """Sandi, kode dua langkah, dan semua sesi lama langsung tidak berlaku."""
        code = new_code()

        def fn(users):
            u = self.need(users, email)
            for k in ("password", "totp", "recovery"):
                u.pop(k, None)
            u |= {"epoch": secrets.token_hex(8), "invite": {"code": digest(plain(code)), "until": (now or time.time()) + INVITE}}
        self.change(fn)
        return code

    def remove(self, email, force=False):
        def fn(users):
            if self.need(users, email)["role"] == "owner" and not force:
                raise Refused("one_owner")
            del users[email]
        self.change(fn)

    @staticmethod
    def need(users, email):
        if email not in users:
            raise Refused("unknown")
        return users[email]


class Manager:
    """Sesi dan izin. `call` adalah satu-satunya pintu dari halaman web; tiap permintaan diperiksa ulang terhadap users.json."""
    PUBLIC = ("login", "code", "setup_start", "setup_finish")
    NEEDS = {"data": "view", "client": "view", "audit": "audit", "users": "users", "user_add": "users", "user_edit": "users", "user_reset": "users",
             "user_remove": "users", "me": None, "extend": None, "logout": None, "password": None, "codes": None,
             "client_form": "settings", "client_add": "settings", "client_renew": "settings", "client_file": "settings", "client_get": "edit", "client_edit": "edit",
             "change_cancel": "edit", "accept": "edit", "notify_get": "settings", "notify_save": "settings", "notify_off": "settings", "brand_save": "settings"}

    def __init__(self, state, known, data, act=None):
        self.act, self.pendings, self.files = act, Pending(state), {}
        self.drafts = {}
        self.users, self.audit, self.known, self.data = Users(state), Audit(state), known, data
        self.sessions, self.pending, self.setups, self.tries = {}, {}, {}, {}
        self.seen_path = Path(state) / "signins.json"
        self.mutex, self.hashing = threading.RLock(), threading.Lock()
        self.unknown = 0
        self.dummy = hash_password(secrets.token_hex(8))

    # --- pembatasan percobaan
    def wait(self, key, now):
        n, since = self.tries.get(key, (0, 0))
        if n >= TRIES and now - since < LOCKED:
            raise Refused("locked")
        if now - since >= LOCKED:
            self.tries.pop(key, None)

    def miss(self, key, now, who):
        with self.mutex:
            n = self.tries.get(key, (0, 0))[0] + 1
            self.tries[key] = (n, now)
            if len(self.tries) > 10000:
                self.tries = {k: v for k, v in self.tries.items() if now - v[1] < LOCKED}
            quiet = who == "unknown" and now - self.unknown < 60  # tebakan massal tidak boleh memenuhi catatan
            self.unknown = self.unknown if quiet or who != "unknown" else now
        if not quiet:
            self.audit.add(who, "lock" if n == TRIES else "signin", ok=False)

    def password_ok(self, password, stored):
        with self.hashing:  # satu per satu: tiap hitungan memakai 32 MB
            return same_password(password[:200], stored)

    def seen(self):
        return json.loads(self.seen_path.read_text()) if self.seen_path.exists() else {}

    def start(self, email, u, now):
        token = secrets.token_urlsafe(32)
        with self.mutex:
            self.sessions = {k: v for k, v in self.sessions.items() if v["until"] > now}
            self.sessions[digest(token)] = {"email": email, "epoch": u["epoch"], "until": now + SESSION}
        return token

    def who(self, token, now):
        with self.mutex:
            s = self.sessions.get(digest(token or ""))
        u = self.users.all().get(s["email"]) if s and s["until"] > now else None
        if not u or u["epoch"] != s["epoch"] or "password" not in u or expired(u, now):
            raise Refused("signin")
        return s["email"], u, s

    def second(self, email, u, code, now):
        """Kode dari aplikasi, atau satu kode pemulihan. Keduanya hanya berlaku sekali."""
        code = plain(code)
        with self.mutex:
            seen = self.seen()
            step = match_totp(u["totp"], code, now, seen.get(email, {}).get("step", 0))
            if step:
                write_json(self.seen_path, seen | {email: {"step": step, "last": now}})
                return "app"

            def use(users):
                left = users.get(email, {}).get("recovery", [])
                if digest(code) not in left:
                    raise Refused("code")
                left.remove(digest(code))
            self.users.change(use)
            write_json(self.seen_path, seen | {email: seen.get(email, {}) | {"last": now}})
            return "recovery"

    # --- pintu masuk
    def call(self, op, a, now=None):
        now = now or time.time()
        if op in self.PUBLIC:
            return getattr(self, "do_" + op)(a, now)
        if op not in self.NEEDS:
            raise Refused("unknown")
        email, u, s = self.who(a.get("token"), now)
        if self.NEEDS[op] and not can(u, self.NEEDS[op]):
            self.audit.add(email, "denied", ok=False, info=op)
            raise Refused("denied")
        return getattr(self, "do_" + op)(a, now, email, u, s)

    def confirm(self, a, now, email, u):
        """Perubahan penting meminta sandi lagi, supaya layar yang ditinggal terbuka tidak cukup."""
        self.wait("confirm:" + email, now)
        if not self.password_ok(str(a.get("confirm", "")), u["password"]):
            self.miss("confirm:" + email, now, email)
            raise Refused("confirm")

    def do_login(self, a, now):
        email = str(a.get("email", "")).strip().lower()[:200]
        self.wait(email, now)
        u = self.users.all().get(email, {})
        good = self.password_ok(str(a.get("password", "")), u.get("password") or self.dummy)  # waktu jawabnya sama walau emailnya tidak ada
        if not good or "password" not in u or expired(u, now):
            self.miss(email, now, email if u else "unknown")
            raise Refused("login")
        token = secrets.token_urlsafe(24)
        with self.mutex:
            self.pending = {k: v for k, v in self.pending.items() if v[2] > now} | {token: (email, u["epoch"], now + PENDING)}
        return {"pending": token}

    def do_code(self, a, now):
        with self.mutex:
            email, epoch, until = self.pending.get(a.get("pending"), ("", "", 0))
        u = self.users.all().get(email)
        if until <= now or not u or u["epoch"] != epoch:
            raise Refused("again")
        self.wait(email, now)
        try:
            how = self.second(email, u, str(a.get("code", "")), now)
        except Refused:
            self.miss(email, now, email)
            raise
        with self.mutex:
            self.pending.pop(a.get("pending"), None)
            self.tries.pop(email, None)
        self.audit.add(email, "signin", info="recovery" if how == "recovery" else "")
        return {"token": self.start(email, u, now), "age": SESSION, "left": len(self.users.all()[email]["recovery"]) if how == "recovery" else None}

    def invited(self, a, now):
        self.wait("setup", now)
        want = digest(plain(str(a.get("setup", ""))))
        for email, u in self.users.all().items():
            i = u.get("invite")
            if i and hmac.compare_digest(i["code"], want) and i["until"] > now:
                return email, u, want
        self.miss("setup", now, "unknown")
        raise Refused("setup")

    def do_setup_start(self, a, now):
        email, u, key = self.invited(a, now)
        with self.mutex:
            secret = self.setups.setdefault(key, base64.b32encode(secrets.token_bytes(20)).decode())
        return {"email": email, "name": u["name"], "secret": secret}

    def do_setup_finish(self, a, now):
        email, u, key = self.invited(a, now)
        password, secret = str(a.get("password", "")), self.setups.get(key)
        if not secret:
            raise Refused("setup")
        if weak(password, email):
            raise Refused("weak")
        step = match_totp(secret, plain(str(a.get("code", ""))), now)
        if not step:
            raise Refused("code")
        with self.hashing:
            hashed = hash_password(password)
        codes = [new_code() for _ in range(8)]

        def fn(users):
            x = users.get(email, {})
            if x.get("invite", {}).get("code") != key:
                raise Refused("setup")
            del x["invite"]
            x |= {"password": hashed, "totp": secret, "recovery": [digest(plain(c)) for c in codes], "epoch": secrets.token_hex(8)}
        self.users.change(fn)
        with self.mutex:
            self.setups.pop(key, None)
            write_json(self.seen_path, self.seen() | {email: {"step": step, "last": now}})
        self.audit.add(email, "setup")
        return {"token": self.start(email, self.users.all()[email], now), "age": SESSION, "codes": codes}

    # --- sesudah masuk
    def do_me(self, a, now, email, u, s):
        return {"email": email, "name": u["name"], "role": u["role"], "clients": u["clients"], "until": s["until"], "codes": len(u["recovery"])}

    def do_extend(self, a, now, email, u, s):
        s["until"] = now + SESSION
        return {"age": SESSION}

    def do_logout(self, a, now, email, u, s):
        with self.mutex:
            self.sessions.pop(digest(a["token"]), None)
        self.audit.add(email, "signout")
        return {}

    def do_data(self, a, now, email, u, s):
        return self.seen_by(u, now)

    def seen_by(self, u, now):
        d, mine = scope(u, self.data(), now), assigned(u, now)
        if can(u, "edit"):  # perubahan yang ditunda dibaca langsung, supaya yang baru diminta langsung terlihat
            d["pending"] = [p for p in self.pendings.all() if mine is None or p["client"] in mine]
        return d

    def do_client(self, a, now, email, u, s):
        d = self.seen_by(u, now)
        name = str(a.get("name", ""))
        if name in {c["name"] for c in d["clients"]}:
            return d
        if name in self.known():
            self.audit.add(email, "refused", client=name, ok=False)
        raise Refused("missing")  # jawabannya sama untuk klien yang tidak ada, supaya nama tidak bisa ditebak

    def do_password(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        if weak(str(a.get("password", "")), email):
            raise Refused("weak")
        with self.hashing:
            hashed = hash_password(a["password"])
        self.users.change(lambda users: users[email].update(password=hashed, epoch=secrets.token_hex(8)))
        self.audit.add(email, "password")
        return {"token": self.start(email, self.users.all()[email], now), "age": SESSION}  # sesi lain langsung keluar

    def do_codes(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        codes = [new_code() for _ in range(8)]
        self.users.change(lambda users: users[email].update(recovery=[digest(plain(c)) for c in codes]))
        self.audit.add(email, "codes")
        return {"codes": codes}

    def do_users(self, a, now, email, u, s):
        seen = self.seen()
        return {"known": self.known(), "users": [{"email": k, "name": x["name"], "role": x["role"], "clients": x["clients"], "until": x.get("until"), "alerts": x.get("alerts", False), "ready": "password" in x,
                                                  "expired": expired(x, now), "last": seen.get(k, {}).get("last")} for k, x in sorted(self.users.all().items(), key=lambda i: (ROLES.index(i[1]["role"]), i[0]))]}

    def do_user_add(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        if a.get("role") == "owner":
            raise Refused("one_owner")
        who = str(a.get("email", "")).strip().lower()
        code = self.users.add(who, str(a.get("name", "")), a.get("role"), a.get("clients", []), a.get("until"), self.known(), now, a.get("alerts"))
        self.audit.add(email, "user_add", info=f"{who}, {a['role']}: {', '.join(a.get('clients', [])) or '-'}")
        return {"code": code}

    def do_user_edit(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        self.users.edit(a.get("email"), str(a.get("name", "")), a.get("role"), a.get("clients", []), a.get("until"), self.known(), now, a.get("alerts"))
        self.audit.add(email, "user_edit", info=f"{a['email']}, {a['role']}: {', '.join(a.get('clients', [])) or '-'}")
        return {}

    def do_user_reset(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        if a.get("email") == email:
            raise Refused("self")
        code = self.users.reset(a.get("email"), now)
        self.audit.add(email, "user_reset", info=a["email"])
        return {"code": code}

    def do_user_remove(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        self.users.remove(a.get("email"))
        self.audit.add(email, "user_remove", info=a["email"])
        return {}

    def do_audit(self, a, now, email, u, s):
        mine = assigned(u, now)
        rows = [r for r in self.audit.rows() if mine is None or r["who"] == email or r["client"] and r["client"] in mine]
        people, names = sorted({r["who"] for r in rows}), sorted({r["client"] for r in rows if r["client"]})
        rows = [r for r in rows if a.get("person") in ("", None, r["who"]) and a.get("client") in ("", None, r["client"]) and (not a.get("failed") or not r["ok"])]
        return {"rows": [{k: r[k] for k in ("t", "who", "what", "client", "ok", "info")} for r in rows[:-201:-1]], "total": len(rows), "people": people, "clients": names}

    # --- pengaturan; pekerjaannya ada di `act` (server_cli.Actions), di sini hanya izin dan catatan
    def strong(self, a, now, email, u):
        """Untuk yang mengurangi perlindungan: sandi, kode dua langkah, dan alasan."""
        self.confirm(a, now, email, u)
        if not str(a.get("code") or "").strip():
            raise Refused("need_code")
        self.wait(email, now)
        try:
            self.second(email, u, str(a["code"]), now)
        except Refused:
            self.miss(email, now, email)
            raise

    def mine(self, name, now, email, u):
        if name not in self.known():
            raise Refused("missing")
        if (ok := assigned(u, now)) is not None and name not in ok:
            self.audit.add(email, "refused", client=name, ok=False)
            raise Refused("missing")
        return name

    def do_client_form(self, a, now, email, u, s):
        return {"engines": self.act.engines(), "people": [{"email": k, "name": x["name"], "role": x["role"]} for k, x in sorted(self.users.all().items()) if x["role"] in ("engineer", "auditor")]}

    def do_client_add(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        people = [str(p) for p in a.get("people", [])]
        if not set(people) <= {p["email"] for p in self.do_client_form(a, now, email, u, s)["people"]}:
            raise Refused("unknown")
        name, file = self.act.client_add(a)
        self.users.change(lambda users: [users[p].update(clients=sorted({*users[p]["clients"], name})) for p in people if p in users])
        self.audit.add(email, "client_add", name, info=", ".join(people))
        return {"name": name, "ticket": self.keep_file(name, file, now), "engine": file.get("engine")}

    def do_client_renew(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        name = self.mine(str(a.get("name", "")), now, email, u)
        file = self.act.client_renew(name)
        self.audit.add(email, "client_renew", name)
        return {"name": name, "ticket": self.keep_file(name, file, now), "engine": file.get("engine")}

    def keep_file(self, name, file, now):
        """File pendaftaran berisi kunci: hanya di memori, sekali unduh, 15 menit."""
        ticket = secrets.token_urlsafe(24)
        with self.mutex:
            self.files = {k: v for k, v in self.files.items() if v[2] > now} | {ticket: (name, file, now + 900)}
        return ticket

    def do_client_file(self, a, now, email, u, s):
        with self.mutex:
            name, file, until = self.files.pop(str(a.get("ticket", "")), ("", None, 0))
        if until <= now:
            raise Refused("ticket")
        self.audit.add(email, "client_file", name)
        return {"name": name, "file": file}

    def do_client_get(self, a, now, email, u, s):
        return self.act.client_get(self.mine(str(a.get("name", "")), now, email, u))

    def do_client_edit(self, a, now, email, u, s):
        name = self.mine(str(a.get("name", "")), now, email, u)
        plan = self.act.client_plan(name, a)
        if plan["later"]:
            reason = line(a.get("reason"), 200, True, "need_code")
            self.strong(a, now, email, u)
        else:
            self.confirm(a, now, email, u)
        if plan["info"]:
            self.act.client_apply(name, plan)
            self.audit.add(email, "limit", name, info=plan["info"])
        for what, args in plan["later"]:
            row = self.pendings.add(what, args, email, reason, now, name)
            self.audit.add(email, "change_ask", name, info=f"{describe(row)}: {reason}")
        self.act.refresh()
        return {"later": bool(plan["later"])}

    def do_accept(self, a, now, email, u, s):
        """Perubahan besar yang memang disengaja. Bukan ditunda, tetapi butuh kode dua langkah dan alasan, dan tercatat di laporan."""
        name = self.mine(str(a.get("name", "")), now, email, u)
        reason = line(a.get("reason"), 200, True, "need_code")
        self.strong(a, now, email, u)
        id = self.act.accept(name, str(a.get("id", "")), email, reason)
        self.audit.add(email, "accept_backup", name, info=f"backup {id}: {reason}")
        self.act.refresh()
        return {}

    def do_change_cancel(self, a, now, email, u, s):
        row = self.pendings.cancel(str(a.get("id", "")), assigned(u, now))
        self.audit.add(email, "change_cancel", row["client"], info=describe(row))
        self.act.refresh()
        return {}

    def do_notify_get(self, a, now, email, u, s):
        return self.act.notify_get() | {"pending": [p for p in self.pendings.all() if p["what"] == "notify_off"]}

    def do_notify_save(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        if a.get("channel") not in ("telegram", "email"):
            raise Refused("missing")
        key = ("draft", email)
        if a["channel"] == "telegram" and a.get("draft") and not a.get("bot"):  # token yang baru diketik, sebelum memilih obrolan
            token, until = self.drafts.pop(key, ("", 0))
            if until <= now:
                raise Refused("token")
            a = a | {"bot": token}
        got = self.act.notify_save(a["channel"], a, email)
        if "chats" in got:
            self.drafts[key] = (str(a.get("bot") or ""), now + 900)
        if got.get("saved"):
            self.pendings.change(lambda rows: [r for r in rows if r["args"].get("channel") != a["channel"]])
            self.audit.add(email, "notify", info=a["channel"])
        return got

    def do_notify_off(self, a, now, email, u, s):
        if a.get("channel") not in ("telegram", "email") or not self.act.notify_get()[a["channel"]]["on"]:
            raise Refused("missing")
        reason = line(a.get("reason"), 200, True, "need_code")
        self.strong(a, now, email, u)
        self.pendings.add("notify_off", {"channel": a["channel"]}, email, reason, now)
        self.audit.add(email, "change_ask", info=f"{a['channel']} off: {reason}")
        self.act.refresh()
        return {}

    def do_brand_save(self, a, now, email, u, s):
        self.confirm(a, now, email, u)
        self.act.brand_save(a)
        self.audit.add(email, "branding")
        self.act.refresh()
        return {}
