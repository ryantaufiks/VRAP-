"""Transport backup: Restic di klien, rest-server append-only di server."""
import json, os, subprocess, tempfile, time
from pathlib import Path

from .agent import collect

_ROOT = Path(__file__).resolve().parent.parent
BIN = _ROOT / "bin" if (_ROOT / "bin").is_dir() else _ROOT / ".tools" / "bin"  # terpasang / pengembangan


def restic(repo, key, *args, user=None, password=None, cacert=None, cwd=None, check=True, timeout=None):
    """Rahasia lewat environment, bukan argumen, agar tidak terlihat di daftar proses."""
    env = {"PATH": "/usr/bin", "HOME": os.environ.get("HOME", "/"), "RESTIC_PASSWORD": key,
           "RESTIC_REPOSITORY": str(repo)}
    if "TMPDIR" in os.environ:  # layanan systemd tidak boleh menulis ke /tmp
        env["TMPDIR"] = os.environ["TMPDIR"]
    if user:
        env |= {"RESTIC_REST_USERNAME": user, "RESTIC_REST_PASSWORD": password}
    cmd = [str(BIN / "restic"), "--no-cache", *(["--cacert", str(cacert)] if cacert else []), *args]
    r = subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout)
    if check and r.returncode and user and "401" in r.stderr:
        raise RuntimeError("the server refused this agent. Either its storage limit is reached, or a new enrollment file was made. Ask your VRAP administrator.")
    if check and r.returncode:
        raise RuntimeError(f"restic {args[0]} failed: {r.stderr[-600:]}")
    return r


def agent_backup(cfg, remote):
    """Sisi klien. remote: argumen koneksi restic (repo, key, user, password, cacert)."""
    with tempfile.TemporaryDirectory(prefix="rp-stage-") as tmp:
        stage = Path(tmp) / "data"
        manifest = collect(cfg, stage)
        auth = {k: remote[k] for k in ("user", "password", "cacert")}
        # Proses yang terputus atau penyerang bisa meninggalkan kunci yang memblokir semua backup berikutnya.
        # Aman dihapus: tiap repo hanya punya satu penulis (dijaga backup.lock) dan server membaca tanpa kunci.
        restic(remote["repo"], remote["key"], "unlock", "--remove-all", **auth)
        r = restic(remote["repo"], remote["key"], "backup", "--json", "--host", cfg["client"], ".", cwd=stage, **auth)
    return json.loads(r.stdout.splitlines()[-1])["snapshot_id"], manifest["skipped"]


def server_snapshots(repo_dir):
    """Urut menurut waktu terima di server. Tanggal di dalam snapshot dibuat agent dan bisa dipalsukan."""
    files = [p for p in (Path(repo_dir) / "snapshots").iterdir() if p.is_file()]
    return [(p.name, p.stat().st_mtime) for p in sorted(files, key=lambda p: p.stat().st_mtime)]


def server_verify(repo_dir, key, snapshot, received, policy, baseline=None):
    """Sisi server: baca repo langsung dari disk, restore ke folder sementara, uji di lab."""
    from .lab import verify  # hanya ada di paket server
    with tempfile.TemporaryDirectory(prefix="rp-lab-") as tmp:
        root = Path(tmp) / "data"
        t = time.monotonic()
        r = restic(repo_dir, key, "restore", snapshot, "--no-lock", "--target", str(root), check=False)
        took = time.monotonic() - t
        if r.returncode:
            report = {"client": None, "tested_at": time.time(), "verdict": "GAGAL", "rto_seconds": round(took, 2),
                      "rto_target": policy["rto_seconds"], "steps": {}, "checks": [], "signals": [],
                      "problems": ["restore repo gagal: " + r.stderr[-300:]], "inventory": {}}
        else:
            report = verify(root, policy, baseline, took)
    report |= {"id": snapshot[:8], "backup_time": received, "client": Path(repo_dir).name}
    return report


def verify_all(repo_dir, key, policy):
    """Uji semua snapshot berurutan; baseline hanya maju dari titik yang LULUS."""
    baseline, reports = None, []
    for snap, received in server_snapshots(repo_dir):
        rep = server_verify(repo_dir, key, snap, received, policy, baseline)
        if rep["verdict"] == "LULUS":
            baseline = rep["inventory"]
        reports.append(rep)
    return reports
