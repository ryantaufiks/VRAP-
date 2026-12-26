"""Backup lama yang boleh dibuang. Semua umur dihitung dari backup terbaru, bukan dari jam server yang bisa salah."""
import time

DAY = 86400
KEEP = (2, 30, 365)  # hari: simpan semua, satu per hari, satu per bulan


def choose(snapshots, verdicts, keep=KEEP):
    """snapshots: [(id, waktu terima)] urut lama ke baru. Mengembalikan ID yang dibuang.

    Selama backup terbaru belum LULUS tidak ada yang dibuang: mungkin serangan sedang berlangsung."""
    if not snapshots or verdicts.get(snapshots[-1][0]) != "LULUS":
        return []
    newest, (full, daily, monthly) = snapshots[-1][1], keep
    drop, seen = [], set()
    for sid, t in reversed(snapshots):
        age, verdict = (newest - t) / DAY, verdicts.get(sid)
        if age <= full or verdict is None:
            continue
        if verdict != "LULUS":  # disimpan sebentar untuk diperiksa, tidak pernah mewakili satu hari atau bulan
            if age > daily:
                drop.append(sid)
            continue
        period = time.strftime("%Y-%m-%d" if age <= daily else "%Y-%m", time.gmtime(t))
        if age > max(daily, monthly) or period in seen:
            drop.append(sid)
        seen.add(period)
    return drop
