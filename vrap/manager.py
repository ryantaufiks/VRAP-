"""Pintu antara halaman web dan data: satu soket Unix, satu baris JSON per permintaan. Prosesnya berjalan sebagai `vrap`, tanpa akses jaringan."""
import json, os, socket, socketserver, sys

from .accounts import Refused

SOCKET = os.environ.get("VRAP_SOCKET", "/run/vrap-manager.sock")
LIMIT = 64 * 1024


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, manager, path=None):
        self.manager = manager
        if path:
            super().__init__(path, Handler)
        else:  # soket disiapkan systemd, lengkap dengan izinnya
            super().__init__("", Handler, bind_and_activate=False)
            self.socket.close()
            self.socket = socket.socket(fileno=3)


class Handler(socketserver.StreamRequestHandler):
    timeout = 10

    def handle(self):
        try:
            raw = self.rfile.readline(LIMIT + 1)
            q = json.loads(raw) if len(raw) <= LIMIT else None
            if not isinstance(q, dict):
                raise ValueError("permintaan tidak valid")
            out = {"ok": self.server.manager.call(q.pop("op", ""), q)}
        except Refused as x:
            out = {"error": str(x)}
        except (ConnectionError, TimeoutError):
            return
        except (Exception, SystemExit) as x:  # satu permintaan yang rusak tidak boleh mematikan yang lain
            print(f"error: {x!r}", file=sys.stderr, flush=True)
            out = {"error": "internal"}
        try:
            self.wfile.write(json.dumps(out).encode() + b"\n")
        except ConnectionError:
            pass


def ask(op, path=None, **a):
    """Dipakai halaman web. Refused bila ditolak, OSError bila pengelolanya tidak berjalan."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(90 if op == "notify_save" else 30)  # pesan tes menunggu server email atau Telegram
        s.connect(path or SOCKET)
        s.sendall(json.dumps({"op": op} | a).encode() + b"\n")
        with s.makefile("rb") as f:
            out = json.loads(f.readline())
    if out.get("error") == "internal":
        raise OSError("manager error")
    if "error" in out:
        raise Refused(out["error"])
    return out["ok"]
